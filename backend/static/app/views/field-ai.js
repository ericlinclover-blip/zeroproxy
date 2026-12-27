/** AI 融合神经路径连接场引擎 (v5.4.12 重构 + F7 降噪纪律)。
 *
 *  架构原则 (Eric 2026-12-26 亲批):
 *    1. 路径穿过 AI 核心: 设备 (01) → AI 核心枢纽 → 5 节点神经元 (02) → 出网 (03)。
 *       核心是路径的必经枢纽, 不是旁观球。
 *    2. 神经网即路径: 突触线就是流量通道, 粒子沿真实突触贝塞尔曲线流向核心再分发
 *       到有效节点与出网; 速率严格绑定真实流量 (0 B/s 粒子完全静止, 零假动画)。
 *    3. 节点即神经元: 5 节点嵌在神经网中, 健康环 = 激活强度, 故障节点突触变红断裂
 *       (断口 + 红火花截断, 流量粒子不穿越故障突触)。
 *    4. 推理脉冲: 每分钟真实推理 (latest_infer_ts 前进) 时核心放电, 光波沿突触扩散
 *       到各节点并点亮抵达激活环 (故障节点在断口处阻断)。
 *    5. 删悬浮虚线弧; 标签贴节点不漂移; 暗色高级感、克制发光。
 *
 *  F7 降噪与降级纪律不变:
 *    - qualified !== true 前不展示概率大数字与切换建议, 面板中性展示「影子评估中」。
 *    - ai_core_enabled 关或接口失败: 隐藏 AI 面板与 AI 光效, 保留极简静态路径拓扑。
 */
import { $, esc, toast, applyWidths } from "../lib/dom.js";
import { openConfirm } from "../lib/dialog.js";
import { probeMatchesRouting } from "../lib/format.js";
import { S, reloadDash } from "../lib/state.js";
import { api } from "../lib/api.js";

/* ---------------- 模块状态 ---------------- */
let canvas = null;
let ctx = null;
let started = false;
let rafId = 0;
let lastFrame = 0;

let aiEnabled = false;
let shadow = null;
let shadowNode = "";
let requestedNode = null;
let fetchSeq = 0;
let fetchTimer = 0;
let lastInferKey = "";
let pulseActive = false;
let pulseT = 0;               // 0..1 真实推理脉冲沿突触传播进度

/* 渲染输入 (全部来自真实数据) */
let prob = null;
let qualified = false;
let connCount = 0;
let liveRateBps = 0;
let shadowRateBps = 0;
let prevTraffic = null;

const effectiveRateBps = () => (liveRateBps > 0 ? liveRateBps : (shadowRateBps > 0 ? shadowRateBps : 0));

let tier = 1;
let reduced = false;
let pageVisible = true;

const AMBIENT_BY_TIER = [14, 22, 30];
const STREAMS_BY_TIER = [16, 26, 36];
const CAP_CONNS = 120;
const REFRESH_MS = 60000;

let ambient = [];
let streams = [];

/* ---------------- 颜色与格式化 (暗色高级感, 克制发光) ---------------- */
const COL = {
  healthy: [46, 230, 168],
  shadow: [127, 178, 229],
  warn: [255, 176, 32],
  alert: [255, 77, 94],
  failed: [255, 77, 94],
  off: [120, 134, 156],
};
const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);

function colorFor(p, isQualified) {
  if (!isQualified || p == null) return COL.shadow;
  return p < 0.3 ? COL.healthy : p < 0.85 ? COL.warn : COL.alert;
}
function fmtNum(v) { return typeof v === "number" ? v.toFixed(3) : "—"; }
function fmtRate(bps) {
  if (!(bps > 0)) return "0 B/s";
  if (bps < 1024) return `${Math.round(bps)} B/s`;
  if (bps < 1024 * 1024) return `${(bps / 1024).toFixed(1)} KB/s`;
  return `${(bps / (1024 * 1024)).toFixed(2)} MB/s`;
}
function fmtInferAge(ts) {
  if (!ts) return "等待首次推理";
  const mins = Math.max(0, Math.floor((Date.now() / 1000 - ts) / 60));
  return mins <= 0 ? "刚刚推理" : `上次推理 ${mins} 分钟前`;
}

function speedFactor() {
  const rate = effectiveRateBps();
  if (!(rate > 0)) return 0;
  return clamp(Math.log2(1 + rate / 256) / 6, 0.1, 1.45);
}

function targetStreamCount() {
  const base = STREAMS_BY_TIER[tier];
  if (!(connCount > 0)) return Math.round(base * 0.45);
  return clamp(
    Math.round(base * 0.45 + (connCount / CAP_CONNS) * base * 0.55),
    Math.round(base * 0.45),
    base,
  );
}

/* ---------------- 画布与确定性粒子初始化 ---------------- */
function detectTier() {
  const mem = navigator.deviceMemory || 0;
  const cores = navigator.hardwareConcurrency || 0;
  const dpr = window.devicePixelRatio || 1;
  if (mem && mem <= 4) return 0;
  if (cores && cores <= 4) return 0;
  if (mem && mem >= 8 && cores >= 8 && dpr <= 2) return 2;
  return 1;
}

function buildField() {
  const count = AMBIENT_BY_TIER[tier];
  ambient = [];
  for (let i = 0; i < count; i += 1) {
    const a = (i / count) * Math.PI * 2 + (i % 3) * 0.21;
    const r = 0.22 + ((i * 37) % 100) / 100 * 0.42;
    ambient.push({ a, r, sp: (i % 2 ? 1 : -1) * 0.00018 });
  }
  syncStreams();
}

function syncStreams() {
  const target = targetStreamCount();
  while (streams.length < target) {
    const idx = streams.length;
    streams.push({
      t: (idx * 0.6180339887) % 1,
      s: 0.0014 + (idx % 5) * 0.00024,
      lane: idx,
    });
  }
  if (streams.length > target) streams.length = target;
}

