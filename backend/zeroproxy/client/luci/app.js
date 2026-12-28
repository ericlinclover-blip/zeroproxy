/* ZeroProxy 路由器管理界面。
 *
 * 数据全部来自 /cgi-bin/zeroproxy/* —— 那个脚本会校验 LuCI 会话或令牌, 所以这个页面
 * 本身没有硬编码密码逻辑: 没登录 LuCI 或未授权就进入安全保护态。
 *
 * 纯原生现代 DOM、零第三方框架依赖、单个文件。
 */
'use strict';

const API = '/cgi-bin/zeroproxy';
const EMBEDDED = document.documentElement.dataset.embedded === '1';
const TOKEN = (new URLSearchParams(location.search).get('k') || '');
const $ = (id) => document.getElementById(id);

let currentState = null;
let proxiesData = null;
let lastWanBytes = 0;
let lastWanTime = 0;
let activeTab = 'dashboard';
let fullLogContent = '';
let lastRxBytes = null, lastTxBytes = null;
let lastServerSignature = null;
let lastReadAt = 0;
let routeReadBusy = false;
let routeAttempted = false;
let routeReadAt = 0;
let lastProxySignature = null;
let modeChanging = false;
let exitChanging = false;
let toggleChanging = false;
let pendingToggle = null;
let statusRead = null;
const blockedControls = new Set();
const WORKSPACES = {
  dashboard: ['让连接，流向每台设备。', '核对接管范围，再选择你的出网路线。'],
  nodes: ['每一程，都有方向。', '选择代理组路线，管理面板订阅来源。'],
  clients: ['看见网络里的每台设备。', '设备发现来自路由器；在线不等于流量已经过代理。'],
  diagnostics: ['找到连接的断点。', '按实际检测结果定位数据面、节点和网络问题。'],
  logs: ['照顾网络的每一天。', '更新路由器客户端，查看执行进度与日志。'],
};

function blockControls() {
  document.querySelectorAll('button:not(.tab-btn):not(#btn-quick-refresh):not(#router-theme):not([data-open-tab]), input').forEach((el) => {
    if (!el.disabled) { blockedControls.add(el); el.disabled = true; }
  });
}
function restoreControls() {
  blockedControls.forEach((el) => { if (document.body.contains(el)) el.disabled = false; });
  blockedControls.clear();
  // Initial loading controls were disabled in the markup.
  if (!currentState) document.querySelectorAll('#toggle, .mode-card').forEach((el) => { el.disabled = false; });
}
function coverageInfo(state) {
  const perfLive = state.perf && state.perf.state === 'on' && state.perf.live === '1';
  const running = perfLive || state.core === 'running';
  const busy = state.perf && state.perf.busy === '1';
  const mode = state.mode || 'none';
  const scope = mode === 'none' ? 'none' : state.covered || ({tun:'full',ebpf:'full',tproxy:'lan',redirect:'lan_tcp'}[mode] || 'none');
  const coverage = {full:'局域网与路由器自身',lan:'局域网流量',lan_tcp:'仅局域网 TCP',none:'没有透明接管'}[scope] || '接管范围待确认';
  const ready = running && scope !== 'none';
  return { running, mode, scope, coverage, busy,
    state: busy ? 'switching' : !running ? 'off' : !ready ? 'unknown' : scope === 'full' ? 'ready' : 'partial',
    title: busy ? '正在切换数据面。' : !running ? '代理已停用。' : !ready ? '接管尚未就绪。' : scope === 'full' ? '透明接管已就绪。' : '部分流量已接管。' };
}
function renderField(state) {
  const info = coverageInfo(state);
  $('router-field').dataset.state = info.state;
  $('rf-headline').textContent = info.title;
  $('rf-proof').textContent = '配置与内核状态 / 非出网验证';
  $('rf-summary').textContent = info.busy ? '请等待切换完成，再核对实际接管范围。' : !info.running ? '代理服务已停止，当前不作为透明代理就绪状态。' : '接管就绪不等于出口验证通过；不同分流规则可能使用不同出口。';
  $('rf-dataplane').textContent = {tun:'TUN / 标准模式',ebpf:'eBPF / 性能模式',tproxy:'TPROXY / 标准模式',redirect:'REDIRECT / TCP',none:'未检测到数据面'}[info.mode] || info.mode;
  $('rf-mode').textContent = {tun:'TUN',ebpf:'eBPF / dae',tproxy:'TPROXY',redirect:'REDIRECT',none:'未接管'}[info.mode] || info.mode;
  $('rf-coverage').textContent = info.running ? info.coverage : '当前没有透明代理';
  $('rf-scope-tag').textContent = info.busy ? '切换中' : info.state === 'ready' ? '范围已回报' : info.state === 'partial' ? '部分接管' : '待就绪';
  $('rf-ipv6').textContent = !info.running ? '代理未运行' : state.ipv6 === '1' || state.ipv6 === 1 ? '已报告接管' : state.ipv6 === '0' || state.ipv6 === 0 ? '未接管 · 直接出网' : '尚未报告';
  $('rf-policy').textContent = state.perf && state.perf.live === '1' ? '性能模式统一组' : {rule:'智能分流',global:'全局代理',direct:'全局直连'}[state.routing_mode] || '尚未报告';
  if ($('rf-exit')) $('rf-exit').textContent = {follow:'跟随面板',entry:'入口直出',smart:'智能出口',landing:'落地出口'}[state.exit_mode] || state.exit_mode || '跟随面板';
  $('rf-sources').textContent = `${(state.servers || []).length} 个已登记来源`;
  $('rf-applied').textContent = state.applied_rev ? String(state.applied_rev).slice(0,12) : '接口未提供版本记录';
  $('rf-updated').textContent = new Date(lastReadAt).toLocaleTimeString('zh-CN',{hour12:false});
  // 转发卸载: tproxy/redirect 档下开着 = 已建立连接可能绕过代理直出 WAN (连接跟踪被
  // 卸载, 不再逐个过规则)。如实显示并给一键修复 —— tun/ebpf 走路由不受它影响, 只提醒这两档。
  const offloadOn = info.running && String(state.offload ?? '') === '1' && ['tproxy', 'redirect'].includes(info.mode);
  const offBtn = $('rf-offload-fix');
  if (offBtn) offBtn.style.display = offloadOn ? '' : 'none';
  $('rf-evidence').textContent = state.ipv6 === '0' ? 'IPv6 未接管，仍会直接出网。WAN 计数包含直连与代理，不代表代理专用流量。' : offloadOn ? '转发卸载开着：已建立的连接可能绕过代理直出 WAN。点「修复转发卸载」一键关闭（只动两个开关并重载防火墙）。' : info.mode === 'redirect' ? 'REDIRECT 仅接管局域网 TCP —— 语音、游戏与 QUIC 应用会不可用或回落，需要 TUN 或 TPROXY 档。' : info.mode === 'tproxy' ? 'TPROXY 不包含路由器自身；请用网络体检核对实际出口。' : '应用版本是历史记录；当前运行与出口可用性仍需分别核对。';
  $('hero-sub-text').textContent = `${info.running ? info.coverage : '代理服务未运行'}；分流策略只作用于已接管的流量。`;
  if (!info.running) {
    $('rf-route').textContent = '未启用代理转发';
  } else if (info.mode === 'ebpf') {
    $('rf-route').textContent = '性能模式统一组';
  } else if (!proxiesData) {
    $('rf-route').textContent = '等待代理组回报';
  } else {
    const key = primaryProxyGroup(proxiesData);
    $('rf-route').textContent = (proxiesData[key] || {}).now || '尚未选择';
  }
}
function staleField(message, authorization) {
  $('router-field').dataset.state = authorization ? 'locked' : 'stale';
  $('rf-headline').textContent = authorization ? '需要授权后读取。' : '状态暂时不可用。';
  $('rf-proof').textContent = authorization ? '尚未授权' : '连接中断 / 上次状态';
  $('rf-summary').textContent = authorization ? '登录 LuCI，或使用路由器终端 zeroproxy ui 打印的授权地址。' : '保留上次读数，请刷新重试；恢复后会先读取实际状态。';
  $('rf-evidence').textContent = message;
  $('rf-coverage').textContent = '当前范围无法确认';
  $('rf-scope-tag').textContent = '状态未知';
  $('rf-rate').textContent = '—';
  $('perf-pill').textContent = '上次状态 · 未刷新';
  $('perf-cap').textContent = '当前性能模式状态无法确认';
  lastWanTime = 0; lastRxBytes = null; lastTxBytes = null;
  blockControls();
}


