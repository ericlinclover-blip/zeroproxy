/** KPI 差分渲染验收 (Wave B2-4): 相同内容的轮询不得重建 7 个 KPI 元素的 DOM
 *  (MutationObserver 计数), 真实数据变化后重建路径必须照常触发。
 *  隔离 dry-run 服务, 截图留证 work/kpi-diff/。 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const net = require('net');
for (const dir of (process.env.ZP_NODE_PATH || '').split(path.delimiter)) if (dir) module.paths.push(dir);
const { chromium } = require('playwright');
const ROOT = path.resolve(__dirname, '..');
const HOME = fs.mkdtempSync(path.join(os.tmpdir(), 'zp-kpidiff-'));
const SHOTS = process.env.ZP_SHOT_DIR || path.join(ROOT, 'work/kpi-diff');
let PORT;
let server;
fs.mkdirSync(path.join(HOME, 'data'), { recursive: true });
fs.writeFileSync(path.join(HOME, 'data/bootstrap_token'), 'kpi-diff-token\n', { mode: 0o600 });
fs.mkdirSync(SHOTS, { recursive: true });
let logs = '', browser;
let count = 0;
function check(name, ok, detail = '') { if (!ok) throw new Error(name + ' ' + detail); count++; console.log('✓ ' + name); }

/* 被 setHtml / _sparkSig 守卫的 7 个元素: renderKpis 的 6 个 innerHTML 块 + 折线。
 * #kpi-uptime / #kpi-lat-sub 等 textContent 位点不在其列 (幂等写, 守卫不管)。 */
const WATCHED = ['#kpi-nodes', '#kpi-nodes-sub', '#kpi-egress', '#kpi-egress-sub', '#kpi-lat', '#kpi-lat-spark', '#dash-state'];

(async () => {
  PORT = await new Promise((resolve, reject) => {
    const probe = net.createServer(); probe.once('error', reject);
    probe.listen(Number(process.env.ZP_CHECK_PORT || 0), '127.0.0.1', () => {
      const port = probe.address().port; probe.close(() => resolve(String(port)));
    });
  });
  server = spawn(process.env.ZP_PYTHON || 'python3', ['-m', 'zeroproxy.main'], {
    cwd: path.join(ROOT, 'backend'),
    env: { ...process.env, ZP_HOME: HOME, ZP_STATIC: path.join(ROOT, 'backend/static'), ZP_BIND_HOST: '127.0.0.1', ZP_BIND_PORT: PORT, ZP_PORT: PORT },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.stdout.on('data', (d) => { logs += d; });
  server.stderr.on('data', (d) => { logs += d; });
  const base = 'http://127.0.0.1:' + PORT;
  let ready = false;
  for (let i = 0; i < 100; i++) { try { if ((await fetch(base + '/api/status')).ok) { ready = true; break; } } catch { } await new Promise((r) => setTimeout(r, 100)); }
  check('隔离开发服务启动', ready);
  browser = await chromium.launch({ executablePath: process.env.ZP_CHROME_PATH });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = []; page.on('pageerror', (e) => errors.push(e.message));
  // console error 也计入: CSP 违规等「安静失败」只报 console, 不抛 pageerror。
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  try {
    await page.goto(base + '/?token=kpi-diff-token');
    await page.fill('#in-domain', 'proxy.example.com');
    await page.fill('#in-user', 'admin');
    await page.fill('#in-pass', 'kpi-diff-password');
    await page.click('#btn-setup');
    await page.waitForSelector('#view-dash:not(.hidden)');
    // 基线期两个终态条件, 缺一不可:
    //  1) egress-sub 离开「正在读取」= 首轮 renderKpis 已落定 (基线写入不算守卫的账);
    //  2) #btn-probe 回到可用 = 首轮测速已结束。loadDash 尾部同步触发 runProbe,
    //     #view-dash 可见时测速必然已启动, 故「按钮可用」即「测速已落定」——
    //     否则测速结果 (#kpi-lat/#kpi-lat-spark) 晚到会被观察者计入, 检查假红。
    await page.waitForFunction(() => {
      const b = document.querySelector('#btn-probe');
      const eg = document.querySelector('#kpi-egress-sub');
      return !!b && !b.disabled && !!eg && !eg.textContent.includes('正在读取');
    });
    await page.waitForTimeout(300);
    // 观察者只计 childList/characterData (innerHTML 重建与 textContent 变化),
    // 不计 attributes —— st.className 每轮幂等重赋, 计了会误报。
    await page.evaluate((ids) => {
      window.__kpiMut = {};
      for (const id of ids) {
        const el = document.querySelector(id);
        window.__kpiMut[id] = 0;
        new MutationObserver((recs) => { window.__kpiMut[id] += recs.length; })
          .observe(el, { childList: true, subtree: true, characterData: true });
      }
    }, WATCHED);
    // 三次确定性相同内容刷新 (loadDash 是 main.js 显式挂出的回归脚本契约)。
    for (let i = 0; i < 3; i++) { await page.evaluate(() => loadDash(true)); await page.waitForTimeout(400); }
    const after = await page.evaluate(() => structuredClone(window.__kpiMut));
    const total = Object.values(after).reduce((a, b) => a + b, 0);
    check('三次相同内容轮询 7 个 KPI 元素零 DOM 重建', total === 0, JSON.stringify(after));
    await page.screenshot({ path: path.join(SHOTS, 'dashboard-stable.png'), fullPage: true });
    // 阳性对照: 真实数据变化 (翻转一个节点的启用位) → 重建路径必须照常触发。
    const textBefore = await page.evaluate(() => document.querySelector('#kpi-nodes').textContent);
    await page.evaluate(() => {
      const node = dash.nodes.find((n) => n.enabled) || dash.nodes[0];
      node.enabled = !node.enabled;
      renderDash(true);
    });
    await page.waitForTimeout(300);
    const textAfter = await page.evaluate(() => document.querySelector('#kpi-nodes').textContent);
    const afterFlip = await page.evaluate(() => structuredClone(window.__kpiMut));
    check('真实数据变化后 KPI 节点卡片重建且内容更新',
      afterFlip['#kpi-nodes'] > 0 && textBefore !== textAfter,
      `${textBefore} -> ${textAfter}, mutations=${afterFlip['#kpi-nodes']}`);
    check('全程无 JS 错误', errors.length === 0, errors.join('; '));
    await page.screenshot({ path: path.join(SHOTS, 'dashboard-after-flip.png'), fullPage: true });
    console.log(`\n${count} 项检查通过; 截图: ${SHOTS}`);
  } finally {
    if (browser) await browser.close();
    if (server) server.kill();
    fs.rmSync(HOME, { recursive: true, force: true });
  }
})().catch((e) => {
  console.error('✗ ' + (e && e.message));
  if (logs) console.error(logs.split('\n').slice(-15).join('\n'));
  process.exitCode = 1;
  if (server) server.kill();
  if (browser) browser.close();
  fs.rmSync(HOME, { recursive: true, force: true });
});