function resizeCanvas() {
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round((canvas.offsetWidth || 640) * dpr);
  const h = Math.round((canvas.offsetHeight || 360) * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
}

/* ---------------- 节点健康度单一口径 (同步 5 节点神经元环) ---------------- */
function resolveNodeHealth(nid) {
  const nodes = S.dash?.nodes || [];
  const n = nodes.find((x) => x.id === nid);
  if (!n || !n.enabled) return { health: "off", act: 0.14 };

  const validProbe = !!(S.probeData && probeMatchesRouting(S.dash, S.probeData));
  const p = validProbe ? (S.probeData.nodes || []).find((x) => x.node === nid) : null;
  const nh = shadow?.node_health?.[nid] || null;

  if (p?.ok === false || nh?.probe_ok === false || n.service_state === "failed") {
    return { health: "failed", act: 0.94 };
  }
  // Phase A: 优先用服务端 ss -Htin TCP 重传与端侧 E2E 延迟/失败率驱动神经元健康色
  const retrans = typeof nh?.tcp_retrans_rate === "number" ? nh.tcp_retrans_rate : null;
  const cFail = typeof nh?.client_fail_rate === "number" ? nh.client_fail_rate : null;
  const realRtt = typeof nh?.real_rtt_ms === "number" ? nh.real_rtt_ms : null;
  if ((cFail != null && cFail >= 0.6) || (retrans != null && retrans >= 0.10)) {
    return { health: "alert", act: 0.95 };
  }
  if ((cFail != null && cFail >= 0.30) || (retrans != null && retrans >= 0.035) || (realRtt != null && realRtt >= 350)) {
    return { health: "warn", act: 0.78 };
  }
  if (realRtt != null && realRtt > 0) {
    return { health: "healthy", act: 0.84 };
  }
  const nProb = typeof nh?.prob === "number" ? nh.prob : (nid === shadowNode ? prob : null);
  if (aiEnabled && qualified && typeof nProb === "number") {
    if (nProb >= 0.85) return { health: "alert", act: 0.96 };
    if (nProb >= 0.30) return { health: "warn", act: 0.72 };
    return { health: "healthy", act: 0.66 + (1 - nProb) * 0.24 };
  }
  if (p?.ok === true || nh?.probe_ok === true) {
    return { health: "healthy", act: 0.76 };
  }
  return { health: "shadow", act: 0.42 };
}

function syncNeuronDomHealth() {
  const buttons = document.querySelectorAll("#field-neurons [data-neuron-id]");
  buttons.forEach((btn) => {
    const nid = btn.dataset.neuronId;
    const { health, act } = resolveNodeHealth(nid);
    btn.dataset.health = health;
    btn.style.setProperty("--act", act.toFixed(2));
  });
  const hubTag = $("#field-ai-hub-tag");
  if (hubTag) {
    if (!aiEnabled) hubTag.textContent = "直通枢纽";
    else if (qualified && prob != null && prob >= 0.85) hubTag.textContent = "AI 预警枢纽";
    else if (qualified) hubTag.textContent = "AI 核心枢纽";
    else hubTag.textContent = "AI 影子枢纽";
  }
}

/* ---------------- 几何采样: 直接读 DOM 锚点, 零漂移 ---------------- */
function measureGraph(dpr) {
  const topo = $("#field-topology");
  if (!topo) return null;
  const tr = topo.getBoundingClientRect();
  if (tr.width < 10 || tr.height < 10) return null;
  const ptOf = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {
      x: (r.left + r.width / 2 - tr.left) * dpr,
      y: (r.top + r.height / 2 - tr.top) * dpr,
    };
  };
  const client = ptOf($("#field-device .field-dot"));
  const core = ptOf($("#field-ai-hub-anchor"));
  const egress = ptOf($("#field-exit .field-dot"));
  if (!client || !core || !egress) return null;

  const nodes = [];
  document.querySelectorAll("#field-neurons [data-neuron-id]").forEach((btn) => {
    const inPt = ptOf(btn.querySelector(".neuron-dot"));
    const outPt = ptOf(btn.querySelector(".neuron-out"));
    if (!inPt || !outPt) return;
    const nid = btn.dataset.neuronId;
    const { health, act } = resolveNodeHealth(nid);
    nodes.push({
      id: nid,
      inPt,
      outPt,
      health,
      act,
      selected: btn.classList.contains("is-selected"),
    });
  });
  return { client, core, egress, nodes, W: tr.width * dpr, H: tr.height * dpr };
}

/* ---------------- 贝塞尔数学与断裂突触绘制 ---------------- */
function cubicPt(p0, c1, c2, p3, t) {
  const u = 1 - t;
  const uu = u * u;
  const tt = t * t;
  return {
    x: uu * u * p0.x + 3 * uu * t * c1.x + 3 * u * tt * c2.x + tt * t * p3.x,
    y: uu * u * p0.y + 3 * uu * t * c1.y + 3 * u * tt * c2.y + tt * t * p3.y,
  };
}

function makeSCurve(a, b, bend = 0) {
  const dx = (b.x - a.x) * 0.48;
  return [
    a,
    { x: a.x + dx, y: a.y + bend },
    { x: b.x - dx, y: b.y - bend },
    b,
  ];
}

function strokeCurveSegment(curve, tStart, tEnd, steps = 18) {
  const [p0, c1, c2, p3] = curve;
  ctx.beginPath();
  for (let i = 0; i <= steps; i += 1) {
    const t = tStart + (tEnd - tStart) * (i / steps);
    const pt = cubicPt(p0, c1, c2, p3, t);
    if (i === 0) ctx.moveTo(pt.x, pt.y);
    else ctx.lineTo(pt.x, pt.y);
  }
  ctx.stroke();
}