function toast(msg) {
  const el = $('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('on');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('on'), 2600);
}

const esc = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

const unesc = (s) => String(s || '').replace(/\\n/g, '\n');

async function call(path, body) {
  if (body !== undefined && ['stale','locked','loading'].includes($('router-field').dataset.state)) throw new Error('请先刷新并确认路由器状态，再执行操作');
  const res = await fetch(API + '?a=' + path + (TOKEN ? '&k=' + encodeURIComponent(TOKEN) : ''), body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let data;
  try {
    data = await res.json();
  } catch (e) {
    const error = new Error('路由器返回了无法解析的内容 (uhttpd 的 CGI 可能没生效)'); error.status=res.status; throw error;
  }
  // CGI 与 zpcore 的这两个接口透传 mihomo JSON，没有统一的 ok 字段。
  // 只对已知结构兼容；鉴权失败、显式错误及其他操作仍需正常成功响应。
  const rawReply = data && data.ok === undefined && !data.error && (
    path === 'proxies' && data.proxies && typeof data.proxies === 'object' && !Array.isArray(data.proxies) ||
    path === 'test-delay' && typeof data.delay === 'number' && Number.isFinite(data.delay) && data.delay >= 0
  );
  if (!res.ok || !data || (data.ok !== true && !rawReply)) { const error = new Error(data && data.error || '操作失败'); error.status = res.status; throw error; }
  return data;
}

// ---------------------------------------------------------------- 选项卡切换
function initTabs() {
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.onclick = () => {
      const tab = btn.dataset.tab;
      switchTab(tab, true);
    };
  });
}

