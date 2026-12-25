/**
 * AI 连接场 Phase 0 验证 (2026-12-26, 春丽验收门):
 *   1. 真实数据录屏 (面板 + AI 层, 数据来自 data/ai/ai.db 真实采集);
 *   2. mock 三档 prob 截图 (0.03 绿 / 0.55 琥珀 / 0.92 红 + 建议条);
 *   3. 断开 AI 接口 → AI 层整层隐藏, 连接场零回归。
 * 前置: 面板已在 http://127.0.0.1:8899 运行 (ZP_HOME 指向已初始化的 home)。
 * 用法:
 *   ZP_NODE_PATH=/Applications/ChatGPT.app/Contents/Resources/cua_node/lib/node_modules \
 *   ZP_CHROME_PATH=$HOME/Library/Caches/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-mac-arm64/chrome-headless-shell \
 *   node scripts/ai_field_check.cjs
 */
const fs = require("fs");
const path = require("path");
for (const extra of (process.env.ZP_NODE_PATH || "").split(path.delimiter)) {
  if (extra && !module.paths.includes(extra)) module.paths.push(extra);
}
const { chromium } = require("playwright");

const BASE = process.env.ZP_BASE || "http://127.0.0.1:8899";
const OUT = process.env.ZP_OUT || path.join(__dirname, "..", "..", "outputs", "ai-verify");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok });
  console.log(`  ${ok ? "✓" : "✗"} ${name}${detail ? " — " + detail : ""}`);
}

function mockBody(prob, extra = {}) {
  const series = [];
  const now = Date.now() / 1000;
  for (let i = 12; i >= 0; i -= 1) {
    series.push({ ts: Math.round(now - i * 60), prob: Math.max(0, Math.min(1, prob + (Math.random() - 0.5) * 0.04)) });
  }
  return {
    ok: true, enabled: true, model_version: "proto-0.1",
    window_days: 7, since: Math.round(now) - 7 * 86400,
    prob, prob_node: "vless-reality", prob_series_60m: series,
    auc: 0.87, false_alarm: 0.06, recall: 0.75, samples: 42, positives: 8, predicted: 42,
    suggestion: prob > 0.85 ? { node_id: "trojan", name: "Trojan 备用" } : null,
    connections: { total: 12, by_node: { "vless-reality": 7, trojan: 3, "vless-ws": 2 } },
    telemetry_rows: 500, state: "ok",
    ...extra,
  };
}