function drawBrokenSynapse(curve, dpr, selected) {
  const [p0, c1, c2, p3] = curve;
  // 前半段: 红色实线到断口 (0 -> 0.43)
  ctx.save();
  ctx.strokeStyle = rgba(COL.failed, selected ? 0.82 : 0.52);
  ctx.lineWidth = (selected ? 1.8 : 1.25) * dpr;
  strokeCurveSegment(curve, 0, 0.43, 14);

  // 断口两道斜向断裂刻痕 (//)
  const b1 = cubicPt(p0, c1, c2, p3, 0.44);
  const b2 = cubicPt(p0, c1, c2, p3, 0.56);
  const tick = 4.2 * dpr;
  ctx.strokeStyle = rgba(COL.failed, selected ? 0.95 : 0.72);
  ctx.lineWidth = 1.4 * dpr;
  for (const pt of [b1, b2]) {
    ctx.beginPath();
    ctx.moveTo(pt.x - tick * 0.55, pt.y - tick);
    ctx.lineTo(pt.x + tick * 0.55, pt.y + tick);
    ctx.stroke();
  }

  // 后半段: 暗红虚线残段 (0.58 -> 1.0)
  ctx.setLineDash([3 * dpr, 4 * dpr]);
  ctx.strokeStyle = rgba(COL.failed, selected ? 0.44 : 0.28);
  ctx.lineWidth = 1.15 * dpr;
  strokeCurveSegment(curve, 0.58, 1.0, 12);
  ctx.restore();
}

function drawSynapse(curve, col, dpr, selected, widthScale = 1) {
  const [p0, c1, c2, p3] = curve;
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(p0.x, p0.y);
  ctx.bezierCurveTo(c1.x, c1.y, c2.x, c2.y, p3.x, p3.y);
  ctx.strokeStyle = rgba(col, selected ? 0.92 : 0.44);
  ctx.lineWidth = (selected ? 2.2 : 1.25) * widthScale * dpr;
  if (selected && aiEnabled) {
    ctx.shadowColor = rgba(col, 0.62);
    ctx.shadowBlur = 9 * dpr;
  }
  ctx.stroke();
  ctx.restore();
}

/* ---------------- 数据接线 ---------------- */
function applyShadow(body, node) {
  shadow = body;
  shadowNode = node;
  aiEnabled = body && body.enabled !== false;
  prob = body && typeof body.prob === "number" ? body.prob : null;
  qualified = !!(body && body.qualified === true);

  const conns = body && body.connections ? body.connections : {};
  const byNode = conns.by_node || {};
  connCount = node && typeof byNode[node] === "number" ? byNode[node] : (conns.total || 0);

  shadowRateBps = typeof body?.traffic_rate_bps === "number" && body.traffic_rate_bps > 0
    ? body.traffic_rate_bps
    : 0;

  // 真实推理事件脉冲: 仅 latest_infer_ts 前进时触发沿突触传播波
  const series = (body && body.prob_series_60m) || [];
  const latestTs = body?.latest_infer_ts || (series.length ? series[series.length - 1].ts : 0);
  const key = node + ":" + latestTs;
  if (latestTs && key !== lastInferKey) {
    lastInferKey = key;
    if (!reduced) {
      pulseActive = true;
      pulseT = 0;
    }
    triggerPulseBadge();
  }
  syncStreams();
  syncNeuronDomHealth();
  renderEntryHealthRing();
  renderAiPanel();
}

function triggerPulseBadge() {
  const badge = $("#field-ai-pulse");
  if (!badge || reduced) return;
  badge.classList.remove("pulsing");
  void badge.offsetWidth;
  badge.classList.add("pulsing");
}

function degrade() {
  aiEnabled = false;
  prob = null;
  qualified = false;
  connCount = 0;
  shadowRateBps = 0;
  shadow = null;
  pulseActive = false;
  syncNeuronDomHealth();
  renderEntryHealthRing();
  renderAiPanel();
  setLayerVisible(false);
}

async function fetchShadow(node) {
  const seq = ++fetchSeq;
  try {
    const q = node ? `?node=${encodeURIComponent(node)}` : "";
    const body = await api(`/api/ai/shadow${q}`);
    if (seq !== fetchSeq) return;
    if (body && body.ok) applyShadow(body, node || body.prob_node || "");
    else degrade();
  } catch {
    if (seq !== fetchSeq) return;
    degrade();
  }
}

export function syncFieldAI(nodeId) {
  if (!started) startFieldAI();
  if (!canvas) return;
  const enabled = !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  if (!enabled) { degrade(); return; }
  aiEnabled = true;

  const tr = S.dash && S.dash.traffic;
  if (tr && tr.available !== false) {
    const total = Number(tr.total) || 0;
    const now = Date.now();
    if (prevTraffic) {
      const dt = (now - prevTraffic.t) / 1000;
      const delta = total - prevTraffic.total;
      liveRateBps = delta > 0 && dt > 0 ? delta / dt : 0;
    }
    prevTraffic = { t: now, total };
  } else {
    liveRateBps = 0;
    prevTraffic = null;
  }

  const node = nodeId || "";
  if (node !== requestedNode || !shadow) {
    requestedNode = node;
    lastInferKey = "";
    fetchShadow(node);
  } else {
    syncNeuronDomHealth();
    renderEntryHealthRing();
    renderRateLabel();
  }
  setLayerVisible(true);
}

let layerOn = false;
function setLayerVisible(on) {
  layerOn = !!on;
  const root = $("#connection-field");
  if (root) root.classList.toggle("ai-layer-on", layerOn);
}