function switchTab(tab, focus = false) {
  if (!WORKSPACES[tab]) return;
  activeTab = tab;
  try { sessionStorage.setItem('zp-router-tab',tab); } catch(e) {}
  document.querySelectorAll('.tab-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.tab === tab);
    if (b.dataset.tab === tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  document.querySelectorAll('.tab-pane').forEach((p) => {
    p.hidden = p.id !== 'tab-' + tab;
  });
  $('router-heading').textContent = EMBEDDED ? {dashboard:'网络接管',nodes:'路线与订阅',clients:'局域网设备',diagnostics:'网络诊断',logs:'维护与日志'}[tab] : WORKSPACES[tab][0];
  $('router-description').textContent = WORKSPACES[tab][1];
  document.title = 'ZeroProxy · ' + {dashboard:'网络',nodes:'路线',clients:'设备',diagnostics:'诊断',logs:'维护'}[tab];
  if (focus) { $('router-heading').focus({preventScroll:true}); window.scrollTo({top:0,behavior:'auto'}); }
  if (tab === 'nodes') loadProxies();
  if (tab === 'clients') loadClients();
  if (tab === 'logs') loadLog();
}

// ---------------------------------------------------------------- 状态渲染
function render(state) {
  restoreControls();
  lastReadAt = Date.now();
  currentState = state;
  $('sub').style.color = "";
  renderField(state);
  if (window.zpPerf) window.zpPerf.render(state);

  const MODE_TEXT = {
    ebpf: '内核态 eBPF 分流 (直连流量真旁路)',
    tun: 'TUN 全屋透明代理 (含路由器自身)',
    tproxy: 'tproxy 全屋透明代理 (路由器自身除外)',
    redirect: 'iptables REDIRECT — 仅局域网 TCP, 不含 UDP',
    none: '未接管 — 只有本机代理端口可用',
  };
  const modeText = MODE_TEXT[state.mode] || MODE_TEXT.none;
  const perfOn = !!(state.perf && state.perf.state === 'on' && state.perf.live === '1');
  
  let summary = perfOn
    ? `性能模式运行中 · ${modeText}${state.perf.exit_ip ? ' · 出口 ' + state.perf.exit_ip : ''}`
    : state.core === 'running'
      ? `内核运行中 · ${modeText}`
      : '内核已停止 — 全屋按普通方式上网';

  if (state.core === 'running' && state.mode === 'none' && state.why) {
    summary += ` · ${state.why}`;
  }
  if (state.core === 'running' && state.mode !== 'none' && state.ipv6 === '0') {
    summary += ' · IPv6 未代理（需核对防护）';
  }
  if (state.core === 'running' && state.mode !== 'none' && state.mode !== 'ebpf' && state.packets === 0) {
    summary += ' · 规则上还没有流量经过';
  } else if (state.core === 'running' && state.mode !== 'ebpf' && state.packets > 0) {
    summary += ` · 已有 ${state.packets} 个包经过`;
  }
  
  $('sub').textContent = summary;
  $('mode').textContent = state.client ? `v${state.client}` : '';

  // 状态点样式
  const dot = $('status-dot');
  if (dot) {
    dot.className = 'dot ' + (perfOn ? 'boost live' : state.core === 'running' ? 'ok live' : 'off');
  }

  // 总开关
  const on = perfOn || state.core === 'running';
  if (pendingToggle && on === pendingToggle.on) pendingToggle = null;
  if (pendingToggle && Date.now() - pendingToggle.at > 30000) {
    pendingToggle = null; toast('尚未确认开关已应用，请核对路由器实际状态');
  }
  $('toggle').checked = on;
  $('toggle').disabled = toggleChanging || !!pendingToggle || !!(state.perf && state.perf.busy === '1');
  $('toggle-txt').textContent = state.perf && state.perf.busy === '1' ? '切换中' : pendingToggle ? '等待回报' : on ? '开' : '关';

  // 分流模式高亮
  const rmode = state.routing_mode || 'rule';
  document.querySelectorAll('.mode-card[data-mode]').forEach((mc) => {
    const unavailable = perfOn || !!(state.perf && state.perf.busy === '1');
    mc.disabled = modeChanging || unavailable;
    mc.title = unavailable ? '性能模式或数据面切换中，标准模式策略当前不可用' : '';
    mc.classList.toggle('active', !unavailable && mc.dataset.mode === rmode);
    mc.setAttribute('aria-pressed', String(!unavailable && mc.dataset.mode === rmode));
  });
  const emode = state.exit_mode || 'follow';
  document.querySelectorAll('.mode-card[data-exit]').forEach((mc) => {
    mc.disabled = !!exitChanging;
    mc.classList.toggle('active', mc.dataset.exit === emode);
    mc.setAttribute('aria-pressed', String(mc.dataset.exit === emode));
  });

  // WAN counters include all traffic. Never infer upload from a fixed ratio.
  const now = Date.now();
  const counter = (value) => /^\d+$/.test(String(value)) ? Number(value) : null;
  const currentWan = counter(state.wan), rx = counter(state.wan_rx), tx = counter(state.wan_tx);
  const seconds = lastWanTime && now > lastWanTime ? (now - lastWanTime) / 1000 : 0;
  const speed = (value) => value >= 1024 * 1024 ? (value / 1024 / 1024).toFixed(1) + ' MB/s' : Math.round(value / 1024) + ' KB/s';
  const rate = (value, before) => seconds && value !== null && before !== null && value >= before ? speed((value-before)/seconds) : '—';
  $('rf-rate').textContent = rate(currentWan, lastWanBytes);
  $('stat-down').textContent = rate(rx,lastRxBytes);
  $('stat-up').textContent = rate(tx,lastTxBytes);
  $('stat-down-sub').textContent = rx === null ? '接口未提供下载计数，不推算' : 'WAN 接收；包含直连与代理';
  $('stat-up-sub').textContent = tx === null ? '接口未提供上传计数，不推算' : 'WAN 发送；包含直连与代理';
  lastWanBytes = currentWan; lastWanTime = currentWan === null ? 0 : now;
  lastRxBytes = rx; lastTxBytes = tx;
  $('stat-packets').textContent = state.mode === 'ebpf' || state.packets === undefined ? '—' : Number(state.packets).toLocaleString();
  $('stat-wan').textContent = currentWan === null ? '—' : (currentWan / (1024 * 1024)).toFixed(1) + ' MB';

  // 渲染服务器列表
  renderServers(state.servers || []);
}

function extractPairUrl(raw) {
  if (!raw) return '';
  let trimmed = String(raw).trim();
  trimmed = trimmed.replace(/^["']|["']$/g, '');
  // 智能从 curl / wget 等命令中提取短链配对 URL，如 https://domain:port/c/shortcode
  const match = trimmed.match(/(https?:\/\/[^\s"'`<>|]+?\/c\/[a-zA-Z0-9_-]+)/i);
  if (match) return match[1];
  // 匹配类似 domain.com:8899/c/shortcode (缺少协议头)
  const noProtoMatch = trimmed.match(/([a-zA-Z0-9.-]+:\d+\/c\/[a-zA-Z0-9_-]+)/i);
  if (noProtoMatch) return 'https://' + noProtoMatch[1];
  // 兜底提取普通 http/https URL
  const urlMatch = trimmed.match(/(https?:\/\/[^\s"'`<>|]+)/i);
  if (urlMatch) return urlMatch[1];
  return trimmed;
}

function renderServers(servers) {
  const container = $('servers');
  if (!container) return;
  const jumpLink = $('panel-direct-jump');
  if (jumpLink) {
    const primary = servers.find((s) => s.primary) || servers[0];
    if (primary && primary.base) {
      jumpLink.href = primary.base.replace(/\/+$/, '') + '/#sec-clients';
      jumpLink.title = `在浏览器新标签页打开主控面板客户端管理页 (${primary.base})`;
      jumpLink.style.display = 'inline-flex';
    } else {
      jumpLink.style.display = 'none';
    }
  }
  const signature = JSON.stringify(servers);
  if (signature === lastServerSignature) return;
  lastServerSignature = signature;
  if (!servers.length) {
    container.innerHTML = '<div class="empty">还没有接入任何面板订阅源 — 请在下方添加一台。</div>';
    return;
  }
  container.innerHTML = servers.map((s) => {
    let host = s.base;
    try {
      const u = new URL(s.base);
      host = u.host + (u.pathname !== '/' ? u.pathname : '');
    } catch {}
    const isPrimary = !!s.primary;
    const badge = isPrimary
      ? '<span class="pill ok">主控制面板</span>'
      : '<span class="pill">聚合订阅源</span>';
    return `
    <div class="srv" data-key="${esc(s.key)}">
      <div class="info">
        <div class="srv-header">
          <span class="nm">${esc(host)}</span>
          ${badge}
        </div>
        <div class="bs" title="${esc(s.base)}">${esc(s.base)}</div>
        <div class="srv-meta">
          <span>设备 ID: <code class="mono">${esc(s.id)}</code></span>
          <span>存储标识: ${esc(s.key)}</span>
        </div>
      </div>
      <div class="srv-actions">
        <button class="btn small" data-sync="${esc(s.key)}" title="重新从该面板拉取最新节点与规则">同步</button>
        <button class="btn small danger" data-drop="${esc(s.key)}" data-primary="${isPrimary}">移除</button>
      </div>
    </div>`;
  }).join('');

  container.querySelectorAll('[data-sync]').forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      const oldText = btn.textContent;
      btn.textContent = '同步中…';
      try {
        const r = await call('refresh', {});
        toast(unesc(r.message).split('\n')[0] || '已同步节点');
        await load();
      } catch (e) {
        toast(e.message);
      } finally {
        btn.disabled = false;
        btn.textContent = oldText;
      }
    };
  });

  container.querySelectorAll('[data-drop]').forEach((btn) => {
    btn.onclick = async () => {
      const key = btn.dataset.drop;
      const isPrimary = btn.dataset.primary === 'true';
      const allSrvs = container.querySelectorAll('.srv');
      let promptMsg = `确定移除订阅面板「${key}」？\n这台路由器将不再使用它上面的节点。`;
      if (allSrvs.length <= 1) {
        promptMsg = `⚠️ 警告：这是当前接入的【唯一】订阅源！\n\n移除后全屋代理将失去节点订阅并恢复普通上网。\n确定要移除「${key}」吗？`;
      } else if (isPrimary) {
        promptMsg = `⚠️ 提示：「${key}」是当前的主控制面板！\n\n移除后客户端更新将暂停，直到设置新的主面板。\n确定要移除吗？`;
      }
      if (!confirm(promptMsg)) return;

      const srvEl = btn.closest('.srv');
      btn.disabled = true;
      const oldText = btn.textContent;
      btn.textContent = '正在移除…';
      if (srvEl) {
        srvEl.style.transition = 'opacity .24s var(--ease), transform .24s var(--ease)';
        srvEl.style.opacity = '0.5';
        srvEl.style.pointerEvents = 'none';
      }
      try {
        const r = await call('drop', { key });
        if (srvEl) {
          srvEl.style.transition = 'all .32s var(--ease)';
          srvEl.style.opacity = '0';
          srvEl.style.transform = 'scale(0.96)';
          srvEl.style.maxHeight = '0';
          srvEl.style.paddingTop = '0';
          srvEl.style.paddingBottom = '0';
          srvEl.style.marginTop = '0';
          srvEl.style.marginBottom = '0';
          srvEl.style.overflow = 'hidden';
          await new Promise((res) => setTimeout(res, 280));
        }
        toast(unesc(r.message || '已移除').split('\n')[0]);
        await load();
      } catch (e) {
        toast(e.message);
        btn.disabled = false;
        btn.textContent = oldText;
        if (srvEl) {
          srvEl.style.opacity = '1';
          srvEl.style.pointerEvents = '';
        }
      }
    };
  });
}

function locked(msg) {
  staleField(msg, true);
  lastServerSignature = null;
  $('sub').textContent = msg;
  $('sub').style.color = 'var(--err)';
  $('toggle').disabled = true;
  $('toggle-txt').textContent = '未授权';
  for (const id of ['add', 'refresh', 'url', 'toggle', 'btn-doctor', 'btn-bench', 'btn-revert']) {
    const el = $(id);
    if (el) el.disabled = true;
  }
  $('servers').innerHTML = `
    <div class="empty">
      未授权 — 这个页面读不到状态，开关和按钮也都不可用。<br><br>
      在路由器终端 (SSH) 里执行 <b class="mono">zeroproxy ui</b>，用它打印出来的带
      <span class="mono">?k=…</span> 的地址打开本页；打开一次之后，同一浏览器再用普通地址进来也认。<br>
      不开浏览器也行: <span class="mono">zeroproxy status | on | off</span>。
    </div>`;
}

function load() {
  if (!statusRead) statusRead = loadStatus().finally(()=>{statusRead=null;});
  return statusRead;
}

async function loadStatus() {
  try {
    const s = await call('status');
    render(s);
    if ((!routeAttempted || Date.now()-routeReadAt > 15000) && s.core === 'running' && s.mode !== 'ebpf') { routeAttempted = true; loadProxies(); }
  } catch (e) {
    if (e.status === 401 || e.status === 403 || /未登录|未授权|令牌/.test(e.message)) locked(e.message);
    else { $('sub').textContent = '状态读取失败 · 正在重试'; staleField(e.message, false); }
  }
}

// ---------------------------------------------------------------- 节点选择与测速
async function loadProxies() {
  const container = $('nodes-container');
  if (!container || routeReadBusy) return;
  if (currentState && currentState.mode === 'ebpf') {
    container.innerHTML = '<div class="empty">性能模式使用统一代理组；标准模式的独立组选项当前不可用。</div>';
    $('cur-node-title').textContent = '性能模式统一组';
    $('cur-node-meta').textContent = '切回标准模式后可查看和选择独立代理组路线。';
    $('cur-node-delay').textContent = '标准组接口不适用';
    $('btn-ping-all').disabled = true;
    lastProxySignature = null;
    return;
  }
  if (currentState && !['stale','locked'].includes($('router-field').dataset.state)) $('btn-ping-all').disabled = false;
  routeReadBusy = true;
  routeReadAt = Date.now();
  try {
    const data = await call('proxies');
    proxiesData = data.proxies || {};
    renderProxies(proxiesData);
  } catch (e) {
    proxiesData = null;
    $('cur-node-title').textContent = '代理组状态未知';
    $('cur-node-meta').textContent = '节点接口未返回有效结果；请重试或在诊断工作区检查控制接口。';
    $('cur-node-delay').textContent = '未取得状态';
    $('cur-node-delay').className = 'pill';
    $('btn-ping-all').disabled = true;
    container.innerHTML = `<div class="empty">无法获取节点列表: ${esc(e.message)}（内核正在运行吗？）</div>`;
    $('rf-route').textContent = '代理组状态未知';
    lastProxySignature = null;
  } finally { routeReadBusy = false; }
}

function primaryProxyGroup(proxies) {
  const keys = Object.keys(proxies).filter((key) => Array.isArray(proxies[key] && proxies[key].all));
  if (currentState && currentState.routing_mode === 'global' && keys.includes('GLOBAL')) return 'GLOBAL';
  return keys.find((key) => key.includes('节点选择')) || keys.find((key) => key === 'GLOBAL') || keys[0];
}

function renderProxies(proxies) {
  const container = $('nodes-container');
  if (!container) return;

  const groupKey = primaryProxyGroup(proxies);
  const group = proxies[groupKey];

  if (!group || !group.all || !group.all.length) {
    proxiesData = null;
    $('cur-node-title').textContent = '尚无可用代理组';
    $('cur-node-meta').textContent = '请先同步订阅，再重新读取节点列表。';
    $('cur-node-delay').textContent = '未取得状态';
    $('cur-node-delay').className = 'pill';
    $('btn-ping-all').disabled = true;
    $('rf-route').textContent = '尚无可用代理组';
    lastProxySignature = null;
    container.innerHTML = '<div class="empty">当前配置中没有找到可用节点。请确认是否已接入面板。</div>';
    return;
  }

  const currentSelected = group.now || '';
  if (currentState && currentState.mode !== 'ebpf') $('rf-route').textContent = currentSelected || '尚未选择';
  $('rf-route-note').textContent = '当前选组 / 分流出口可能不同';
  if ($('cur-node-meta')) $('cur-node-meta').textContent = '当前代理组的选择，不等于所有分流都经过这条路线。';
  if ($('cur-node-delay')) $('cur-node-delay').textContent = '已选中 · 未代表出网验证';
  if ($('cur-node-title')) {
    $('cur-node-title').textContent = currentSelected || '自动选择';
  }

  const signature = JSON.stringify([groupKey, proxies]);
  if (signature === lastProxySignature) return;
  lastProxySignature = signature;

  // 渲染所有候选节点
  const nodesHtml = group.all.map((name) => {
    const info = proxies[name] || {};
    const isActive = name === currentSelected;
    const history = info.history || [];
    const lastDelay = history.length ? history[history.length - 1].delay : null;
    const delayText = lastDelay > 0 ? `${lastDelay} ms` : lastDelay === 0 ? '探测失败' : '测速';
    const delayClass = lastDelay === null ? 'none' : lastDelay <= 0 ? 'bad' : lastDelay < 120 ? 'good' : lastDelay < 260 ? 'mid' : 'bad';
    const proto = info.type || 'Proxy';

    return `
      <div class="node-card ${isActive ? 'active' : ''}" data-node="${esc(name)}">
        <div class="node-info">
          <div class="node-name">
            ${isActive ? '<span class="dot ok"></span>' : '<span class="dot off"></span>'}
            ${esc(name)}
          </div>
          <div class="node-meta">协议: ${esc(proto)} · ${isActive ? '当前组选中' : '选择后会立即提交到代理组'}</div>
        </div>
        <div class="row" style="gap:8px">
          <button type="button" class="node-ping ${delayClass}" data-ping="${esc(name)}" title="点击测试此节点延迟">${delayText}</button>
          ${!isActive ? `<button class="btn small" data-select="${esc(name)}">选择</button>` : '<span class="pill ok" style="font-size:11px">已选中</span>'}
        </div>
      </div>
    `;
  }).join('');

  container.innerHTML = nodesHtml;

  // 绑定选择节点
  container.querySelectorAll('[data-select]').forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const nodeName = btn.dataset.select;
      btn.disabled = true;
      btn.textContent = '切换中…';
      try {
        await call('select-node', { group: groupKey, name: nodeName });
        toast(`已切换出海路线: ${nodeName}`);
        await loadProxies();
      } catch (err) {
        toast(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = '选择';
      }
    };
  });

  // 绑定单个测速
  container.querySelectorAll('[data-ping]').forEach((el) => {
    el.onclick = async (e) => {
      e.stopPropagation();
      const nodeName = el.dataset.ping;
      el.textContent = '…';
      try {
        const res = await call('test-delay', { name: nodeName });
        const delay = res.delay || 0;
        el.textContent = delay > 0 ? `${delay} ms` : '探测失败';
        el.className = 'node-ping ' + (delay <= 0 ? 'bad' : delay < 120 ? 'good' : delay < 260 ? 'mid' : 'bad');
      } catch (err) {
        el.textContent = '失败';
        el.className = 'node-ping bad';
      }
    };
  });
}

// 一键测速所有节点
if ($('btn-ping-all')) {
  $('btn-ping-all').onclick = async () => {
    const btn = $('btn-ping-all');
    btn.disabled = true;
    btn.textContent = '测速中…';
    const pingEls = document.querySelectorAll('[data-ping]');
    for (const el of pingEls) {
      const nodeName = el.dataset.ping;
      el.textContent = '…';
      try {
        const res = await call('test-delay', { name: nodeName });
        const delay = res.delay || 0;
        el.textContent = delay > 0 ? `${delay} ms` : '探测失败';
        el.className = 'node-ping ' + (delay <= 0 ? 'bad' : delay < 120 ? 'good' : delay < 260 ? 'mid' : 'bad');
      } catch (err) {
        el.textContent = '探测失败';
        el.className = 'node-ping bad';
      }
    }
    btn.disabled = false;
    btn.textContent = '一键测速全部';
    toast('全节点测速完成');
  };
}

// ---------------------------------------------------------------- 分流策略切换
document.querySelectorAll('.mode-card[data-mode]').forEach((mc) => {
  mc.onclick = async () => {
    const mode = mc.dataset.mode;
    if (mc.disabled) return;
    modeChanging = true;
    document.querySelectorAll('.mode-card[data-mode]').forEach((el)=>{el.disabled=true;});
    try {
      await call('mode', { mode });
      toast(`分流策略已切换为: ${mode === 'rule' ? '智能分流' : mode === 'global' ? '全局代理' : '全局直连'}`);
      await load();
    } catch (e) {
      toast(e.message);
    } finally {
      modeChanging = false;
      if (currentState && !['stale','locked'].includes($('router-field').dataset.state)) document.querySelectorAll('.mode-card[data-mode]').forEach((el)=>{el.disabled=!!(currentState.perf && (currentState.perf.live==='1' || currentState.perf.busy==='1'));});
    }
  };
});

document.querySelectorAll('.mode-card[data-exit]').forEach((mc) => {
  mc.onclick = async () => {
    const exit = mc.dataset.exit;
    if (mc.disabled) return;
    exitChanging = true;
    document.querySelectorAll('.mode-card[data-exit]').forEach((el) => { el.disabled = true; });
    try {
      await call('exit', { exit });
      toast(`出口已切换为: ${{follow:'跟随面板',entry:'入口直出',smart:'智能出口',landing:'落地出口'}[exit] || exit}`);
      await load();
    } catch (e) {
      toast(e.message);
    } finally {
      exitChanging = false;
      document.querySelectorAll('.mode-card[data-exit]').forEach((el) => { el.disabled = false; });
    }
  };
});

// ---------------------------------------------------------------- 局域网在线设备
async function loadClients() {
  const tbody = $('device-tbody');
  if (!tbody) return;
  tbody.innerHTML = '<tr><td colspan="4" class="empty">正在读取局域网设备发现记录…</td></tr>';
  try {
    const res = await call('clients');
    const clients = res.clients || [];
    if (!clients.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty">暂未发现局域网 DHCP 寻址设备</td></tr>';
      return;
    }
    tbody.innerHTML = clients.map((c) => `
      <tr>
        <td style="font-weight:600">${esc(c.name || '局域网终端')}</td>
        <td class="mono">${esc(c.ip)}</td>
        <td class="mono fs-xs muted">${esc(c.mac || '—')}</td>
        <td><span class="pill" style="font-size:11px"><span class="dot"></span>已发现</span></td>
      </tr>
    `).join('');
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty">读取设备失败: ${esc(e.message)}</td></tr>`;
  }
}
if ($('btn-refresh-clients')) $('btn-refresh-clients').onclick = loadClients;

// ---------------------------------------------------------------- 网络体检与诊断
if ($('btn-doctor')) {
  $('btn-doctor').onclick = async () => {
    const btn = $('btn-doctor');
    const out = $('doctor-res');
    btn.disabled = true;
    btn.textContent = '正在体检…';
    out.textContent = '正在对网关、数据面、入口丢包率与出口通畅性执行逐项探测…\n（通常需要 5~10 秒，请稍候）';
    try {
      const res = await call('doctor');
      out.textContent = unesc(res.report || '体检完成');
      toast('网络体检完成');
    } catch (e) {
      out.textContent = '体检执行失败: ' + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = '开始网络体检';
    }
  };
}

if ($('btn-bench')) {
  $('btn-bench').onclick = async () => {
    const btn = $('btn-bench');
    const out = $('tool-res');
    out.style.display = 'block';
    out.textContent = '正在进行直连 vs 经代理基准测速…';
    btn.disabled = true;
    try {
      const res = await call('bench');
      out.textContent = unesc(res.message || '测速完成');
    } catch (e) {
      out.textContent = '测速失败: ' + e.message;
    } finally {
      btn.disabled = false;
    }
  };
}

if ($('btn-revert')) {
  $('btn-revert').onclick = async () => {
    const btn = $('btn-revert');
    const out = $('tool-res');
    out.style.display = 'block';
    out.textContent = '正在与装机前 baseline 快照逐条比对规则…';
    btn.disabled = true;
    try {
      const res = await call('revert');
      out.textContent = unesc(res.message || '比对完成');
    } catch (e) {
      out.textContent = '比对失败: ' + e.message;
    } finally {
      btn.disabled = false;
    }
  };
}

// ---------------------------------------------------------------- 日志与过滤
async function loadLog() {
  const el = $('log');
  if (!el) return;
  try {
    const res = await call('log');
    fullLogContent = unesc(res.log || '(暂无日志记录)');
    applyLogFilter();
  } catch (e) {
    el.textContent = '读取日志失败: ' + e.message;
  }
}

function applyLogFilter() {
  const el = $('log');
  if (!el) return;
  const filter = ($('log-filter') ? $('log-filter').value.trim().toLowerCase() : '');
  if (!filter) {
    el.textContent = fullLogContent;
    return;
  }
  const lines = fullLogContent.split('\n');
  const matched = lines.filter((l) => l.toLowerCase().includes(filter));
  el.textContent = matched.length ? matched.join('\n') : `(未找到包含 "${filter}" 的日志行)`;
}

if ($('log-filter')) $('log-filter').oninput = applyLogFilter;
if ($('btn-refresh-log')) $('btn-refresh-log').onclick = loadLog;
if ($('btn-copy-log')) {
  $('btn-copy-log').onclick = () => {
    navigator.clipboard.writeText(fullLogContent).then(() => {
      toast('日志已复制到剪贴板');
    }).catch(() => {
      toast('复制失败，请手动全选复制');
    });
  };
}

// ---------------------------------------------------------------- 总开关与控制
$('toggle').onchange = async (ev) => {
  const on = ev.target.checked;
  toggleChanging = true; $('toggle').disabled = true; $('toggle-txt').textContent = '提交中…';
  try {
    const r = await call('toggle', { on });
    pendingToggle = {on,at:Date.now()};
    toast(unesc(r.message).split('\n')[0]);
  } catch (e) {
    toast(e.message);
  } finally {
    toggleChanging = false;
    await load();
  }
};

$('add').onclick = async () => {
  let url = $('url').value.trim();
  if (!url) {
    toast('请输入或粘贴面板配对链接');
    return;
  }
  url = extractPairUrl(url);
  const btn = $('add');
  btn.disabled = true;
  const replaceChecked = $('chk-replace') && $('chk-replace').checked;
  $('add-hint').textContent = '正在连接面板并拉取节点订阅…(约 10 秒)';
  $('add-hint').style.color = 'var(--sub)';
  try {
    let r;
    try {
      r = await call('add', { url, replace: replaceChecked });
    } catch (err) {
      if (err.message && err.message.includes('--replace')) {
        const wantReplace = confirm(
          '检测到该路由器已接入其他主面板。\n\n' +
          '【确定】更换主控制面板（以新面板为主控并拉取最新配置）\n' +
          '【取消】取消接入操作'
        );
        if (wantReplace) {
          r = await call('add', { url, replace: true });
        } else {
          throw err;
        }
      } else {
        throw err;
      }
    }
    toast(unesc(r.message).split('\n')[0]);
    $('url').value = '';
    if ($('chk-replace')) $('chk-replace').checked = false;
    if ($('url-preview')) $('url-preview').classList.add('hidden');
    $('add-hint').textContent = '';
    await load();
  } catch (e) {
    $('add-hint').textContent = e.message;
    $('add-hint').style.color = 'var(--err)';
  } finally {
    btn.disabled = false;
  }
};

$('refresh').onclick = async () => {
  const btn = $('refresh');
  btn.disabled = true;
  try {
    const r = await call('refresh', {});
    toast(unesc(r.message).split('\n')[0] || '已重新拉取');
    await load();
  } catch (e) {
    toast(e.message);
  } finally {
    btn.disabled = false;
  }
};

if ($('btn-quick-refresh')) {
  $('btn-quick-refresh').onclick = async () => {
    toast('正在刷新…');
    await load();
  };
}

// ---------------------------------------------------------------- 一键更新客户端与进度状态机
const UPDATE_STEPS = [
  ['检查环境', '检查环境'],
  ['接入账号', '接入账号'],
  ['探测网络数据面能力', '探测数据面能力'],
  ['下载代理内核', '下载代理内核'],
  ['写入运行文件', '写入运行文件'],
  ['准备分流数据库', '分流数据库'],
  ['拉取配置', '拉取配置'],
  ['准备本地控制面', '本地控制面'],
  ['安装网页管理界面', '管理界面'],
  ['启动并自检', '启动与自检'],
];
let updTimer = null;
let updLeaving = false;
let updArmed = false;
const UPD_SILENT_MS = parseInt((window.ZP_UPD_SILENT_MS || '45000'), 10);
let updLastChange = 0;
let updLastMsg = null;
let updSilentNote = false;

function updParse(text) {
  const out = { step: -1, name: '', exit: null, skip: false, from: '', to: '', live: '' };
  String(text || '').split('\n').forEach((raw) => {
    const line = raw.replace(/\r/g, '').trim();
    if (!line) return;
    const ver = line.match(/^面板版本 v([\d.]+) \(本机 v([\d.]+)\)/);
    if (ver) { out.to = ver[1]; out.from = ver[2]; return; }
    const ex = line.match(/^EXIT=(\d+)/);
    if (ex) { out.exit = parseInt(ex[1], 10); return; }
    if (line === "SKIP=1") { out.skip = true; out.exit = -1; return; }
    const st = line.match(/^==>\s*(.*)$/);
    if (st) {
      out.name = st[1];
      out.step = UPDATE_STEPS.findIndex((p) => st[1].indexOf(p[0]) >= 0);
      return;
    }
    out.live = line;
  });
  return out;
}

function updLooksLikeRun(text) {
  return /^==>/m.test(text) || /^(EXIT=\d+|SKIP=1)$/m.test(text);
}

function updRender(text) {
  const s = updParse(text);
  const total = UPDATE_STEPS.length;
  const box = $('upd');
  if (!box) return;
  const running = s.exit === null;
  const starting = running && s.step < 0;
  let pct = s.step >= 0 ? Math.round((s.step / total) * 100) : 0;
  if (s.exit === 0) pct = 100;
  if (s.exit !== null && s.exit !== 0) pct = Math.max(pct, 5);

  box.className = 'upd ' + (starting ? 'running starting'
    : running ? 'running' : (s.exit === 0 ? 'done' : 'fail'));
  if ($('upd-fill')) $('upd-fill').style.width = starting ? '' : pct + '%';
  if ($('upd-pct')) $('upd-pct').textContent = starting ? '…' : pct + '%';
  if ($('upd-ico')) $('upd-ico').textContent = running ? '↻' : (s.exit === 0 ? '✓' : '!');

  const ver = (s.from && s.to) ? ('v' + s.from + ' → v' + s.to) : '';
  if (running) {
    if ($('upd-title')) $('upd-title').textContent = starting ? '正在启动更新…' : '正在更新客户端';
    if ($('upd-sub')) $('upd-sub').textContent = [ver, s.name || '准备开始'].filter(Boolean).join(' · ');
  } else if (s.exit === 0) {
    if ($('upd-title')) $('upd-title').textContent = '更新完成';
    if ($('upd-sub')) $('upd-sub').textContent = [ver, '正在加载新版本…'].filter(Boolean).join(' · ');
  } else if (s.skip) {
    if ($('upd-title')) $('upd-title').textContent = '这次没有开始更新';
    if ($('upd-sub')) $('upd-sub').textContent = '面板上没有比本机更新的客户端，或面板暂时取不到 —— 配置没有被改动';
  } else {
    if ($('upd-title')) $('upd-title').textContent = '更新失败 (退出码 ' + s.exit + ')';
    const where = s.step >= 0 ? `卡在「${UPDATE_STEPS[s.step][1]}」; ` : '';
    if ($('upd-sub')) $('upd-sub').textContent = where + '点「重试」通常就过了; 这次没有动到现有配置';
  }

  const stopped = (!running && s.exit !== 0 && !s.skip) ? s.step : -1;
  const active = running ? s.step : total;
  if ($('upd-steps')) {
    $('upd-steps').innerHTML = UPDATE_STEPS.map((p, i) => {
      let st = '', ic = '○';
      if (stopped >= 0) {
        if (i < stopped) { st = 'ok'; ic = '✓'; }
        else if (i === stopped) { st = 'bad'; ic = '✕'; }
      } else if (i < active) { st = 'ok'; ic = '✓'; }
      else if (i === active) { st = 'doing'; ic = '⟳'; }
      return `<li class="${st}"><span class="ic">${ic}</span><span>${esc(p[1])}</span></li>`;
    }).join('');
  }
  if ($('upd-live')) $('upd-live').textContent = s.live || '';

  const silent = running && updLastChange > 0 && (Date.now() - updLastChange) > UPD_SILENT_MS;
  if ($('upd-actions')) $('upd-actions').hidden = s.exit === 0;
  if ($('upd-retry')) $('upd-retry').hidden = running && !starting && !silent;
  updBtnBusy(running && !silent);
  updSilentHint(silent);

  if (s.exit === 0 && !updLeaving) {
    updLeaving = true;
    updStop();
    setTimeout(() => {
      document.body.classList.add('zp-leaving');
      setTimeout(() => location.reload(), 420);
    }, 1500);
  }
}

async function updPoll() {
  try {
    const msg = unesc((await call('update-log')).message || '');
    const s = updParse(msg);
    if (msg !== updLastMsg) { updLastMsg = msg; updLastChange = Date.now(); }
    if (!updArmed && (!updLooksLikeRun(msg) || s.exit !== null)) return;
    updArmed = true;
    updRender(msg);
  } catch (e) {
    // 静默重试
  }
}

function updStart() {
  if (updTimer) return;
  updTimer = setInterval(updPoll, 1000);
  updPoll();
}
function updStop() {
  if (updTimer) { clearInterval(updTimer); updTimer = null; }
}

function updBtnBusy(on) {
  const btn = $('update');
  if (!btn) return;
  if (!btn.dataset.label) btn.dataset.label = btn.textContent;
  btn.disabled = on;
  btn.textContent = on ? '更新中…' : (btn.dataset.label || '更新客户端');
}

function updStarting() {
  if ($('upd')) $('upd').hidden = false;
  updRender('==> 正在取面板的安装脚本');
}

function updSilentHint(on) {
  const el = $('update-hint');
  if (!el) return;
  if (on) {
    if (updSilentNote) return;
    updSilentNote = true;
    el.textContent = '更新日志已经 ' + Math.round(UPD_SILENT_MS / 1000)
      + ' 秒没有新内容了 —— 这一次多半已经中断。点「重试」重新开始 (不会影响现有配置)。';
    el.style.color = 'var(--warn)';
  } else if (updSilentNote) {
    updSilentNote = false;
    el.textContent = '';
    el.style.color = '';
  }
}

async function runUpdate() {
  if (!confirm('从面板拉取最新客户端并重跑一次安装？\n\n过程中代理会短暂重启；配置、凭据、订阅都不受影响。')) return;
  updArmed = false;
  updLeaving = false;
  updLastChange = 0; updLastMsg = null; updSilentNote = false;
  if ($('update-hint')) {
    $('update-hint').textContent = '';
    $('update-hint').style.color = '';
  }
  updStarting();
  updStart();
  try {
    const msg = unesc((await call('update', {})).message || '');
    if (/^\s*面板版本 v/.test(msg)) {
      updArmed = true;
      updRender(msg);
      toast('更新已开始');
    } else {
      updStop();
      if ($('upd')) $('upd').hidden = true;
      updBtnBusy(false);
      if ($('update-hint')) {
        $('update-hint').textContent = msg.trim();
        $('update-hint').style.color = 'var(--warn)';
      }
      toast('没有开始更新');
    }
  } catch (e) {
    updArmed = true;
    if ($('update-hint')) {
      $('update-hint').textContent = '没能确认更新有没有开始: ' + e.message + '（下面继续按路由器自己的日志显示）';
      $('update-hint').style.color = 'var(--warn)';
    }
  }
}

$('update').onclick = runUpdate;
if ($('upd-retry')) {
  $('upd-retry').onclick = () => {
    if ($('upd')) $('upd').hidden = true;
    updLeaving = false;
    updLastChange = 0; updLastMsg = null; updSilentNote = false;
    runUpdate();
  };
}
if ($('upd-more')) {
  $('upd-more').onclick = () => {
    switchTab('logs');
  };
}

(async () => {
  try {
    const msg = unesc((await call('update-log')).message || '');
    if (updLooksLikeRun(msg) && updParse(msg).exit === null) {
      updArmed = true;
      if ($('upd')) $('upd').hidden = false;
      updRender(msg);
      updStart();
    }
  } catch (e) {}
})();

function initUrlInputHelpers() {
  const input = $('url');
  const preview = $('url-preview');
  if (!input) return;

  const updatePreview = () => {
    const raw = input.value;
    const extracted = extractPairUrl(raw);
    if (!preview) return;
    if (extracted && extracted.includes('/c/')) {
      try {
        const u = new URL(extracted);
        const code = u.pathname.split('/c/')[1] || '';
        preview.innerHTML = `<span>✓ 识别到配对短链：</span><b class="mono">${esc(u.origin + u.pathname)}</b> <span class="muted fs-xs">(配对码: ${esc(code)})</span>`;
        preview.classList.remove('hidden');
      } catch {
        preview.classList.add('hidden');
      }
    } else {
      preview.classList.add('hidden');
    }
  };

  input.addEventListener('input', updatePreview);
  input.addEventListener('paste', () => setTimeout(updatePreview, 10));

  if ($('btn-paste-url')) {
    $('btn-paste-url').onclick = async () => {
      try {
        const text = await navigator.clipboard.readText();
        if (!text) { toast('剪贴板为空'); return; }
        const extracted = extractPairUrl(text);
        input.value = extracted || text.trim();
        updatePreview();
        toast('已粘贴并自动提取配对链接');
      } catch {
        input.focus();
        toast('无法读取剪贴板，请长按输入框粘贴');
      }
    };
  }

  if ($('btn-sync-servers')) {
    $('btn-sync-servers').onclick = async () => {
      const btn = $('btn-sync-servers');
      btn.disabled = true;
      btn.textContent = '正在同步…';
      try {
        const r = await call('refresh', {});
        toast(unesc(r.message).split('\n')[0] || '已重新拉取全部订阅节点');
        await load();
      } catch (e) {
        toast(e.message);
      } finally {
        btn.disabled = false;
        btn.textContent = '同步订阅节点';
      }
    };
  }
}

document.querySelectorAll('[data-open-tab]').forEach((btn)=>{btn.onclick=()=>switchTab(btn.dataset.openTab,true);});
$('rf-doctor').onclick=()=>{switchTab('diagnostics',true);$('btn-doctor').click();};
$('rf-offload-fix').onclick=async()=>{const b=$('rf-offload-fix');b.disabled=true;try{await call('offload-fix',{});toast('转发卸载已修复，防火墙已重载');await loadStatus();}catch(e){toast(String((e&&e.message)||e));}finally{b.disabled=false;}};
$('router-theme').onclick=()=>{
  if (EMBEDDED) return;
  const theme=document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme=theme;
  try { localStorage.setItem('zp-router-theme',theme); } catch(e) {}
};

// The app owns the bridge: old/cached LuCI wrappers must also receive sizing
// and theme updates. Only same-origin DOM presentation is adjusted.
function initLuCIHost() {
  let frame, hostDocument, hostWindow;
  try {
    frame = window.frameElement;
    if (!frame) return;
    hostDocument = frame.ownerDocument;
    hostWindow = hostDocument.defaultView;
  } catch (e) { return; }
  const doc = document;
  let cleanup = () => {};
  var root = doc.documentElement, stopped = false, scheduled = 0;
  root.dataset.embedded = '1';
            root.dataset.hostBridge = 'child';
            frame.style.setProperty('max-height','none','important');
            frame.style.setProperty('min-height','0','important');
            frame.style.setProperty('width','100%','important');
  function rgb(value) {
    var match = String(value).match(/^rgba?\(\s*([\d.]+)[, ]+([\d.]+)[, ]+([\d.]+)(?:\s*[,/]\s*([\d.]+))?\s*\)$/);
    return match && (match[4] === undefined || Number(match[4]) >= 0.9) ? match.slice(1,4).map(Number) : null;
  }
  function css(c) { return 'rgb(' + c.map(Math.round).join(',') + ')'; }
  function mix(a,b,t) { return a.map(function (v,i) { return v*(1-t)+b[i]*t; }); }
  function light(c) {
    var v = c.map(function (x) { x/=255; return x<=0.04045 ? x/12.92 : Math.pow((x+0.055)/1.055,2.4); });
    return v[0]*0.2126+v[1]*0.7152+v[2]*0.0722;
  }
  function contrast(a,b) { return (Math.max(light(a),light(b))+0.05)/(Math.min(light(a),light(b))+0.05); }
  function color(el,property) { return el && rgb(hostWindow.getComputedStyle(el)[property]); }
  function theme() {
    if (stopped || !frame.isConnected) return;
    var body = hostDocument.body, host = frame.parentElement;
    var background = color(body,'backgroundColor') || color(hostDocument.documentElement,'backgroundColor') || [245,246,248];
    var surface = null;
    for (var el=host; el && el!==body; el=el.parentElement) {
      surface = color(el,'backgroundColor'); if (surface) break;
    }
    var dark = light(surface || background)<0.2;
    var card = surface || (dark ? [32,35,43] : [255,255,255]);
    var text = color(body,'color') || (dark ? [230,233,240] : [45,50,58]);
    if (contrast(text,card)<4.5) text = dark ? [230,233,240] : [45,50,58];
    var accent = null, probe = hostDocument.createElement('span');
    probe.style.display='none'; body.appendChild(probe);
    var vars=['--primary','--primary-color','--main-color','--primary-color-high'];
    for (var i=0;i<vars.length;i++) {
      probe.style.color=''; probe.style.color='var('+vars[i]+')';
      var value=rgb(hostWindow.getComputedStyle(probe).color);
      if (value && Math.max.apply(null,value)-Math.min.apply(null,value)>35 && contrast(value,card)>2) { accent=value; break; }
    }
    probe.remove();
    if (!accent) {
      var controls=hostDocument.querySelectorAll('.cbi-button-apply,.cbi-button-positive,.btn-primary,.main-left .active > a,.main-left .nav-active > a,.sidebar .active > a');
      for (var j=0;j<controls.length;j++) {
    var bg=color(controls[j],'backgroundColor');
    if (bg && Math.max.apply(null,bg)-Math.min.apply(null,bg)>35 && contrast(bg,card)>2) { accent=bg; break; }
      }
    }
    accent=accent || (dark ? [137,160,255] : [94,114,228]);
    var sub=mix(text,card,0.2), border=mix(text,card,0.78), soft=mix(accent,card,0.92);
    var tokens={bg:card,card:card,'card-sub':mix(text,card,0.96),'card-hover':soft,text:text,sub:sub,muted:sub,border:border,'border-soft':mix(text,card,0.9),accent:accent,'accent-soft':soft,boost:accent,'boost-soft':soft,field:mix(text,card,0.97),'field-ink':text,'field-muted':sub,lime:accent,'accent-ink':contrast(accent,[255,255,255])>=4.5 ? [255,255,255] : [15,23,42]};
    root.dataset.theme=dark ? 'dark' : 'light';
    root.style.colorScheme=dark ? 'dark' : 'light';
    Object.keys(tokens).forEach(function (key) { root.style.setProperty('--'+key,css(tokens[key])); });
    // Typography follows the router, without inheriting an unusually large zoom/font.
    var font=hostWindow.getComputedStyle(body).fontFamily;
    root.style.setProperty('--host-font',font);
    resize();
  }
  function resize() {
    if (stopped || !frame.isConnected) return;
    // body min-height is zero in embed mode. Unlike document.scrollHeight,
    // this can shrink again after switching from logs to a shorter tab.
    var height=Math.ceil(doc.body.getBoundingClientRect().height);
    if (height>0 && Number.isFinite(height)) {
      var next=Math.max(240,Math.min(32768,height+2));
      if (Math.abs(parseFloat(frame.style.height)-next)>1 || frame.style.getPropertyPriority('height')!=='important') frame.style.setProperty('height',next+'px','important');
    }
  }
  function queueTheme() {
    if (!frame.isConnected) { cleanup(); return; }
    if (!scheduled) scheduled=hostWindow.requestAnimationFrame(function () { scheduled=0; theme(); });
  }
  var changes=new hostWindow.MutationObserver(function (records) {
    if (!frame.isConnected) { cleanup(); return; }
    if (records.some(function (r) { return r.type==='attributes' && (r.target===hostDocument.documentElement || r.target!==frame && r.target.contains(frame)) || hostDocument.head.contains(r.target); })) queueTheme();
  });
  changes.observe(hostDocument.documentElement,{attributes:true});
  changes.observe(hostDocument.body,{attributes:true,childList:true,subtree:true});
  changes.observe(hostDocument.head,{childList:true,attributes:true,subtree:true});
  function stylesheetLoaded(event) { if (event.target.tagName==='LINK') queueTheme(); }
  hostDocument.addEventListener('load',stylesheetLoaded,true);
  var sizes=typeof hostWindow.ResizeObserver!=='undefined' ? new hostWindow.ResizeObserver(resize) : null;
  if (sizes) { sizes.observe(doc.body); sizes.observe(frame); }
  var media=hostWindow.matchMedia('(prefers-color-scheme: dark)');
  media.addEventListener('change',queueTheme);
  hostWindow.addEventListener('resize',queueTheme);
  cleanup=function () {
    stopped=true; changes.disconnect(); if(sizes)sizes.disconnect();
    if(scheduled)hostWindow.cancelAnimationFrame(scheduled);
    media.removeEventListener('change',queueTheme); hostWindow.removeEventListener('resize',queueTheme);
    hostDocument.removeEventListener('load',stylesheetLoaded,true);
    window.removeEventListener('pagehide',cleanup);
  };
  window.addEventListener('pagehide',cleanup,{once:true});
  theme();
}
window.addEventListener('pageshow',(event)=>{ if(event.persisted) initLuCIHost(); });
// Apply embedding and the default workspace even on a clean first visit.
try { initLuCIHost(); } catch(e) { console.warn('LuCI 外框适配未完成'); }
initTabs();
let initialTab = 'dashboard';
try { const tab=sessionStorage.getItem('zp-router-tab'); if (tab && WORKSPACES[tab]) initialTab = tab; } catch(e) {}
switchTab(initialTab);
initUrlInputHelpers();
load();
// 周期性轮询基本状态
setInterval(load, 5000);
