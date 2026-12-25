/** AI 神经核心层 (连接场 Phase 0 影子模式)。
 *
 *  把春丽定版原型 connection-field-v3.html 的 canvas (神经元/突触/数据流/核心球)
 *  绑定到真实数据, 禁止纯装饰假动画 (契约: outputs/ZeroProxy-AI连接场-数据对接
 *  契约-2026-12-26.md):
 *    - 核心球颜色/脉冲 ← prob          绿<0.3 / 琥珀<0.85 / 红≥0.85, 频率随 prob
 *    - 故障概率数字/进度条 ← prob       每分钟刷新, 数字滚动过渡
 *    - 数据流粒子速度 ← 实时上下行速率   对数映射; 零流量粒子静止
 *    - 数据流粒子密度 ← 活跃连接数      连接数→粒子数, 封顶 120
 *    - 神经元放电 ← 每分钟推理事件+prob  推理完成瞬间全场放电波; 日常频率随 prob
 *    - 影子准确率文案 ← AUC/误报/样本数  无数据诚实显示「攒数据中」
 *    - 建议条 ← prob>0.85 的最优备选    Phase 0 只建议不执行
 *
 *  降级: ai_core_enabled 关 / 接口失败 / 无数据 → 隐藏 AI 层, 退化为现有连接场,
 *  零回归。性能: 神经元/粒子数按设备档位降级; prefers-reduced-motion 静止;
 *  页面不可见暂停 rAF。
 *
 *  接线: field.js renderField() 每次渲染调用 syncFieldAI(nodeId) —— 节点变化时
 *  拉取 /api/ai/shadow; 本模块自持 60s 刷新定时器与 rAF 循环。startFieldAI() 在
 *  dashboard 首次渲染时调用一次 (建 canvas + 绑监听 + 起循环)。
 */
import { $ } from "../lib/dom.js";
import { S } from "../lib/state.js";
import { api } from "../lib/api.js";

/* ---------------- 模块状态 ---------------- */
let canvas = null;
let ctx = null;
let started = false;
let rafId = 0;
let lastFrame = 0;

let aiEnabled = false;        // S.dash.ai.enabled 镜像
let shadow = null;            // 最近一次 /api/ai/shadow 响应体
let shadowNode = "";          // shadow 对应的节点 id (后端解析后)
let requestedNode = null;     // 最近一次请求的节点 id (空串 = 让后端自选出口)
let fetchInFlight = false;
let fetchTimer = 0;
let lastInferKey = "";        // "node:ts" — 推理事件检测 (放电波触发)
let discharge = 0;            // 0..1 全场放电波强度 (推理完成瞬间置 1, 逐帧衰减)

/* 渲染输入 (全部来自真实数据, 见上) */
let prob = null;              // 当前节点故障概率 (null = 攒数据中)
let connCount = 0;            // 活跃连接数 → 粒子密度
let rateBps = 0;              // 上行+下行 字节/秒 → 粒子速度
let prevTraffic = null;       // { t, total } 速率差分基线

const mouse = { x: -9999, y: -9999 };

/* 设备档位: 神经元/粒子数量分级 (契约「粒子/神经元数按设备性能降级」) */
let tier = 1;                 // 0 低配 / 1 中档 / 2 高配
let reduced = false;          // prefers-reduced-motion → 静止单帧
let pageVisible = true;       // document.visibilityState

const NEURONS_BY_TIER = [60, 110, 160];
const STREAMS_BY_TIER = [36, 64, 90];
const CAP_CONNS = 120;        // 粒子密度封顶 (契约)
const REFRESH_MS = 60000;     // prob 每分钟刷新 (契约)

let neurons = [];
let streams = [];

/* ---------------- 颜色与工具 ---------------- */
function color(p) {
  if (p == null) return [127, 178, 229];            // 中性蓝 = 攒数据中
  return p < 0.3 ? [46, 230, 168]                    // 绿
    : p < 0.85 ? [255, 176, 32]                      // 琥珀
      : [255, 77, 94];                               // 红
}
const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);

/* 速率 → 粒子速度对数映射; 零流量 → 0 (粒子静止)。rateBps 为字节/秒。 */
function speedFactor() {
  if (!(rateBps > 0)) return 0;
  return clamp(Math.log2(1 + rateBps / 256) / 6, 0, 1.4);
}

/* 连接数 → 目标粒子数 (封顶 CAP_CONNS); 至少保留 tier 基线的一半维持氛围。 */
function targetStreamCount() {
  const base = STREAMS_BY_TIER[tier];
  if (!(connCount > 0)) return Math.round(base * 0.5);
  return clamp(Math.round(base * 0.5 + (connCount / CAP_CONNS) * base * 0.5), Math.round(base * 0.5), base);
}