/* ---------------- ENTRY 聚焦头健康环 ---------------- */
function renderEntryHealthRing() {
  const ring = $("#field-entry-ring");
  if (!ring) return;
  const on = aiEnabled && !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  ring.classList.remove("ring-ok", "ring-warn", "ring-bad", "ring-shadow", "ring-live");
  if (!on || !shadow) return;

  const { health } = shadowNode ? resolveNodeHealth(shadowNode) : { health: "shadow" };
  const map = { healthy: "ring-ok", warn: "ring-warn", alert: "ring-bad", failed: "ring-bad", shadow: "ring-shadow", off: "ring-shadow" };
  const cls = map[health] || "ring-shadow";
  const dur = health === "alert" || health === "failed" ? "2.1s" : health === "warn" ? "2.9s" : "4.2s";
  ring.classList.add(cls, "ring-live");
  ring.style.setProperty("--ring-dur", dur);
}

/* ---------------- 影子趋势迷你折线 (SVG) ---------------- */
function renderTrendSparkline() {
  const svg = $("#field-ai-trend");
  const note = $("#field-ai-trend-note");
  if (!svg) return;
  const series = (shadow && shadow.prob_series_60m) || [];
  if (series.length < 2) {
    svg.innerHTML = "";
    if (note) {
      note.textContent = series.length === 1
        ? "已采集 1 个分钟点 · 等待更多采样绘制趋势"
        : "等待更多分钟采样";
      note.classList.remove("hidden");
    }
    return;
  }
  const W = 200;
  const H = 36;
  const pad = 4;
  const pts = series.map((pt, i) => {
    const x = pad + (i / (series.length - 1)) * (W - pad * 2);
    const v = clamp(typeof pt.prob === "number" ? pt.prob : 0, 0, 1);
    const y = H - pad - v * (H - pad * 2);
    return [x, y];
  });
  const line = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${pts[0][0].toFixed(1)},${H} ${line} ${pts[pts.length - 1][0].toFixed(1)},${H}`;
  const c = colorFor(prob, qualified);
  const stroke = rgba(c, 0.9);
  const fill = rgba(c, 0.14);
  const threshY = (H - pad - 0.85 * (H - pad * 2)).toFixed(1);
  const threshLine = qualified
    ? `<line x1="0" y1="${threshY}" x2="${W}" y2="${threshY}" stroke="rgba(255,77,94,0.45)" stroke-dasharray="3 3" stroke-width="1"></line>`
    : "";
  const last = pts[pts.length - 1];
  svg.innerHTML =
    threshLine +
    `<polygon points="${area}" fill="${fill}"></polygon>` +
    `<polyline points="${line}" fill="none" stroke="${stroke}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"></polyline>` +
    `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.4" fill="${stroke}"></circle>`;
  if (note) {
    note.textContent = qualified
      ? `近 ${series.length} 分钟真实推理序列 · 虚线为 85% 预警线`
      : `已记录 ${series.length} 分钟影子序列（仅校准，不作决策）`;
    note.classList.remove("hidden");
  }
}

/* ---------------- 特征贡献条 ---------------- */
function renderContributions() {
  const box = $("#field-ai-contrib");
  const note = $("#field-ai-contrib-note");
  if (!box) return;
  const list = (shadow && shadow.contributions) || [];
  if (!list.length) {
    box.innerHTML = '<div class="field-ai-empty">等待遥测采样后展示特征贡献</div>';
    if (note) note.textContent = "暂无遥测";
    return;
  }
  if (note) note.textContent = qualified ? "权重消融归因" : "影子特征观察";
  box.innerHTML = list.slice(0, 4).map((item) => {
    const pct = Math.max(4, Math.min(100, Math.round((item.impact || 0) * 100)));
    const cls = qualified ? (item.direction || "neutral") : "neutral";
    return `<div class="ai-contrib-row">` +
      `<span class="ai-contrib-name">${esc(item.label || item.key)}</span>` +
      `<span class="ai-contrib-bar"><i class="${esc(cls)}" data-w="${pct}"></i></span>` +
      `<span class="ai-contrib-pct">${pct}%</span>` +
      `</div>`;
  }).join("");
  applyWidths(box);
}

function renderRateLabel() {
  const rateEl = $("#field-ai-rate");
  if (!rateEl) return;
  const rate = effectiveRateBps();
  rateEl.textContent = rate > 0
    ? `速率 ${fmtRate(rate)}`
    : "速率 0 B/s · 粒子静止";
}

function fmtRetrans(rate) {
  if (typeof rate !== "number") return "—";
  return `${(rate * 100).toFixed(1)}%`;
}

function wanSourceLabel(src, ssCovered) {
  if (src === "client+server") return "内核+端侧";
  if (src === "client_e2e") return ssCovered === false ? "端侧补齐" : "端侧实测";
  if (src === "server_tcp_ss") return "TCP 内核";
  return ssCovered === false ? "待端侧上报" : "待公网流量";
}