(async () => {
  fs.rmSync(OUT, { recursive: true, force: true });
  fs.mkdirSync(OUT, { recursive: true });

  const browser = await chromium.launch(
    process.env.ZP_CHROME_PATH ? { executablePath: process.env.ZP_CHROME_PATH } : {}
  );
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: OUT, size: { width: 1440, height: 900 } },
  });
  const page = await context.newPage();

  // 登录 (会话 cookie 落在 context 级, reload 不丢)
  const login = await page.request.post(`${BASE}/api/login`, {
    data: { username: "admin", password: process.env.ZP_VERIFY_PASSWORD || "zp-verify-2026" },
  });
  check("登录 200", login.status() === 200, `status=${login.status()}`);

  async function openField() {
    await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#connection-field", { state: "visible", timeout: 15000 });
    // 等首屏仪表盘 + renderField → syncFieldAI → 首次 /api/ai/shadow 完成
    await page.waitForSelector("#field-ai-panel", { state: "attached", timeout: 15000 });
    await sleep(2500);
  }

  async function aiState() {
    return page.evaluate(() => {
      const root = document.querySelector("#connection-field");
      const panel = document.querySelector("#field-ai-panel");
      const prob = document.querySelector("#field-ai-prob");
      const bar = document.querySelector("#field-ai-bar-fill");
      const advice = document.querySelector("#field-ai-advice");
      const shadow = document.querySelector("#field-ai-shadow");
      const canvas = document.querySelector("#field-ai-canvas");
      return {
        layerOn: !!(root && root.classList.contains("ai-layer-on")),
        panelHidden: !!(panel && panel.classList.contains("hidden")),
        canvasOpacity: canvas ? getComputedStyle(canvas).opacity : "",
        probText: prob ? prob.textContent.trim() : "",
        probColor: prob ? getComputedStyle(prob).color : "",
        barWidth: bar ? bar.style.width : "",
        adviceText: advice ? advice.textContent.trim() : "",
        adviceWarn: !!(advice && advice.classList.contains("warn")),
        shadowText: shadow ? shadow.textContent.trim() : "",
        fieldVisible: !!(root && root.getBoundingClientRect().height > 0),
      };
    });
  }

  // ---- 1. 真实数据 (无拦截, 数据来自 ai.db 真实采集) ----
  await openField();
  const real = await aiState();
  check("真实数据: AI 层可见", real.layerOn && !real.panelHidden, JSON.stringify({ layerOn: real.layerOn, panelHidden: real.panelHidden }));
  check("真实数据: prob 有诚实值 (数字% 或 攒数据中)", /^\d+%$|^攒数据中$/.test(real.probText), real.probText);
  await sleep(4000);  // 录屏停留: 让视频拍到真实数据的连接场
  await page.screenshot({ path: path.join(OUT, "ai-field-real.png") });

  // ---- 2. mock 三档 prob (route 拦截走真实 fetch → applyShadow 链路) ----
  const cases = [
    { prob: 0.03, shot: "ai-field-mock-003.png", expect: "3%", warn: false, sug: false },
    { prob: 0.55, shot: "ai-field-mock-055.png", expect: "55%", warn: true, sug: false },
    { prob: 0.92, shot: "ai-field-mock-092.png", expect: "92%", warn: true, sug: true },
  ];
  for (const c of cases) {
    await page.route("**/api/ai/shadow*", (route) => {
      route.fulfill({ contentType: "application/json", body: JSON.stringify(mockBody(c.prob)) });
    });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#field-ai-panel", { state: "attached", timeout: 15000 });
    await sleep(2500);
    const st = await aiState();
    check(`mock ${c.expect}: AI 层可见`, st.layerOn && !st.panelHidden);
    check(`mock ${c.expect}: prob 显示 ${c.expect}`, st.probText === c.expect, st.probText);
    check(`mock ${c.expect}: 进度条宽度 ${c.expect}`, st.barWidth === c.expect, st.barWidth);
    check(`mock ${c.expect}: 预警态 ${c.warn ? "warn" : "正常"}`, st.adviceWarn === c.warn, st.adviceText);
    if (c.sug) {
      check("mock 92%: 建议条出现", /AI 建议切换到/.test(st.adviceText), st.adviceText);
    }
    check(`mock ${c.expect}: 影子评估行有样本数`, /样本 42/.test(st.shadowText), st.shadowText);
    await page.screenshot({ path: path.join(OUT, c.shot) });
    await page.unroute("**/api/ai/shadow*");
  }

  // ---- 3. 断开 AI 接口 (500) → 整层隐藏, 连接场零回归 ----
  await page.route("**/api/ai/shadow*", (route) => {
    route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: "boom" }) });
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("#connection-field", { state: "visible", timeout: 15000 });
  await sleep(3000);
  const dg = await aiState();
  check("断开 AI: AI 层整层隐藏", !dg.layerOn && dg.panelHidden, JSON.stringify({ layerOn: dg.layerOn, panelHidden: dg.panelHidden }));
  check("断开 AI: canvas 透明 (opacity 0)", dg.canvasOpacity === "0", dg.canvasOpacity);
  check("断开 AI: 连接场本体零回归 (仍可见)", dg.fieldVisible);
  await page.screenshot({ path: path.join(OUT, "ai-field-degraded.png") });

  // ---- 收尾: 落盘录屏 (headless shell 的 video.path() 可能为空, 直接找 OUT 里的 webm) ----
  await context.close();
  await browser.close();
  const vids = fs.readdirSync(OUT).filter((f) => f.endsWith(".webm"));
  if (vids.length) {
    fs.renameSync(path.join(OUT, vids[0]), path.join(OUT, "ai-field-recording.webm"));
    console.log(`  录屏: ${path.join(OUT, "ai-field-recording.webm")}`);
  } else {
    console.log("  (录屏未生成)");
  }

  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} 通过`);
  process.exit(failed.length ? 1 : 0);
})().catch((e) => {
  console.error("验证脚本异常:", e);
  process.exit(1);
});