/* ---------------- canvas 生命周期 ---------------- */
function detectTier() {
  const mem = navigator.deviceMemory || 0;
  const cores = navigator.hardwareConcurrency || 0;
  const dpr = window.devicePixelRatio || 1;
  if (mem && mem <= 4) return 0;
  if (cores && cores <= 4) return 0;
  if ((mem && mem >= 8) && cores >= 8 && dpr <= 2) return 2;
  return 1;
}

function buildField() {
  const nCount = NEURONS_BY_TIER[tier];
  neurons = [];
  for (let i = 0; i < nCount; i += 1) {
    const a = Math.random() * Math.PI * 2;
    const r = 90 + Math.pow(Math.random(), 0.6) * 430;
    neurons.push({ a, r, sp: (Math.random() - 0.5) * 0.0006, ph: Math.random() * 7, fire: 0 });
  }
  syncStreams();
}

function syncStreams() {
  const target = targetStreamCount();
  while (streams.length < target) {
    streams.push({ t: Math.random(), s: 0.001 + Math.random() * 0.002, lane: Math.random() });
  }
  if (streams.length > target) streams.length = target;
}

function resizeCanvas() {
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.offsetWidth || 800;
  const h = canvas.offsetHeight || 420;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
}

/* ---------------- 数据接线 ---------------- */
function applyShadow(body, node) {
  shadow = body;
  shadowNode = node;
  aiEnabled = body && body.enabled !== false;
  const p = body && typeof body.prob === "number" ? body.prob : null;
  prob = p;
  const conns = body && body.connections ? body.connections : {};
  const byNode = conns.by_node || {};
  connCount = node && typeof byNode[node] === "number" ? byNode[node] : (conns.total || 0);
  // 推理事件检测: 目标节点最新预测 ts 前进 → 全场放电波
  const series = (body && body.prob_series_60m) || [];
  const latestTs = series.length ? series[series.length - 1].ts : 0;
  const key = node + ":" + latestTs;
  if (latestTs && key !== lastInferKey) {
    lastInferKey = key;
    discharge = 1;
  }
  syncStreams();
  renderAiPanel();
}

function degrade() {
  aiEnabled = false;
  prob = null;
  connCount = 0;
  shadow = null;
  renderAiPanel();
  setLayerVisible(false);   // AI 关/接口失败 → 整层隐藏, 退化为现有连接场 (零回归)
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
    degrade();   // 接口失败 → 隐藏 AI 层 (零回归)
  } finally {
    fetchInFlight = false;
  }
}

/* 由 field.js renderField() 调用: 同步当前节点, 节点变化则刷新。首次调用惰性启动。 */
export function syncFieldAI(nodeId) {
  if (!started) startFieldAI();
  if (!canvas) return;
  const enabled = !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  if (!enabled) { degrade(); return; }
  aiEnabled = true;
  // 速率差分 (S.dash.traffic 为累计计数器; 与 renderTraffic 同口径) → 上一区间速率
  const tr = S.dash && S.dash.traffic;
  if (tr && tr.available !== false) {
    const total = Number(tr.total) || 0;
    const now = Date.now();
    if (prevTraffic) {
      const dt = (now - prevTraffic.t) / 1000;
      const delta = total - prevTraffic.total;
      rateBps = delta >= 0 && dt > 0 ? delta / dt : 0;   // 计数器归零 → 静止
    }
    prevTraffic = { t: now, total };
  } else {
    rateBps = 0;
    prevTraffic = null;
  }
  const node = nodeId || "";
  if (node !== requestedNode || !shadow) {
    requestedNode = node;
    lastInferKey = "";
    fetchShadow(node);
  }
  setLayerVisible(true);
}

let layerOn = false;          // AI 层当前是否可见 (隐藏时 draw 跳过渲染)
function setLayerVisible(on) {
  layerOn = !!on;
  const root = $("#connection-field");
  if (root) root.classList.toggle("ai-layer-on", layerOn);
}