/* ---------------- AI 面板 (Phase A: 真实公网感知 + 人话战报; AUC 下沉诊断展开层) ---------------- */
function renderAiPanel() {
  const panel = $("#field-ai-panel");
  if (!panel) return;
  const on = aiEnabled && !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  panel.classList.toggle("hidden", !on);
  if (!on) return;

  const s = shadow || {};
  const nh = (shadowNode && s.node_health && s.node_health[shadowNode])
    || (s.wan_telemetry && s.wan_telemetry.selected_node)
    || null;
  const realRtt = typeof nh?.real_rtt_ms === "number" ? nh.real_rtt_ms : null;
  const retrans = typeof nh?.tcp_retrans_rate === "number" ? nh.tcp_retrans_rate : null;
  const cFail = typeof nh?.client_fail_rate === "number" ? nh.client_fail_rate : null;
  const ssCovered = nh ? nh.ss_covered !== false : shadowNode !== "hysteria2";
  const wanWarn = (retrans != null && retrans >= 0.035) || (cFail != null && cFail >= 0.30) || (realRtt != null && realRtt >= 350);
  const wanBad = (cFail != null && cFail >= 0.60) || (retrans != null && retrans >= 0.10);
  const c = wanBad ? COL.alert : wanWarn ? COL.warn : (realRtt != null ? COL.healthy : colorFor(prob, qualified));
  const css = rgba(c, 1);

  const labelEl = $("#field-ai-label");
  const pulseTextEl = $("#field-ai-pulse-text");
  const probEl = $("#field-ai-prob");
  const wanGridEl = $("#field-ai-wan-metrics");
  const barWrap = $("#field-ai-bar");
  const barEl = $("#field-ai-bar-fill");
  const adviceEl = $("#field-ai-advice");
  const execBtn = $("#field-ai-exec-btn");
  const shadowEl = $("#field-ai-shadow");

  if (labelEl) {
    labelEl.textContent = realRtt != null || retrans != null ? "AI 真实公网感知" : "AI 公网观测 · 待采样";
  }
  if (pulseTextEl) {
    pulseTextEl.textContent = fmtInferAge(s.latest_infer_ts);
  }
  if (probEl) {
    if (realRtt != null) {
      probEl.classList.remove("is-shadow");
      probEl.textContent = `${Math.round(realRtt)} ms`;
      probEl.style.color = css;
    } else if (retrans != null) {
      probEl.classList.remove("is-shadow");
      probEl.textContent = `重传 ${fmtRetrans(retrans)}`;
      probEl.style.color = css;
    } else {
      probEl.classList.add("is-shadow");
      probEl.textContent = ssCovered ? "等待公网采样" : "QUIC · 待端侧上报";
      probEl.style.color = "";
    }
  }
  if (wanGridEl) {
    const secondLabel = ssCovered ? "TCP 重传" : "端侧失败率";
    const secondVal = ssCovered ? fmtRetrans(retrans) : (cFail != null ? `${Math.round(cFail * 100)}%` : "—");
    const secondCls = wanBad ? "bad" : wanWarn ? "warn" : (ssCovered ? (retrans != null ? "ok" : "") : (cFail != null ? "ok" : ""));
    const jitterVal = typeof nh?.wan_jitter_ms === "number"
      ? `${Math.round(nh.wan_jitter_ms)} ms`
      : (typeof nh?.client_samples === "number" && nh.client_samples > 0 ? `${nh.client_samples} 次` : "—");
    const jitterLabel = typeof nh?.wan_jitter_ms === "number" ? "TCP 抖动" : "端侧样本";
    const srcText = wanSourceLabel(nh?.telemetry_source, ssCovered);
    wanGridEl.innerHTML =
      `<div class="field-ai-wan-cell"><span class="field-ai-wan-k">${esc(secondLabel)}</span><span class="field-ai-wan-v ${esc(secondCls)}">${esc(secondVal)}</span></div>` +
      `<div class="field-ai-wan-cell"><span class="field-ai-wan-k">${esc(jitterLabel)}</span><span class="field-ai-wan-v">${esc(jitterVal)}</span></div>` +
      `<div class="field-ai-wan-cell"><span class="field-ai-wan-k">观测来源</span><span class="field-ai-wan-v">${esc(srcText)}</span></div>`;
  }
  if (barWrap) barWrap.classList.toggle("hidden", !qualified || prob == null);
  if (barEl && qualified && prob != null) {
    barEl.style.width = `${Math.round(prob * 100)}%`;
    barEl.style.background = css;
    barEl.style.color = css;
  }

  const wanSug = s.wan_suggestion || null;
  const modelSug = qualified && prob != null && prob > 0.85 && s.suggestion ? s.suggestion : null;
  const activeSug = wanSug || modelSug;
  const br = s.battle_report || {};
  const lastEv = br.last_event || null;

  if (adviceEl) {
    if (wanSug) {
      adviceEl.className = "field-ai-advice warn";
      const tgtRtt = typeof wanSug.target_rtt_ms === "number" ? `（备选 ${Math.round(wanSug.target_rtt_ms)}ms）` : "";
      adviceEl.textContent = `${wanSug.reason} → 建议零断流切至「${wanSug.name}」${tgtRtt}`;
    } else if (modelSug) {
      adviceEl.className = "field-ai-advice warn";
      adviceEl.textContent = `AI 建议零断流切至「${modelSug.name}」· 备用节点风险更低`;
    } else if (lastEv) {
      adviceEl.className = "field-ai-advice";
      let deltaTxt = "";
      if (typeof lastEv.before_rtt_ms === "number" && typeof lastEv.after_rtt_ms === "number") {
        const sign = lastEv.delta_rtt_ms > 0 ? "+" : "";
        deltaTxt = ` · 延迟 ${Math.round(lastEv.before_rtt_ms)}ms → ${Math.round(lastEv.after_rtt_ms)}ms (${sign}${Math.round(lastEv.delta_rtt_ms)}ms)`;
      } else if (typeof lastEv.after_rtt_ms === "number") {
        deltaTxt = ` · 当前实测 ${Math.round(lastEv.after_rtt_ms)}ms`;
      }
      const fromTxt = lastEv.source_node_name ? `${lastEv.source_node_name} → ` : "";
      adviceEl.textContent = `最近热切：${fromTxt}${lastEv.target_node_name || lastEv.target_node_id}${deltaTxt}`;
    } else if (realRtt != null || retrans != null) {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = "真实公网监测中 · 当前链路平稳，本周期尚无切换事件";
    } else {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = ssCovered
        ? "等待真实流量或端侧心跳上报以建立公网观测"
        : "Hysteria 2 为 QUIC/UDP 协议，由端侧心跳上报补齐实测延迟";
    }
  }
  if (execBtn) {
    execBtn.classList.toggle("hidden", !activeSug);
    if (activeSug) {
      execBtn.textContent = `零断流切至「${activeSug.name}」`;
      execBtn.onclick = () => {
        openConfirm({
          title: "确认执行 AI 零断流热切",
          okLabel: "确认并热切",
          html: `通过端侧 Clash API 将新连接热切至「${esc(activeSug.name)}」（不拉配置、不重启内核，存量长连接默认不中断；不动防火墙、端口、凭据与设备；支持在诊断页一键回滚）。`,
          onOk: async () => {
            execBtn.disabled = true;
            try {
              const res = await api("/api/ai/actions/execute", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  action: "switch_node",
                  target_node_id: activeSug.node_id,
                  source_node_id: activeSug.source_node_id || shadowNode || "",
                  prob,
                  confidence: prob,
                  reason: activeSug.reason || "",
                  confirm: true,
                }),
              });
              toast(res.outcome_detail ? `${res.detail} · ${res.outcome_detail}` : res.detail);
              document.dispatchEvent(new CustomEvent("zp:ai-decision-updated"));
              await reloadDash(true);
              fetchShadow(shadowNode);
            } catch (e) {
              toast("执行失败: " + e.message, { kind: "error" });
            } finally {
              execBtn.disabled = false;
            }
          },
        });
      };
    }
  }
  if (shadowEl) {
    const swCnt = Number(br.hot_switches || br.total_switches || 0);
    const rbCnt = Number(br.rollbacks || 0);
    shadowEl.textContent = swCnt > 0 || rbCnt > 0
      ? `零断流热切仅切新连接，存量长连接不中断 · 近 7 天热切 ${swCnt} 次 / 回滚 ${rbCnt} 次`
      : "零断流热切仅切新连接，存量长连接不中断 · 算法指标见诊断页展开层";
  }
  renderRateLabel();
  renderTrendSparkline();
  renderContributions();
}

