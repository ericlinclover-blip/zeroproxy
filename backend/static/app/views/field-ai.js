/** AI 神经核心层 (连接场 Phase 0 影子模式 + Wave 1 降噪与可视化升级)。
 *
 *  严格纪律 (F7 + Eric 2026-12-26 可视化升级要求):
 *    - 零假动画: 流量粒子速度严格绑定真实实时速率 (0 B/s → 粒子完全静止);
 *      推理脉冲仅由真实 latest_infer_ts 前进触发, 禁止随机放电或无数据脉动。
 *    - F7 降噪硬门禁: 仅当后端 shadow.qualified === true (样本达标且 AUC 严
 *      格赢过规则基线) 时展示故障概率大数字、风险变色与切换建议; 未达标前
 *      中性展示「影子评估中」与 AUC vs 规则基线, 不误导用户。
 *    - 五大真实数据可视化层:
 *      1. 推理脉冲: latest_infer_ts 前进 → 全场扩散脉冲波 + 脉冲徽章时效
 *      2. 节点健康环: ENTRY 外圈呼吸环 (达标绑 prob; 未达标绑真实探活状态)
 *      3. 特征贡献: HealthNet.explain() 真实权重消融归因条
 *      4. 影子趋势: prob_series_60m 近 60 分钟真实迷你折线
 *      5. 流量粒子: 速度绑真实速率 (0 B/s 静止), 密度绑真实活跃连接数
 *
 *  降级: ai_core_enabled 关 / 接口失败 / 无数据 → 隐藏 AI 层, 退化为现有连接场。
 */
import { $, esc, applyWidths } from "../lib/dom.js";
import { S } from "../lib/state.js";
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
let fetchInFlight = false;
let fetchTimer = 0;
let lastInferKey = "";        // "node:ts" — 真实推理事件检测 (脉冲触发)
let discharge = 0;            // 0..1 真实推理脉冲波强度 (仅新推理时置 1, 逐帧衰减)

/* 渲染输入 (全部来自真实数据) */
let prob = null;              // 当前节点最新预测 prob
let qualified = false;        // F7 展示资格 (AUC 赢过规则基线且样本达标)
let connCount = 0;            // 活跃连接数 → 粒子密度
let liveRateBps = 0;          // 仪表盘实时差分速率 (字节/秒)
let shadowRateBps = 0;        // 后端遥测分钟速率兜底 (字节/秒)
let prevTraffic = null;       // { t, total } 速率差分基线

const effectiveRateBps = () => (liveRateBps > 0 ? liveRateBps : (shadowRateBps > 0 ? shadowRateBps : 0));

const mouse = { x: -9999, y: -9999 };

let tier = 1;                 // 0 低配 / 1 中档 / 2 高配
let reduced = false;          // prefers-reduced-motion → 静止
let pageVisible = true;

const NEURONS_BY_TIER = [54, 96, 140];
const STREAMS_BY_TIER = [32, 56, 84];
const CAP_CONNS = 120;
const REFRESH_MS = 60000;

let neurons = [];
let streams = [];

/* ---------------- 颜色与格式化 ---------------- */
function colorFor(p, isQualified) {
  if (!isQualified || p == null) return [127, 178, 229]; // 中性蓝 = 影子评估 / 攒数据中
  return p < 0.3 ? [46, 230, 168]                        // 绿
    : p < 0.85 ? [255, 176, 32]                          // 琥珀
      : [255, 77, 94];                                   // 红
}
const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);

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

/* 速率 → 粒子速度对数映射; 零流量严格返回 0 (禁止假动画)。 */
function speedFactor() {
  const rate = effectiveRateBps();
  if (!(rate > 0)) return 0;
  return clamp(Math.log2(1 + rate / 256) / 6, 0.08, 1.5);
}

/* 连接数 → 粒子密度 (封顶 CAP_CONNS); 零连接保留少量静态基点。 */
function targetStreamCount() {
  const base = STREAMS_BY_TIER[tier];
  if (!(connCount > 0)) return Math.round(base * 0.35);
  return clamp(
    Math.round(base * 0.35 + (connCount / CAP_CONNS) * base * 0.65),
    Math.round(base * 0.35),
    base,
  );
}

/* ---------------- canvas 生命周期 ---------------- */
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
  const nCount = NEURONS_BY_TIER[tier];
  neurons = [];
  for (let i = 0; i < nCount; i += 1) {
    const a = (i / nCount) * Math.PI * 2 + (i % 5) * 0.17;
    const r = 95 + ((i * 73) % 100) / 100 * 410;
    neurons.push({ a, r, sp: ((i % 2 ? 1 : -1) * 0.00035), ph: (i % 13) * 0.5, fire: 0 });
  }
  syncStreams();
}