/* ---------------- AI 概率面板 (DOM) ---------------- */
function renderAiPanel() {
  const panel = $("#field-ai-panel");
  if (!panel) return;
  const on = aiEnabled && !!(S.dash && S.dash.ai && S.dash.ai.enabled);
  panel.classList.toggle("hidden", !on);
  if (!on) return;
  const c = color(prob);
  const css = rgba(c, 1);
  const probEl = $("#field-ai-prob");
  const barEl = $("#field-ai-bar-fill");
  const adviceEl = $("#field-ai-advice");
  const shadowEl = $("#field-ai-shadow");
  if (probEl) {
    probEl.textContent = prob == null ? "攒数据中" : `${Math.round(prob * 100)}%`;
    probEl.style.color = css;
  }
  if (barEl) {
    const pct = prob == null ? 0 : Math.round(prob * 100);
    barEl.style.width = pct + "%";
    barEl.style.background = css;
    barEl.style.color = css;
  }
  if (adviceEl) {
    const sug = shadow && shadow.suggestion;
    if (prob != null && prob > 0.85 && sug) {
      adviceEl.className = "field-ai-advice warn";
      adviceEl.textContent = `AI 建议切换到「${sug.name}」· 备用节点故障概率更低`;
    } else if (prob != null && prob > 0.3) {
      adviceEl.className = "field-ai-advice warn";
      adviceEl.textContent = "AI 预警：故障概率爬升，神经核心密切监测";
    } else if (prob == null) {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = "神经核心攒数据中 · 暂无预测";
    } else {
      adviceEl.className = "field-ai-advice";
      adviceEl.textContent = "神经核心巡检中 · 全链路健康";
    }
  }
  if (shadowEl) {
    const s = shadow || {};
    const hasSamples = (s.samples || 0) > 0;
    const ver = s.model_version ? `HealthNet ${s.model_version}` : "HealthNet";
    shadowEl.textContent = hasSamples
      ? `影子评估 · AUC ${fmtNum(s.auc)} · 误报 ${fmtPct(s.false_alarm)} · 样本 ${s.samples} · ${ver}`
      : `影子模式攒数据中 · ${ver}`;
  }
}

function fmtNum(v) { return typeof v === "number" ? v.toFixed(3) : "—"; }
function fmtPct(v) { return typeof v === "number" ? `${Math.round(v * 100)}%` : "—"; }