/* ---------------- 融合神经路径主渲染循环 ---------------- */
function hubColor(nodes) {
  if (!aiEnabled) return COL.shadow;
  const enabled = nodes.filter((n) => n.health !== "off");
  if (enabled.length && enabled.every((n) => n.health === "failed")) return COL.failed;
  if (qualified && prob != null) return colorFor(prob, true);
  if (enabled.some((n) => n.health === "healthy") && !enabled.some((n) => n.health === "failed")) {
    return COL.shadow; // 影子态克制中性蓝
  }
  return COL.shadow;
}

function drawCoreHub(core, dpr, col) {
  const R = 31 * dpr;
  ctx.save();

  // 克制精密外环刻度
  ctx.beginPath();
  ctx.setLineDash([2 * dpr, 5 * dpr]);
  ctx.arc(core.x, core.y, R + 8 * dpr, 0, Math.PI * 2);
  ctx.strokeStyle = rgba(col, aiEnabled ? 0.26 : 0.14);
  ctx.lineWidth = 1.1 * dpr;
  ctx.stroke();
  ctx.setLineDash([]);

  // 推理脉冲中心波环 (仅真实脉冲活跃时扩散)
  if (aiEnabled && pulseActive && pulseT < 0.65) {
    const w = pulseT / 0.65;
    ctx.beginPath();
    ctx.arc(core.x, core.y, R + w * 42 * dpr, 0, Math.PI * 2);
    ctx.strokeStyle = rgba(col, (1 - w) * 0.45);
    ctx.lineWidth = 1.6 * dpr;
    ctx.stroke();
  }

  // 深曜石玻璃核 (暗色高级感, 克制发光)
  const g = ctx.createRadialGradient(core.x - R * 0.28, core.y - R * 0.32, R * 0.1, core.x, core.y, R);
  g.addColorStop(0, rgba(col, aiEnabled ? 0.32 : 0.14));
  g.addColorStop(0.55, "rgba(11, 18, 34, 0.94)");
  g.addColorStop(1, "rgba(7, 11, 20, 0.98)");
  ctx.beginPath();
  ctx.arc(core.x, core.y, R, 0, Math.PI * 2);
  ctx.fillStyle = g;
  if (aiEnabled) {
    ctx.shadowColor = rgba(col, 0.38);
    ctx.shadowBlur = 16 * dpr;
  }
  ctx.fill();
  ctx.shadowBlur = 0;

  ctx.strokeStyle = rgba(col, aiEnabled ? 0.78 : 0.32);
  ctx.lineWidth = 1.6 * dpr;
  ctx.stroke();

  // 内圈高光细边
  ctx.beginPath();
  ctx.arc(core.x, core.y, R - 4 * dpr, 0, Math.PI * 2);
  ctx.strokeStyle = rgba(col, aiEnabled ? 0.22 : 0.08);
  ctx.lineWidth = 0.8 * dpr;
  ctx.stroke();

  // 核心字标
  ctx.fillStyle = "rgba(241, 245, 249, 0.94)";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `700 ${Math.round(13.5 * dpr)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
  ctx.fillText(aiEnabled ? "AI" : "HUB", core.x, core.y - 4.5 * dpr);
  ctx.fillStyle = rgba(col, aiEnabled ? 0.9 : 0.65);
  ctx.font = `600 ${Math.round(7.8 * dpr)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
  const sub = !aiEnabled ? "DIRECT" : (qualified ? (prob != null && prob >= 0.85 ? "ALERT" : "CORE") : "SHADOW");
  ctx.fillText(sub, core.x, core.y + 8.5 * dpr);
  ctx.restore();
}

function draw(now) {
  rafId = requestAnimationFrame(draw);
  if (!pageVisible || !ctx || !canvas) return;
  if (reduced && lastFrame && now - lastFrame < 1000) return;
  const dtMs = lastFrame ? Math.min(64, now - lastFrame) : 16;
  lastFrame = now;

  resizeCanvas();
  const W = canvas.width;
  const H = canvas.height;
  if (!W || !H) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const g = measureGraph(dpr);
  ctx.clearRect(0, 0, W, H);
  if (!g) return;

  const { client, core, egress, nodes } = g;
  const sf = aiEnabled ? speedFactor() : 0;
  const coreCol = hubColor(nodes);

  // 推进真实推理脉冲 (0 -> 1, 约 1.35s 走完全路径)
  if (pulseActive && !reduced) {
    pulseT += dtMs / 1350;
    if (pulseT >= 1) {
      pulseActive = false;
      pulseT = 0;
    }
  }

  // 0. 极克制的背景神经上下文晶格 (仅 AI 开启时在枢纽周遭低存在感呈现)
  if (aiEnabled) {
    const ambPts = ambient.map((a) => {
      if (!reduced && (sf > 0 || pulseActive)) a.a += a.sp * (1 + sf * 1.6);
      return {
        x: core.x + Math.cos(a.a) * W * a.r * 0.62,
        y: core.y + Math.sin(a.a) * H * a.r * 0.88,
      };
    });
    ctx.save();
    ctx.lineWidth = 0.75 * dpr;
    const maxD2 = Math.pow(110 * dpr, 2);
    for (let i = 0; i < ambPts.length; i += 1) {
      for (let j = i + 1; j < ambPts.length; j += 1) {
        const dx = ambPts[i].x - ambPts[j].x;
        const dy = ambPts[i].y - ambPts[j].y;
        const d2 = dx * dx + dy * dy;
        if (d2 < maxD2) {
          ctx.beginPath();
          ctx.moveTo(ambPts[i].x, ambPts[i].y);
          ctx.lineTo(ambPts[j].x, ambPts[j].y);
          ctx.strokeStyle = rgba(coreCol, (1 - d2 / maxD2) * 0.08);
          ctx.stroke();
        }
      }
      ctx.beginPath();
      ctx.arc(ambPts[i].x, ambPts[i].y, 1.2 * dpr, 0, Math.PI * 2);
      ctx.fillStyle = rgba(coreCol, 0.16);
      ctx.fill();
    }
    ctx.restore();
  }

  // 1. 段 A: 设备 (01) → AI 核心 (主干突触束: 1 主轴 + 2 细谐波突触)
  const trunkMain = makeSCurve(client, core, 0);
  const trunkTop = makeSCurve(client, core, -12 * dpr);
  const trunkBot = makeSCurve(client, core, 12 * dpr);
  drawSynapse(trunkTop, coreCol, dpr, false, 0.65);
  drawSynapse(trunkBot, coreCol, dpr, false, 0.65);
  drawSynapse(trunkMain, coreCol, dpr, true, 1.05);

  // 2. 段 B & C: AI 核心 → 5 节点神经元 → 出网 (03)
  const activeRoutes = [];
  const allRoutes = [];
  for (let i = 0; i < nodes.length; i += 1) {
    const nd = nodes[i];
    const col = COL[nd.health] || COL.shadow;
    const inCurve = makeSCurve(core, nd.inPt, 0);
    const outCurve = makeSCurve(nd.outPt, egress, 0);
    const route = { nd, col, inCurve, outCurve };
    allRoutes.push(route);

    if (nd.health === "failed") {
      drawBrokenSynapse(inCurve, dpr, nd.selected);
      drawBrokenSynapse(outCurve, dpr, nd.selected);
    } else if (nd.health === "off") {
      ctx.save();
      ctx.setLineDash([2.5 * dpr, 4.5 * dpr]);
      drawSynapse(inCurve, COL.off, dpr, false, 0.75);
      drawSynapse(outCurve, COL.off, dpr, false, 0.75);
      ctx.restore();
    } else {
      drawSynapse(inCurve, col, dpr, nd.selected, 1.0);
      drawSynapse(outCurve, col, dpr, nd.selected, 0.95);
      activeRoutes.push(route);
    }
  }

  // 相邻有效神经元间超细树突连接 (强化「节点即神经元」一体感)
  if (aiEnabled && activeRoutes.length >= 2) {
    ctx.save();
    ctx.lineWidth = 0.75 * dpr;
    for (let i = 0; i < activeRoutes.length - 1; i += 1) {
      const a = activeRoutes[i].nd.inPt;
      const b = activeRoutes[i + 1].nd.inPt;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.quadraticCurveTo(a.x - 12 * dpr, (a.y + b.y) / 2, b.x, b.y);
      ctx.strokeStyle = rgba(coreCol, 0.14);
      ctx.stroke();
    }
    ctx.restore();
  }

  // 3. 流量粒子: 沿真实突触流向核心再分发到有效节点与出网 (0 B/s 严格静止!)
  if (aiEnabled && activeRoutes.length) {
    const pAlpha = sf > 0 ? 0.92 : 0.26;
    const pRad = (sf > 0 ? 2.15 : 1.55) * dpr;
    ctx.save();
    for (const s of streams) {
      if (!reduced && sf > 0) {
        s.t = (s.t + s.s * sf * 2.4) % 1;
      }
      const route = activeRoutes[s.lane % activeRoutes.length];
      let pt;
      let pCol;
      if (s.t < 0.36) {
        const u = s.t / 0.36;
        const c = s.lane % 3 === 0 ? trunkTop : s.lane % 3 === 1 ? trunkBot : trunkMain;
        pt = cubicPt(c[0], c[1], c[2], c[3], u);
        pCol = coreCol;
      } else if (s.t < 0.72) {
        const u = (s.t - 0.36) / 0.36;
        pt = cubicPt(route.inCurve[0], route.inCurve[1], route.inCurve[2], route.inCurve[3], u);
        pCol = route.col;
      } else {
        const u = (s.t - 0.72) / 0.28;
        pt = cubicPt(route.outCurve[0], route.outCurve[1], route.outCurve[2], route.outCurve[3], u);
        pCol = route.col;
      }
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, pRad, 0, Math.PI * 2);
      ctx.fillStyle = rgba(pCol, pAlpha);
      if (sf > 0) {
        ctx.shadowColor = rgba(pCol, 0.65);
        ctx.shadowBlur = 7 * dpr;
      }
      ctx.fill();
      ctx.shadowBlur = 0;
    }
    ctx.restore();
  }

  // 4. 推理脉冲沿突触扩散到 5 个节点 (故障节点在断口 0.44 处火花阻断)
  if (aiEnabled && pulseActive) {
    ctx.save();
    for (const r of allRoutes) {
      if (r.nd.health === "off") continue;
      if (pulseT <= 0.62) {
        const u = pulseT / 0.62;
        if (r.nd.health === "failed") {
          const clampedU = Math.min(u, 0.44);
          const pt = cubicPt(r.inCurve[0], r.inCurve[1], r.inCurve[2], r.inCurve[3], clampedU);
          const fade = u > 0.44 ? Math.max(0, 1 - (u - 0.44) / 0.28) : 1;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, (u > 0.44 ? 4.2 : 2.8) * dpr, 0, Math.PI * 2);
          ctx.fillStyle = rgba(COL.failed, 0.85 * fade);
          ctx.fill();
        } else {
          const pt = cubicPt(r.inCurve[0], r.inCurve[1], r.inCurve[2], r.inCurve[3], u);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 3.0 * dpr, 0, Math.PI * 2);
          ctx.fillStyle = rgba(r.col, 0.92);
          ctx.shadowColor = rgba(r.col, 0.7);
          ctx.shadowBlur = 9 * dpr;
          ctx.fill();
          ctx.shadowBlur = 0;
        }
      }
      // 抵达有效神经元瞬间点亮激活光环
      if (r.nd.health !== "failed" && pulseT >= 0.52 && pulseT <= 0.82) {
        const k = 1 - Math.abs(pulseT - 0.64) / 0.18;
        if (k > 0) {
          ctx.beginPath();
          ctx.arc(r.nd.inPt.x, r.nd.inPt.y, (10 + (1 - k) * 9) * dpr, 0, Math.PI * 2);
          ctx.strokeStyle = rgba(r.col, k * 0.75);
          ctx.lineWidth = 1.6 * dpr;
          ctx.stroke();
        }
      }
      // 有效节点继续沿出网突触扩散到 03 / EGRESS
      if (r.nd.health !== "failed" && pulseT >= 0.58) {
        const u = clamp((pulseT - 0.58) / 0.42, 0, 1);
        const pt = cubicPt(r.outCurve[0], r.outCurve[1], r.outCurve[2], r.outCurve[3], u);
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 2.5 * dpr, 0, Math.PI * 2);
        ctx.fillStyle = rgba(r.col, (1 - u * 0.45) * 0.85);
        ctx.fill();
      }
    }
    ctx.restore();
  }

  // 5. AI 核心枢纽本体 (压在主轴交汇点上)
  drawCoreHub(core, dpr, coreCol);
}