function syncStreams() {
  const target = targetStreamCount();
  while (streams.length < target) {
    const idx = streams.length;
    streams.push({
      t: (idx * 0.6180339887) % 1,
      s: 0.0012 + (idx % 7) * 0.00025,
    });
  }
  if (streams.length > target) streams.length = target;
}

function resizeCanvas() {
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round((canvas.offsetWidth || 800) * dpr);
  const h = Math.round((canvas.offsetHeight || 420) * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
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

  // 后端遥测真实分钟速率 (独立存储, 不被 syncFieldAI 覆盖)
  shadowRateBps = typeof body?.traffic_rate_bps === "number" && body.traffic_rate_bps > 0
    ? body.traffic_rate_bps
    : 0;

  // 真实推理事件脉冲: 仅当 latest_infer_ts 实际前进时触发全场放电波
  const series = (body && body.prob_series_60m) || [];
  const latestTs = body?.latest_infer_ts || (series.length ? series[series.length - 1].ts : 0);
  const key = node + ":" + latestTs;
  if (latestTs && key !== lastInferKey) {
    lastInferKey = key;
    discharge = 1;
    triggerPulseBadge();
  }
  syncStreams();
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
  renderEntryHealthRing();
  renderAiPanel();
  setLayerVisible(false);
}

async function fetchShadow(node) {
  if (fetchInFlight) return;
  fetchInFlight = true;
  try {
    const q = node ? `?node=${encodeURIComponent(node)}` : "";
    const body = await api(`/api/ai/shadow${q}`);
    if (body && body.ok) applyShadow(body, node || body.prob_node || "");
    else degrade();
  } catch {
    degrade();
  } finally {
    fetchInFlight = false;
  }
}

export function syncFieldAI(nodeId) {
  if (!started) startFieldAI();
  if (!canvas) return;
  const enabled = !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  if (!enabled) { degrade(); return; }
  aiEnabled = true;

  // 真实流量速率差分 (S.dash.traffic 为累计字节; 零变化 → liveRateBps=0, 保留后端遥测兜底)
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

/* ---------------- 节点健康环 (02 / ENTRY) ---------------- */
function renderEntryHealthRing() {
  const ring = $("#field-entry-ring");
  if (!ring) return;
  const on = aiEnabled && !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  ring.classList.remove("ring-ok", "ring-warn", "ring-bad", "ring-shadow", "ring-live");
  if (!on || !shadow) return;

  const healthMap = shadow.node_health || {};
  const nh = shadowNode ? healthMap[shadowNode] : null;
  let cls = "ring-shadow";
  let dur = "4.6s";

  if (qualified && prob != null) {
    cls = prob < 0.3 ? "ring-ok" : prob < 0.85 ? "ring-warn" : "ring-bad";
    dur = `${(3.6 - clamp(prob, 0, 1) * 2.4).toFixed(2)}s`;
  } else if (nh && nh.probe_ok === true) {
    cls = "ring-ok";
    dur = "4.0s";
  } else if (nh && nh.probe_ok === false) {
    cls = "ring-bad";
    dur = "2.2s";
  }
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
  const stroke = rgba(c, 0.92);
  const fill = rgba(c, 0.16);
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

/* ---------------- AI 面板 (F7 严格降噪 + 可视化卡片) ---------------- */
function renderAiPanel() {
  const panel = $("#field-ai-panel");
  if (!panel) return;
  const on = aiEnabled && !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  panel.classList.toggle("hidden", !on);
  if (!on) return;

  const s = shadow || {};
  const hasSamples = (s.samples || 0) > 0;
  const c = colorFor(prob, qualified);
  const css = rgba(c, 1);

  const labelEl = $("#field-ai-label");
  const pulseTextEl = $("#field-ai-pulse-text");
  const probEl = $("#field-ai-prob");
  const barWrap = $("#field-ai-bar");
  const barEl = $("#field-ai-bar-fill");
  const adviceEl = $("#field-ai-advice");
  const shadowEl = $("#field-ai-shadow");

  if (labelEl) {
    labelEl.textContent = qualified ? "AI 故障概率 · 未来 15 分钟" : "AI 影子评估 · 校准中";
  }
  if (pulseTextEl) {
    pulseTextEl.textContent = fmtInferAge(s.latest_infer_ts);
  }
  if (probEl) {
    probEl.classList.toggle("is-shadow", !qualified);
    if (qualified && prob != null) {
      probEl.textContent = `${Math.round(prob * 100)}%`;
      probEl.style.color = css;
    } else {
      // F7: 未赢过规则基线前严禁展示故障概率大数字
      probEl.textContent = hasSamples ? "影子评估中" : "攒数据中";
      probEl.style.color = "";
    }
  }
  if (barWrap) barWrap.classList.toggle("hidden", !qualified || prob == null);
  if (barEl && qualified && prob != null) {
    barEl.style.width = `${Math.round(prob * 100)}%`;
    barEl.style.background = css;
    barEl.style.color = css;
  }
  if (adviceEl) {
    const sug = qualified && s.suggestion ? s.suggestion : null;
    if (!qualified) {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = hasSamples
        ? "影子模式仅记录不介入 · 待 AUC 超越规则基线后启用预测展示"
        : "神经核心攒数据中 · 仅观察不介入";
    } else if (prob != null && prob > 0.85 && sug) {
      adviceEl.className = "field-ai-advice warn";
      adviceEl.textContent = `AI 建议切换到「${sug.name}」· 备用节点故障概率更低`;
    } else if (prob != null && prob > 0.3) {
      adviceEl.className = "field-ai-advice warn";
      adviceEl.textContent = "AI 预警：故障概率爬升，请留意备用路线";
    } else if (prob == null) {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = "神经核心攒数据中 · 暂无预测";
    } else {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = "神经核心巡检中 · 当前节点风险较低";
    }
  }
  if (shadowEl) {
    const ver = s.model_version ? `HealthNet ${s.model_version}` : "HealthNet";
    if (hasSamples && typeof s.baseline_auc === "number") {
      shadowEl.textContent = `影子评估 · AUC ${fmtNum(s.auc)} · 基线 ${fmtNum(s.baseline_auc)} · 样本 ${s.samples} · ${ver}`;
    } else if (hasSamples) {
      shadowEl.textContent = `影子评估 · AUC ${fmtNum(s.auc)} · 样本 ${s.samples} · ${ver}`;
    } else {
      shadowEl.textContent = `影子模式攒数据中 · ${ver}`;
    }
  }
  renderRateLabel();
  renderTrendSparkline();
  renderContributions();
}

/* ---------------- 渲染循环 (零假动画: 全部绑定真实数据) ---------------- */
function draw(now) {
  rafId = requestAnimationFrame(draw);
  if (!pageVisible || !ctx || !canvas) return;
  if (!layerOn) return;
  if (reduced && lastFrame && now - lastFrame < 1000) return;
  lastFrame = now;
  resizeCanvas();
  const W = canvas.width;
  const H = canvas.height;
  if (!W || !H) return;
  const cx = W / 2;
  const cy = H / 2;
  const c = colorFor(prob, qualified);
  const sf = speedFactor();
  const activeMotion = !reduced && (sf > 0 || discharge > 0.05 || (qualified && prob != null && prob > 0.3));
  ctx.clearRect(0, 0, W, H);

  // 背景星尘网格 (静态)
  ctx.fillStyle = "rgba(120,180,255,.09)";
  const step = tier === 0 ? 72 : 56;
  for (let x = 40; x < W; x += step) {
    for (let y = 30; y < H; y += step) {
      ctx.beginPath(); ctx.arc(x, y, 1.3, 0, 7); ctx.fill();
    }
  }

  // 神经元节点 (零流量/无脉冲时静默构图, 仅随真实速率或推理波缓动)
  const pos = neurons.map((n) => {
    if (activeMotion) n.a += n.sp * (0.4 + sf * 1.4 + discharge * 2.0);
    return {
      x: cx + Math.cos(n.a) * n.r * 1.55,
      y: cy + Math.sin(n.a) * n.r * 0.62 - Math.sin(n.a) * n.r * 0.12,
      n,
    };
  });

  // 突触连线
  const synapseDist = 24000;
  ctx.lineWidth = 1.0;
  for (let i = 0; i < pos.length; i += 1) {
    for (let j = i + 1; j < pos.length; j += 1) {
      const dx = pos[i].x - pos[j].x;
      const dy = pos[i].y - pos[j].y;
      const d = dx * dx + dy * dy;
      if (d < synapseDist) {
        ctx.beginPath();
        ctx.moveTo(pos[i].x, pos[i].y);
        ctx.lineTo(pos[j].x, pos[j].y);
        ctx.strokeStyle = rgba(c, (1 - d / synapseDist) * 0.22);
        ctx.stroke();
      }
    }
  }

  // 神经元放电: 仅真实推理脉冲波 + 鼠标近邻触发 (移除随机假放电)
  discharge *= 0.93;
  if (discharge < 0.01) discharge = 0;
  for (const q of pos) {
    const md = Math.hypot(q.x - mouse.x, q.y - mouse.y);
    if (md < 180) q.n.fire = Math.max(q.n.fire, 0.85);
    if (discharge > 0.18) {
      const dist = Math.hypot(q.x - cx, q.y - cy);
      const waveR = (1 - discharge) * 440;
      if (Math.abs(dist - waveR) < 42) q.n.fire = 1;
    }
    q.n.fire *= 0.92;
    const glow = q.n.fire * 8;
    if (glow > 1) {
      const g = ctx.createRadialGradient(q.x, q.y, 0, q.x, q.y, glow * 3);
      g.addColorStop(0, rgba(c, 0.72));
      g.addColorStop(1, rgba(c, 0));
      ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(q.x, q.y, glow * 3, 0, 7); ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(q.x, q.y, 2.2 + q.n.fire * 2.2, 0, 7);
    ctx.fillStyle = rgba(c, 0.42 + q.n.fire * 0.55);
    ctx.fill();
  }

  // 流量粒子流: 严格绑定真实速率 — 0 B/s 时粒子完全静止
  const A = { x: W * 0.07, y: cy + 150 };
  const B = { x: cx, y: cy };
  const C = { x: W * 0.93, y: cy + 120 };
  const bez = (p0, p1, p2, t) => {
    const u = 1 - t;
    return {
      x: u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
      y: u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y,
    };
  };
  const ctrl1 = { x: (A.x + B.x) / 2, y: Math.min(A.y, B.y) - 120 };
  const ctrl2 = { x: (B.x + C.x) / 2, y: Math.min(B.y, C.y) - 110 };
  ctx.setLineDash([4, 12]);
  ctx.strokeStyle = "rgba(110,190,255,.26)";
  ctx.lineWidth = 2.0;
  ctx.beginPath();
  ctx.moveTo(A.x, A.y);
  ctx.quadraticCurveTo(ctrl1.x, ctrl1.y, B.x, B.y);
  ctx.quadraticCurveTo(ctrl2.x, ctrl2.y, C.x, C.y);
  ctx.stroke();
  ctx.setLineDash([]);

  const particleAlpha = sf > 0 ? 0.9 : 0.28;
  for (const s of streams) {
    if (!reduced && sf > 0) {
      s.t = (s.t + s.s * sf * 2.8) % 1;
    }
    const pt = s.t < 0.5 ? bez(A, ctrl1, B, s.t * 2) : bez(B, ctrl2, C, (s.t - 0.5) * 2);
    ctx.beginPath();
    ctx.arc(pt.x, pt.y, sf > 0 ? 3.2 : 2.2, 0, 7);
    ctx.fillStyle = `rgba(110,210,255,${particleAlpha})`;
    if (sf > 0) {
      ctx.shadowColor = "#4db8ff";
      ctx.shadowBlur = 10;
    }
    ctx.fill();
    ctx.shadowBlur = 0;
  }

  // 核心球 + 真实推理脉冲环 (无假持续脉动)
  const riskPulse = !reduced && qualified && prob != null && prob > 0.3
    ? 1 + Math.sin(now / (760 - prob * 480)) * 0.08
    : 1;
  const R = 64 * riskPulse;
  if (discharge > 0.02) {
    for (let i = 0; i < 2; i += 1) {
      const wave = clamp(1 - discharge + i * 0.16, 0, 1);
      const rr = R + wave * 300;
      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, 7);
      ctx.strokeStyle = rgba(c, Math.max(0, discharge * (0.55 - i * 0.18)));
      ctx.lineWidth = 2.6 - i * 0.8;
      ctx.stroke();
    }
  }
  const g = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
  g.addColorStop(0, "#ffffff");
  g.addColorStop(0.35, rgba(c, 0.92));
  g.addColorStop(1, rgba(c, 0.08));
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, 7);
  ctx.fillStyle = g;
  ctx.shadowColor = rgba(c, 0.8);
  ctx.shadowBlur = 64;
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.fillStyle = "#04101f";
  ctx.textAlign = "center";
  ctx.font = "800 24px sans-serif";
  ctx.fillText("AI", cx, cy + 3);
  ctx.font = "12px monospace";
  ctx.fillText(qualified ? "HEALTHNET" : "SHADOW MODE", cx, cy + 22);
  ctx.textAlign = "left";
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
  const host = canvas.parentElement;
  if (host) {
    host.addEventListener("mousemove", (e) => {
      const r = canvas.getBoundingClientRect();
      const dpr = canvas.width / (r.width || 1);
      mouse.x = (e.clientX - r.left) * dpr;
      mouse.y = (e.clientY - r.top) * dpr;
    }, { passive: true });
    host.addEventListener("mouseleave", () => { mouse.x = -9999; mouse.y = -9999; }, { passive: true });
  }

  fetchTimer = setInterval(() => { if (aiEnabled) fetchShadow(shadowNode); }, REFRESH_MS);
  rafId = requestAnimationFrame(draw);
}

/* 回归脚本/调试入口: 设定 mock 影子态 (默认 qualified=false 演练 F7 降噪; 传 true 演练达标态)。 */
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