/* ---------------- 渲染循环 (移植 v3 原型, 绑定真实数据) ---------------- */
function draw(now) {
  rafId = requestAnimationFrame(draw);
  if (!pageVisible || !ctx || !canvas) return;
  if (!layerOn) return;   // AI 层隐藏 (关/降级): 跳过渲染, rAF 保活代价极低
  if (reduced && lastFrame && now - lastFrame < 1000) return;   // 减弱动态: ~1fps 静止
  lastFrame = now;
  const W = canvas.width;
  const H = canvas.height;
  if (!W || !H) return;
  const cx = W / 2;
  const cy = H / 2;
  const c = color(prob);
  const p = prob == null ? 0.12 : prob;    // 视觉脉冲用 (攒数据中 → 缓慢中性脉冲)
  ctx.clearRect(0, 0, W, H);

  // 背景星尘网格
  ctx.fillStyle = "rgba(120,180,255,.10)";
  const step = tier === 0 ? 72 : 56;
  for (let x = 40; x < W; x += step) {
    for (let y = 30; y < H; y += step) {
      ctx.beginPath(); ctx.arc(x, y, 1.4, 0, 7); ctx.fill();
    }
  }

  // 神经元位置 (轨道运动, 速度随 prob 升高)
  const pos = neurons.map((n) => {
    n.a += n.sp * (1 + p * 2);
    return {
      x: cx + Math.cos(n.a) * n.r * 1.55,
      y: cy + Math.sin(n.a) * n.r * 0.62 - Math.sin(n.a) * n.r * 0.12,
      n,
    };
  });

  // 突触连线 (近邻)
  const synapseDist = 26000;
  ctx.lineWidth = 1.1;
  for (let i = 0; i < pos.length; i += 1) {
    for (let j = i + 1; j < pos.length; j += 1) {
      const dx = pos[i].x - pos[j].x;
      const dy = pos[i].y - pos[j].y;
      const d = dx * dx + dy * dy;
      if (d < synapseDist) {
        ctx.beginPath();
        ctx.moveTo(pos[i].x, pos[i].y);
        ctx.lineTo(pos[j].x, pos[j].y);
        ctx.strokeStyle = rgba(c, (1 - d / synapseDist) * 0.26);
        ctx.stroke();
      }
    }
  }

  // 神经元放电: 鼠标激发 + 随机 (频率随 prob) + 推理放电波
  discharge *= 0.94;
  for (const q of pos) {
    const md = Math.hypot(q.x - mouse.x, q.y - mouse.y);
    if (md < 190) q.n.fire = 1;
    if (Math.random() < 0.0012 + p * 0.01 + discharge * 0.5) q.n.fire = 1;
    q.n.fire *= 0.94;
    const base = 2.4 + Math.sin(now / 700 + q.n.ph) * 0.8;
    const glow = Math.max(q.n.fire, discharge) * 9;
    if (glow > 1) {
      const g = ctx.createRadialGradient(q.x, q.y, 0, q.x, q.y, glow * 3);
      g.addColorStop(0, rgba(c, 0.8));
      g.addColorStop(1, rgba(c, 0));
      ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(q.x, q.y, glow * 3, 0, 7); ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(q.x, q.y, base + q.n.fire * 2.4, 0, 7);
    ctx.fillStyle = rgba(c, 0.5 + q.n.fire * 0.5);
    ctx.fill();
  }

  // 数据流: 左设备 → 核心 → 右出口 (速度 ← 实时速率对数映射; 零流量静止)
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
  ctx.strokeStyle = "rgba(110,190,255,.30)";
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  ctx.moveTo(A.x, A.y);
  ctx.quadraticCurveTo(ctrl1.x, ctrl1.y, B.x, B.y);
  ctx.quadraticCurveTo(ctrl2.x, ctrl2.y, C.x, C.y);
  ctx.stroke();
  ctx.setLineDash([]);
  const sf = speedFactor();
  for (const s of streams) {
    if (!reduced) s.t = (s.t + s.s * (0.4 + p * 1.6 + sf * 2.4)) % 1;
    const pt = s.t < 0.5 ? bez(A, ctrl1, B, s.t * 2) : bez(B, ctrl2, C, (s.t - 0.5) * 2);
    ctx.beginPath();
    ctx.arc(pt.x, pt.y, 3.2, 0, 7);
    ctx.fillStyle = "rgba(110,210,255,.92)";
    ctx.shadowColor = "#4db8ff";
    ctx.shadowBlur = 12;
    ctx.fill();
    ctx.shadowBlur = 0;
  }

  // 神经核心: 发光球 + 脉冲波 (频率随 prob; 推理放电波叠加)
  const pulse = 1 + Math.sin(now / (760 - p * 520)) * 0.10;
  const R = 68 * pulse;
  for (let i = 0; i < 3; i += 1) {
    const rr = R + ((now / (14 - p * 8) + i * 70) % 210);
    ctx.beginPath();
    ctx.arc(cx, cy, rr, 0, 7);
    ctx.strokeStyle = rgba(c, Math.max(0, 0.30 - rr / 700));
    ctx.lineWidth = 2.2;
    ctx.stroke();
  }
  if (discharge > 0.05) {   // 推理完成 → 全场放电波环
    ctx.beginPath();
    ctx.arc(cx, cy, R + (1 - discharge) * 320, 0, 7);
    ctx.strokeStyle = rgba(c, discharge * 0.5);
    ctx.lineWidth = 3;
    ctx.stroke();
  }
  const g = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
  g.addColorStop(0, "#ffffff");
  g.addColorStop(0.35, rgba(c, 0.95));
  g.addColorStop(1, rgba(c, 0.08));
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, 7);
  ctx.fillStyle = g;
  ctx.shadowColor = rgba(c, 0.9);
  ctx.shadowBlur = 80;
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.fillStyle = "#04101f";
  ctx.textAlign = "center";
  ctx.font = "800 26px sans-serif";
  ctx.fillText("AI", cx, cy + 4);
  ctx.font = "13px monospace";
  ctx.fillText("NEURAL CORE", cx, cy + 24);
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
  // canvas 是 pointer-events:none 背景层, 鼠标监听挂在父级 .field-canvas 上,
  // 坐标按 canvas 矩形换算 (inset:0 → 两者矩形一致)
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

  // prob 每分钟刷新 (契约); 节点变化由 syncFieldAI 触发
  fetchTimer = setInterval(() => { if (aiEnabled) fetchShadow(shadowNode); }, REFRESH_MS);
  rafId = requestAnimationFrame(draw);
}

/* 回归脚本/调试入口: 直接设定 prob 三档 (mock 截图用)。 */
export function mockProb(p) {
  if (!started) startFieldAI();
  const node = shadowNode || "vless-reality";
  const series = [];
  const now = Date.now() / 1000;
  for (let i = 12; i >= 0; i -= 1) series.push({ ts: Math.round(now - i * 60), prob: p });
  aiEnabled = true;
  setLayerVisible(true);
  applyShadow({ ok: true, enabled: true, prob: p, prob_node: node, prob_series_60m: series, samples: 0, model_version: "mock" }, node);
}