/* ---------------- 启动 ---------------- */
export function startFieldAI() {
  if (started) return;
  canvas = $("#field-ai-canvas");
  if (!canvas) return;
  ctx = canvas.getContext("2d");
  started = true;
  tier = detectTier();
  reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  pageVisible = !document.hidden;
  buildField();
  resizeCanvas();

  window.addEventListener("resize", resizeCanvas, { passive: true });
  document.addEventListener("visibilitychange", () => {
    pageVisible = !document.hidden;
    if (pageVisible && !rafId) { lastFrame = 0; rafId = requestAnimationFrame(draw); }
  });
  const motionQuery = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");
  if (motionQuery && motionQuery.addEventListener) {
    motionQuery.addEventListener("change", (e) => { reduced = e.matches; });
  }

  fetchTimer = setInterval(() => { if (aiEnabled) fetchShadow(shadowNode); }, REFRESH_MS);
  rafId = requestAnimationFrame(draw);
}

/* 回归脚本/调试入口: 设定 mock 影子态或达标态 */
export function mockProb(p, isQualified = false) {
  if (!started) startFieldAI();
  const node = shadowNode || "vless-reality";
  const series = [];
  const now = Math.round(Date.now() / 1000);
  for (let i = 12; i >= 0; i -= 1) {
    series.push({ ts: now - i * 60, prob: clamp(p * (0.7 + 0.3 * (12 - i) / 12), 0, 1) });
  }
  aiEnabled = true;
  setLayerVisible(true);
  applyShadow({
    ok: true,
    enabled: true,
    prob: p,
    prob_node: node,
    prob_series_60m: series,
    latest_infer_ts: now,
    samples: isQualified ? 120 : 25,
    auc: isQualified ? 0.91 : 0.42,
    baseline_auc: 0.72,
    qualified: isQualified,
    model_version: "mock",
    contributions: [
      { key: "latency", label: "延迟水平", impact: 0.42, direction: p > 0.5 ? "risk" : "safe" },
      { key: "handshake", label: "握手率", impact: 0.31, direction: p > 0.5 ? "risk" : "safe" },
      { key: "jitter", label: "延迟抖动", impact: 0.16, direction: "neutral" },
      { key: "baseline", label: "基线偏离", impact: 0.11, direction: "neutral" },
    ],
    node_health: { [node]: { prob: p, probe_ok: p < 0.5, lat_ms: 82 } },
  }, node);
}
