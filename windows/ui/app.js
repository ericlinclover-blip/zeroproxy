// ZeroProxy Windows 前端 —— 液态球主窗口 (派单 W1-8)。
//
// 驱动方式: 后端事件 zp://state / zp://telemetry 推送 (启动时各拉一次快照),
// 前端纯渲染 + fire-and-forget 命令 (对齐 Mac @Published + Task)。
// 液态球 = LiquidOrbSwitch.swift 的 Canvas 移植 (232px 画布 / 148px 球径 /
// 能量·呼吸·双环冲击波·60 刻度彗星环盘·折射环· busy 扫光弧·球体玻璃层·中央徽记)。
// 文案 = i18n.js (ZPStrings 移植); 通知文案后端已按语言本地化, 直接显示。
"use strict";

const TAURI = window.__TAURI__ || null;
const invoke = TAURI ? TAURI.core.invoke : async () => null;
const listen = TAURI && TAURI.event && TAURI.event.listen;

const $ = (id) => document.getElementById(id);

// ─────────────────────────────────────────────── 前端状态

let state = null; // 最近一次 zp://state 快照 (真源在后端)
let telemetry = null; // 最近一次 zp://telemetry 快照
let lastRippleGen = -1; // 涟漪世代号 (变化 → 放冲击波)
let lastNotice = null; // 去重 toast
let showDrawer = false;
let showPasteField = false;
let confirmUnpair = false;
let uptimeBaseMs = null; // connected 起点 (本地推算, 每秒 tick)

const t = () => stringsFor(state ? state.lang : "zh");

// ─────────────────────────────────────────────── 画布调色常量 (Canvas 不吃 CSS 变量)

// ZPPalette 的画布用子集 (ThemeSystem.swift L46-131)。
const PAL = {
  dark: {
    ink: [248, 250, 252],
    accent: [10, 132, 255],
    accent2: [99, 102, 241],
    teal: [45, 212, 191],
    warn: [251, 191, 36],
    err: [251, 113, 133],
    white: [255, 255, 255],
    border: [255, 255, 255],
  },
  light: {
    ink: [11, 17, 32],
    accent: [0, 122, 255],
    accent2: [88, 86, 214],
    teal: [13, 148, 136],
    warn: [217, 119, 6],
    err: [225, 29, 72],
    white: [255, 255, 255],
    border: [15, 23, 42],
  },
};

// LiquidOrbSwitch.orbSpec 的 1:1 移植 (颜色值 = Swift Color(red:…)×255)。
function orbSpecFor(phase, dark) {
  const P = PAL[dark ? "dark" : "light"];
  switch (phase) {
    case "connected":
      return dark
        ? { primary: [74, 222, 128], secondary: [45, 212, 191], accent: [10, 132, 255],
            coreTop: [15, 87, 71, 0.88], coreMid: [10, 43, 54, 0.92], coreEdge: [8, 23, 33, 0.96] }
        : { primary: [22, 163, 74], secondary: [13, 148, 136], accent: [0, 122, 255],
            coreTop: [46, 209, 153, 0.92], coreMid: [18, 158, 138, 0.9], coreEdge: [10, 92, 112, 0.94] };
    case "connecting":
    case "pairing":
    case "disconnecting":
      return dark
        ? { primary: [10, 132, 255], secondary: [99, 102, 241], accent: [56, 189, 248],
            coreTop: [26, 61, 122, 0.88], coreMid: [18, 33, 71, 0.92], coreEdge: [10, 18, 41, 0.96] }
        : { primary: [0, 122, 255], secondary: [88, 86, 214], accent: [56, 189, 248],
            coreTop: [66, 163, 255, 0.92], coreMid: [36, 112, 235, 0.9], coreEdge: [61, 61, 184, 0.94] };
    case "reconnecting":
      return { primary: P.warn, secondary: P.teal, accent: [255, 219, 117],
        coreTop: [235, 153, 41, dark ? 0.55 : 0.86], coreMid: [133, 77, 26, 0.9], coreEdge: [61, 36, 20, 0.95] };
    case "error":
      return { primary: P.err, secondary: P.warn, accent: [255, 133, 158],
        coreTop: [219, 56, 82, dark ? 0.52 : 0.85], coreMid: [117, 28, 46, 0.92], coreEdge: [56, 15, 26, 0.96] };
    default: // unpaired / disconnected
      return dark
        ? { primary: [10, 132, 255], secondary: [99, 102, 241], accent: [56, 189, 248],
            coreTop: [38, 46, 69, 0.86], coreMid: [23, 28, 43, 0.92], coreEdge: [13, 15, 28, 0.96] }
        : { primary: [0, 122, 255], secondary: [88, 86, 214], accent: [45, 212, 191],
            coreTop: [255, 255, 255, 0.96], coreMid: [232, 240, 252, 0.9], coreEdge: [209, 222, 245, 0.92] };
  }
}

function rgba(c, aMul) {
  const a = (c.length > 3 ? c[3] : 1) * (aMul == null ? 1 : aMul);
  return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
}

// ─────────────────────────────────────────────── 液态球渲染

const CANVAS = 232;
const ORB_D = 148;

const orb = {
  ctx: null,
  phase: "unpaired",
  activity: 0,
  hovering: false,
  hoverPoint: { x: 0.5, y: 0.28 },
  rippleStart: null, // 秒 (performance.now 基准)
};

function drawOrb(tSec) {
  const ctx = orb.ctx;
  if (!ctx) return;
  ctx.clearRect(0, 0, CANVAS, CANVAS);

  const dark = !state || state.theme !== "light";
  const P = PAL[dark ? "dark" : "light"];
  const phase = orb.phase;
  const isActive = phase === "connected" || phase === "reconnecting";
  const isBusy =
    phase === "pairing" || phase === "connecting" || phase === "disconnecting" || phase === "reconnecting";
  const activity = orb.activity;
  const spec = orbSpecFor(phase, dark);

  // 能量与呼吸 (LiquidOrbSwitch.drawOpticalField)
  let energy;
  if (phase === "connected") energy = 0.58 + activity * 0.42;
  else if (isBusy) energy = 0.9;
  else if (phase === "error") energy = 0.48;
  else energy = orb.hovering ? 0.34 : 0.2;

  const breathe = Math.sin(tSec * (isBusy ? 3.8 : phase === "connected" ? 1.8 : 0.95)) * 0.5 + 0.5;

  const cx = CANVAS / 2;
  const cy = CANVAS / 2;
  const R = ORB_D / 2;

  // 1. 双环错峰光子冲击波 (ripple_gen 变化时 rippleStart 被置位)
  if (orb.rippleStart !== null) {
    const elapsed = tSec - orb.rippleStart;
    for (let idx = 0; idx < 2; idx++) {
      const local = elapsed - idx * 0.16;
      if (local >= 0 && local < 1.35) {
        const p = local / 1.35;
        const eased = 1 - Math.pow(1 - p, 3);
        const waveR = R + 8 + eased * 44;
        const alpha = (1 - p) * (idx === 0 ? 0.64 : 0.36);
        ctx.beginPath();
        ctx.arc(cx, cy, waveR, 0, Math.PI * 2);
        ctx.strokeStyle = rgba(idx === 0 ? spec.primary : spec.secondary, alpha);
        ctx.lineWidth = Math.max(0.8, (idx === 0 ? 2.8 : 1.6) * (1 - p));
        ctx.stroke();
      }
    }
    if (elapsed > 1.51) orb.rippleStart = null;
  }

  // 2. 球后环境极光晕
  const haloR = R * (1.42 + breathe * 0.09 * energy + (orb.hovering ? 0.05 : 0));
  const haloMul = dark ? 1.0 : 0.78;
  const hg = ctx.createRadialGradient(cx, cy, R * 0.28, cx, cy, haloR);
  hg.addColorStop(0.24, rgba(spec.primary, 0.34 * energy * haloMul));
  hg.addColorStop(0.62, rgba(spec.secondary, 0.18 * energy * haloMul));
  hg.addColorStop(1, "rgba(0,0,0,0)");
  ctx.beginPath();
  ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
  ctx.fillStyle = hg;
  ctx.fill();

  // 3. 60 刻度游标环盘 + 轨道彗星光
  const tickCount = 60;
  const tickInnerBase = R + 12;
  const cometAngle = (tSec * (isBusy ? 2.8 : 0.65)) % (Math.PI * 2);
  for (let i = 0; i < tickCount; i++) {
    const angle = (i / tickCount) * Math.PI * 2 - Math.PI / 2;
    const isMajor = i % 5 === 0;
    const len = isMajor ? 5.8 : 3.2;
    const r0 = tickInnerBase;
    const r1 = tickInnerBase + len;
    let delta = (angle - cometAngle) % (Math.PI * 2);
    if (delta < 0) delta += Math.PI * 2;
    const cometProx = Math.exp(-delta * (isBusy ? 2.2 : 1.4));
    const baseAlpha = dark ? (isMajor ? 0.2 : 0.09) : (isMajor ? 0.16 : 0.07);
    const activeBoost = isBusy
      ? cometProx * 0.85
      : isActive
        ? 0.28 + cometProx * 0.42 * (0.65 + activity * 0.35)
        : orb.hovering
          ? 0.14
          : 0.0;
    const usePrimary = isActive || isBusy;
    const alpha = usePrimary
      ? Math.min(0.95, baseAlpha + activeBoost)
      : Math.min(0.45, baseAlpha + activeBoost);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(angle) * r0, cy + Math.sin(angle) * r0);
    ctx.lineTo(cx + Math.cos(angle) * r1, cy + Math.sin(angle) * r1);
    ctx.strokeStyle = usePrimary ? rgba(spec.primary, alpha) : rgba(P.ink, alpha);
    ctx.lineWidth = isMajor ? 1.25 : 0.85;
    ctx.stroke();
  }

  // 4. 内圈色散折射环 (conic gradient 随时间旋转)
  const ringR = R + 6.5 + breathe * 1.2;
  if (ctx.createConicGradient) {
    const cg = ctx.createConicGradient(tSec * (isBusy ? 2.6 : 0.45), cx, cy);
    cg.addColorStop(0, rgba(spec.primary, isActive ? 0.65 : 0.28));
    cg.addColorStop(1 / 3, rgba(spec.secondary, isActive ? 0.35 : 0.14));
    cg.addColorStop(2 / 3, rgba(dark ? P.white : P.accent, orb.hovering ? 0.45 : 0.2));
    cg.addColorStop(1, rgba(spec.primary, isActive ? 0.65 : 0.28));
    ctx.beginPath();
    ctx.arc(cx, cy, ringR, 0, Math.PI * 2);
    ctx.strokeStyle = cg;
    ctx.lineWidth = isActive ? 1.5 : 1.05;
    ctx.stroke();
  }

  // 5. busy 轨道扫光弧
  if (isBusy) {
    const arcR = R + 6.5;
    const start = tSec * 3.2;
    const end = start + Math.PI * 0.72;
    const lg = ctx.createLinearGradient(cx - arcR, cy, cx + arcR, cy);
    lg.addColorStop(0, rgba(spec.primary, 0.05));
    lg.addColorStop(0.55, rgba(spec.primary, 1));
    lg.addColorStop(1, "rgba(255,255,255,0.95)");
    ctx.beginPath();
    ctx.arc(cx, cy, arcR, start, end);
    ctx.strokeStyle = lg;
    ctx.lineWidth = 2.6;
    ctx.lineCap = "round";
    ctx.stroke();
    ctx.lineCap = "butt";
  }

  // 6. 液态玻璃球体
  // 6a. 雕塑式悬浮投影
  ctx.save();
  ctx.shadowColor = dark
    ? "rgba(0,0,0,0.55)"
    : isActive
      ? rgba(spec.primary, 0.28)
      : "rgba(15,23,42,0.18)";
  ctx.shadowBlur = 18;
  ctx.shadowOffsetY = 12;
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.fillStyle = dark ? "rgba(0,0,0,0.30)" : "rgba(255,255,255,0.55)";
  ctx.fill();
  ctx.restore();

  // 6b. 球内 (裁剪)
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.clip();

  // 光学基底玻璃介质
  const bg = ctx.createRadialGradient(cx - R * 0.18, cy - R * 0.24, 4, cx - R * 0.18, cy - R * 0.24, R * 1.18);
  bg.addColorStop(0, rgba(spec.coreTop));
  bg.addColorStop(0.56, rgba(spec.coreMid));
  bg.addColorStop(1, rgba(spec.coreEdge));
  ctx.beginPath();
  ctx.arc(cx, cy, R + 1, 0, Math.PI * 2);
  ctx.fillStyle = bg;
  ctx.fill();

  // 三团相位调制内部焦散等离子体
  for (let i = 0; i < 3; i++) {
    const speed = (isBusy ? 1.95 : phase === "connected" ? 0.95 : 0.42) * (i % 2 === 0 ? 1.0 : -0.82);
    const angle = tSec * speed + (i * Math.PI * 2) / 3;
    const orbitR = R * (phase === "connected" ? 0.36 : 0.28);
    const bx = cx + Math.cos(angle) * orbitR + (orb.hoverPoint.x - 0.5) * 20;
    const by = cy + Math.sin(angle * 1.15) * orbitR + (orb.hoverPoint.y - 0.5) * 20;
    const br = R * (0.64 + breathe * 0.08);
    const blobColor = i === 0 ? spec.primary : i === 1 ? spec.secondary : spec.accent;
    const blobOpacity =
      isActive || isBusy ? (dark ? 0.44 : 0.34) + activity * 0.2 : dark ? 0.24 : 0.2;
    const bg2 = ctx.createRadialGradient(bx, by, 2, bx, by, br);
    bg2.addColorStop(0, rgba(blobColor, blobOpacity));
    bg2.addColorStop(1, rgba(blobColor, 0));
    ctx.beginPath();
    ctx.arc(bx, by, br, 0, Math.PI * 2);
    ctx.fillStyle = bg2;
    ctx.fill();
  }

  // 光标追踪镜面高光
  const gx = cx + (orb.hoverPoint.x - 0.5) * R * 0.85;
  const gy = cy + (orb.hoverPoint.y - 0.5) * R * 0.85 - R * 0.22;
  const glintR = R * 0.72;
  const glintA = orb.hovering ? (dark ? 0.34 : 0.65) : dark ? 0.22 : 0.48;
  const gg = ctx.createRadialGradient(gx, gy, 0, gx, gy, glintR);
  gg.addColorStop(0, `rgba(255,255,255,${glintA})`);
  gg.addColorStop(0.45, "rgba(255,255,255,0.06)");
  gg.addColorStop(1, "rgba(255,255,255,0)");
  ctx.beginPath();
  ctx.arc(gx, gy, glintR, 0, Math.PI * 2);
  ctx.fillStyle = gg;
  ctx.fill();

  // 上缘弧形玻璃弯月面
  const capY = cy - R * 0.9;
  const capH = R * 0.78;
  const mg = ctx.createLinearGradient(cx, capY, cx, capY + capH);
  mg.addColorStop(0, `rgba(255,255,255,${dark ? 0.42 : 0.78})`);
  mg.addColorStop(1, "rgba(255,255,255,0.02)");
  ctx.beginPath();
  ctx.ellipse(cx, capY + capH / 2, R * 0.74, capH / 2, 0, 0, Math.PI * 2);
  ctx.fillStyle = mg;
  ctx.fill();

  // 底部内折射焦散反弹
  const bounceCY = cy + R * 0.78;
  const bgr = ctx.createRadialGradient(cx, bounceCY, 2, cx, bounceCY, R * 0.65);
  bgr.addColorStop(0, rgba(spec.primary, isActive ? 0.58 : 0.26));
  bgr.addColorStop(1, rgba(spec.primary, 0));
  ctx.beginPath();
  ctx.ellipse(cx, cy + R * 0.71, R * 0.62, R * 0.29, 0, 0, Math.PI * 2);
  ctx.fillStyle = bgr;
  ctx.fill();

  ctx.restore(); // 球内裁剪结束

  // 7. 锐利菲涅尔玻璃斜边
  const bev = ctx.createLinearGradient(cx - R * 0.5, cy - R, cx + R * 0.5, cy + R);
  bev.addColorStop(0, `rgba(255,255,255,${dark ? 0.72 : 0.98})`);
  bev.addColorStop(0.48, rgba(spec.primary, isActive ? 0.58 : 0.28));
  bev.addColorStop(1, `rgba(255,255,255,${dark ? 0.28 : 0.62})`);
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.strokeStyle = bev;
  ctx.lineWidth = 1.4;
  ctx.stroke();

  // 8. 中央徽记
  drawEmblem(ctx, tSec, cx, cy, spec, P, dark, isActive || isBusy, isBusy, phase);
}

// 中央徽记: 圆形底盘 + 阶段字形 (link / sparkle / power), busy 时旋转。
function drawEmblem(ctx, tSec, cx, cy, spec, P, dark, activeGlow, isBusy, phase) {
  const useDarkInk = !dark && !activeGlow;

  ctx.beginPath();
  ctx.arc(cx, cy, 32, 0, Math.PI * 2);
  ctx.fillStyle = useDarkInk
    ? "rgba(255,255,255,0.55)"
    : `rgba(255,255,255,${activeGlow ? 0.14 : 0.07})`;
  ctx.fill();
  ctx.strokeStyle = useDarkInk
    ? rgba(P.border, 0.5)
    : `rgba(255,255,255,${activeGlow ? 0.38 : 0.18})`;
  ctx.lineWidth = 0.85;
  ctx.stroke();

  ctx.save();
  ctx.translate(cx, cy);
  if (isBusy) ctx.rotate((((tSec * 68) % 360) * Math.PI) / 180);
  ctx.shadowColor = rgba(spec.primary, activeGlow ? 0.75 : 0.16);
  ctx.shadowBlur = activeGlow ? 10 : 4;
  const grad = ctx.createLinearGradient(0, -14, 0, 14);
  if (useDarkInk) {
    grad.addColorStop(0, rgba(P.accent));
    grad.addColorStop(1, rgba(P.accent2));
  } else if (activeGlow) {
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(1, "rgba(255,255,255,0.92)");
  } else {
    grad.addColorStop(0, "rgba(255,255,255,0.94)");
    grad.addColorStop(1, "rgba(255,255,255,0.68)");
  }
  ctx.strokeStyle = grad;
  ctx.fillStyle = grad;
  ctx.lineWidth = 1.7;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  drawGlyph(ctx, phase);
  ctx.restore();
}

// SF Symbols 的画布近似: link = 双环链环, sparkle = 四角星, power = 电源符。
function drawGlyph(ctx, phase) {
  if (phase === "unpaired") {
    ctx.save();
    ctx.rotate(-Math.PI / 4);
    ctx.beginPath();
    ctx.ellipse(-5.6, 0, 7.4, 4.4, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(5.6, 0, 7.4, 4.4, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
    return;
  }
  if (phase === "pairing" || phase === "connecting" || phase === "reconnecting" || phase === "disconnecting") {
    // sparkle: 四角凹边星 (外点 N/E/S/W, 控制点靠近圆心 → 内凹曲线)
    const r = 12.5;
    const c = 2.4;
    const pts = [];
    for (let k = 0; k < 4; k++) {
      const a = -Math.PI / 2 + (k * Math.PI) / 2;
      pts.push([Math.cos(a) * r, Math.sin(a) * r]);
    }
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let k = 0; k < 4; k++) {
      const next = pts[(k + 1) % 4];
      const midA = -Math.PI / 2 + ((k + 0.5) * Math.PI) / 2;
      ctx.quadraticCurveTo(Math.cos(midA) * c, Math.sin(midA) * c, next[0], next[1]);
    }
    ctx.closePath();
    ctx.fill();
    return;
  }
  // power: 顶部开口的圆弧 + 竖线
  ctx.beginPath();
  ctx.arc(0, 1.6, 9.4, -Math.PI / 2 + 0.66, (-Math.PI / 2 - 0.66) + Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(0, -12.6);
  ctx.lineTo(0, -2.6);
  ctx.stroke();
}

let orbRafId = null;
let lastOrbDrawMs = 0;

function orbLoop(now) {
  orbRafId = null;
  if (document.hidden) return;
  const activeAnim =
    orb.hovering ||
    orb.rippleStart !== null ||
    orb.phase === "connected" ||
    orb.phase === "connecting" ||
    orb.phase === "pairing" ||
    orb.phase === "disconnecting" ||
    orb.phase === "reconnecting";
  // 空闲未连接时降频至 ~20fps 降耗电; 活跃/悬停/涟漪保持 60fps
  if (activeAnim || now - lastOrbDrawMs >= 50) {
    lastOrbDrawMs = now;
    drawOrb(now / 1000);
  }
  orbRafId = requestAnimationFrame(orbLoop);
}

function startOrbLoop() {
  if (orbRafId == null && !document.hidden) {
    orbRafId = requestAnimationFrame(orbLoop);
  }
}

function stopOrbLoop() {
  if (orbRafId != null) {
    cancelAnimationFrame(orbRafId);
    orbRafId = null;
  }
}

function setupOrb() {
  const cv = $("orb");
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  cv.width = CANVAS * dpr;
  cv.height = CANVAS * dpr;
  orb.ctx = cv.getContext("2d");
  orb.ctx.scale(dpr, dpr);

  const wrap = $("orb-wrap");
  wrap.addEventListener("click", handlePrimaryOrbTap);
  wrap.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") handlePrimaryOrbTap();
  });
  wrap.addEventListener("mouseenter", () => {
    orb.hovering = true;
    startOrbLoop();
  });
  wrap.addEventListener("mouseleave", () => {
    orb.hovering = false;
  });
  wrap.addEventListener("mousemove", (ev) => {
    const r = wrap.getBoundingClientRect();
    orb.hoverPoint.x = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width));
    orb.hoverPoint.y = Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height));
  });

  // 窗口隐藏到托盘或不可见时彻底暂停 Canvas 动画 (0% 后台 GPU/CPU 占用)
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopOrbLoop();
    } else {
      lastOrbDrawMs = 0;
      startOrbLoop();
    }
  });

  startOrbLoop();
}

// ─────────────────────────────────────────────── 火花线 (SparklineWaveform 移植)

function drawSparkline(values) {
  const cv = $("sparkline");
  if (!cv) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = cv.clientWidth || 150;
  const h = 30;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!values || values.length < 2) return;

  const peak = Math.max(Math.max.apply(null, values), 16384);
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * w;
    const norm = Math.min(1, Math.max(0, v / peak));
    return { x, y: h - Math.max(2, norm * (h - 4)) };
  });

  ctx.beginPath();
  ctx.moveTo(pts[0].x, h);
  ctx.lineTo(pts[0].x, pts[0].y);
  for (let i = 1; i < pts.length; i++) {
    const prev = pts[i - 1];
    const curr = pts[i];
    ctx.quadraticCurveTo(prev.x, prev.y, (prev.x + curr.x) / 2, (prev.y + curr.y) / 2);
  }
  ctx.lineTo(pts[pts.length - 1].x, pts[pts.length - 1].y);

  const dark = !state || state.theme !== "light";
  const P = PAL[dark ? "dark" : "light"];
  const g = ctx.createLinearGradient(0, 0, w, 0);
  g.addColorStop(0, rgba(P.accent));
  g.addColorStop(1, rgba(P.teal));
  ctx.strokeStyle = g;
  ctx.lineWidth = 1.7;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.stroke();
}

// ─────────────────────────────────────────────── 格式化 (ByteFormatter 移植)

function fmtSpeed(bytesPerSec) {
  const v = Math.max(0, bytesPerSec || 0);
  if (v < 1024) return `${Math.round(v)} B/s`;
  if (v < 1048576) return `${(v / 1024).toFixed(1)} KB/s`;
  if (v < 1073741824) return `${(v / 1048576).toFixed(1)} MB/s`;
  return `${(v / 1073741824).toFixed(2)} GB/s`;
}

function fmtDuration(secs) {
  if (secs == null) return "00:00";
  const sec = Math.max(0, Math.floor(secs));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}

function latencyClass(ms) {
  if (ms < 120) return "ok";
  if (ms < 260) return "warn";
  return "err";
}

// TelemetrySnapshot.activityLevel (AppModels.swift L129): 对数归一化光呼吸强度。
function activityLevelOf(tel) {
  if (!tel) return 0;
  const mbps = ((tel.up_rate || 0) + (tel.down_rate || 0)) / 1048576;
  if (mbps <= 0.005) return 0;
  return Math.min(1, Math.log10(1 + mbps * 9) / 1.8);
}

// ─────────────────────────────────────────────── 渲染

let lastNoticeSeen = null;

function renderState() {
  if (!state) return;
  const s = t();

  // 主题 (CSS 变量随 body 类切换)
  document.body.classList.toggle("dark", state.theme !== "light");
  document.body.classList.toggle("light", state.theme === "light");

  orb.phase = state.phase;
  orb.activity = activityLevelOf(telemetry);

  // 顶栏
  $("brand-domain").textContent = state.domain || "ZeroProxy";
  const dot = $("status-dot");
  dot.className = "status-dot";
  if (state.phase === "connected") dot.classList.add("on");
  else if (state.phase === "connecting" || state.phase === "pairing") dot.classList.add("busy");
  else if (state.phase === "reconnecting") dot.classList.add("warn");
  else if (state.phase === "error") dot.classList.add("err");
  $("btn-lang").textContent = state.lang === "zh" ? "EN" : "中";
  $("btn-lang").title = state.lang === "zh" ? s.langTipToEn : s.langTipToZh;
  $("btn-theme").title = s.themeTip;
  $("btn-prefs").title = s.prefsTip;
  $("btn-hide").title = s.hideTip;

  // 标题/副标题: 英文按 phase 覆盖; error 副标题是动态消息 → 透传后端
  $("headline").textContent = s.headline[state.phase] || state.headline;
  $("subtitle").textContent =
    state.phase === "error" ? state.subtitle : s.subtitle[state.phase] || state.subtitle;

  // 更新横幅 (支持一键下载安装)
  const us = state.update_state;
  const updateBtn = $("btn-install-update");
  if (us && (us.state === "available" || us.state === "downloading")) {
    $("update-banner").hidden = false;
    $("update-banner-text").textContent = s.updateAvailable(us.version);
    const downloading = us.state === "downloading";
    updateBtn.disabled = downloading;
    updateBtn.textContent = downloading ? s.downloadingUpdate : s.updateNow;
  } else {
    $("update-banner").hidden = true;
  }

  // 一次性通知 → toast
  if (state.notice && state.notice !== lastNoticeSeen) {
    lastNoticeSeen = state.notice;
    showToast(state.notice);
  }
  if (!state.notice) lastNoticeSeen = null;

  // 页脚分区
  $("footer-unpaired").hidden = state.paired;
  $("footer-paired").hidden = !state.paired;
  if (!state.paired) {
    showDrawer = false;
    confirmUnpair = false;
    // 保留用户已展开的粘贴栏 (防止后台 8s service_online 状态推送误折输入框)
    $("zp-title").textContent = s.zeroParamTitle;
    $("zp-hint").textContent = s.zeroParamHint;
    $("paste-input").placeholder = s.pastePlaceholder;
    $("paste-submit").textContent = s.pairAction;
    $("lbl-paste").textContent = s.pasteButton;
    $("lbl-import").textContent = s.importButton;
    $("paste-row").hidden = !showPasteField;
  } else {
    showPasteField = false;
    renderPairedFooter(s);
    if (showDrawer) renderDrawer(s);
  }
  $("drop-hint").textContent = s.dropHint;
  $("drawer").hidden = !(showDrawer && state.paired);
  $("orb-wrap").setAttribute("aria-label", s.orbAria);
}

function renderPairedFooter(s) {
  const connected = state.phase === "connected" || state.phase === "reconnecting";
  $("connected-capsule").hidden = !connected;
  $("standby-pill").hidden = connected;
  if (connected) {
    const rawNode = (telemetry && telemetry.active_node) || "";
    const displayNode =
      !rawNode ? "—" : rawNode === "自动优选" ? s.autoNode : rawNode;
    $("active-node").textContent = displayNode;
    $("btn-reprobe").title = s.reprobeTip;
    renderTelemetryNumbers();
  } else {
    $("standby-routing").textContent = s.routingTitle[state.routing_mode] || state.routing_mode;
    $("standby-takeover").textContent = s.takeoverTitle[state.takeover_mode] || state.takeover_mode;
    $("standby-badge").textContent = s.standbyBadge;
  }
}

function renderTelemetryNumbers() {
  const tel = telemetry;
  const pill = $("latency-pill");
  if (tel && tel.latency_ms != null) {
    pill.hidden = false;
    pill.textContent = `${tel.latency_ms} ms`;
    pill.className = `latency-pill ${latencyClass(tel.latency_ms)}`;
  } else {
    pill.hidden = true;
  }
  $("uptime").textContent = fmtDuration(tel ? tel.connected_secs : null);
  $("speed-down").textContent = fmtSpeed(tel ? tel.down_rate : 0);
  $("speed-up").textContent = fmtSpeed(tel ? tel.up_rate : 0);
  drawSparkline(tel ? tel.rate_history : null);
}

// 抽屉档位 (wire 值 = 后端 StateView; cmd 值 = set_*_mode 命令入参)。
const ROUTING_MODES = ["smart", "precision", "global"];
const TAKEOVER_MODES = [
  { wire: "system-proxy", cmd: "smartProxy" },
  { wire: "tun", cmd: "enhancedTun" },
];

function renderDrawer(s) {
  $("label-routing").textContent = s.routingSection;
  $("label-takeover").textContent = s.takeoverSection;

  const segR = $("seg-routing");
  segR.innerHTML = "";
  for (const m of ROUTING_MODES) {
    const b = document.createElement("button");
    b.className = "seg-btn" + (state.routing_mode === m ? " selected" : "");
    b.textContent = s.routingTitle[m] || m;
    b.addEventListener("click", () => invokeCmd("set_routing_mode", { mode: m }));
    segR.appendChild(b);
  }

  const segT = $("seg-takeover");
  segT.innerHTML = "";
  for (const item of TAKEOVER_MODES) {
    const b = document.createElement("button");
    b.className = "seg-btn" + (state.takeover_mode === item.wire ? " selected" : "");
    const title = document.createElement("span");
    // 审查 MIN-3: i18n takeoverTitle/takeoverHint 键已统一为 wire 值。
    title.textContent = s.takeoverTitle[item.wire] || item.wire;
    const hint = document.createElement("span");
    hint.className = "seg-hint";
    // 服务化: TUN 档位依赖常驻服务 (state.service_online) —— 在线即点即切
    // (SYSTEM 服务起内核, TUN 免弹窗); 离线禁用并明示原因与修复路径。
    if (item.wire === "tun") {
      b.disabled = !state.service_online;
      hint.textContent = state.service_online
        ? s.takeoverHint[item.wire] || ""
        : s.tunNeedsService;
    } else {
      hint.textContent = s.takeoverHint[item.wire] || "";
    }
    b.appendChild(title);
    b.appendChild(hint);
    b.addEventListener("click", () => invokeCmd("set_takeover_mode", { mode: item.cmd }));
    segT.appendChild(b);
  }

  $("lbl-sync").textContent = s.syncConfig;
  $("lbl-open-panel").textContent = s.openPanel;
  const us = state.update_state;
  const checking = !!(us && (us.state === "checking" || us.state === "downloading"));
  $("lbl-version").textContent =
    us && us.state === "downloading"
      ? s.downloadingUpdate
      : checking
        ? s.checkingUpdate
        : `v${state.app_version}`;
  $("btn-check-update").disabled = checking;
  $("btn-check-update").title = s.checkUpdate;

  const autoBtn = $("btn-autostart");
  if (autoBtn) {
    $("lbl-autostart").textContent = s.autostart;
    autoBtn.title = s.autostartTip;
    autoBtn.classList.toggle("active-pill", !!state.autostart);
    autoBtn.setAttribute("aria-pressed", state.autostart ? "true" : "false");
  }
  const logsBtn = $("btn-logs");
  if (logsBtn) {
    $("lbl-logs").textContent = s.logs;
    logsBtn.title = s.logsTip;
  }

  const ub = $("btn-unbind");
  ub.textContent = confirmUnpair ? s.confirmUnbind : s.unbind;
  ub.className = "text-btn" + (confirmUnpair ? " confirm" : "");
}

// ─────────────────────────────────────────────── toast

let toastTimer = null;
function showToast(message) {
  const toast = $("toast");
  toast.innerHTML = "";
  const cap = document.createElement("div");
  cap.className = "toast-capsule";
  cap.textContent = message;
  toast.appendChild(cap);
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(async () => {
    toast.hidden = true;
    try {
      await invoke("clear_notice");
    } catch (_) {
      /* 吞掉 */
    }
  }, 4200);
}

// ─────────────────────────────────────────────── 命令调用

async function invokeCmd(name, args) {
  try {
    const out = await invoke(name, args);
    if (out && typeof out === "object" && "phase" in out) {
      state = out;
      renderState();
    }
    return out;
  } catch (err) {
    showToast(String(err));
    return null;
  }
}

// ─────────────────────────────────────────────── 交互

function handlePrimaryOrbTap() {
  if (!state) return;
  if (state.phase === "unpaired") {
    tryQuickClipboardPairOrRevealField();
  } else {
    invokeCmd("toggle_connection");
  }
}

// 对齐 Mac tryQuickClipboardPairOrRevealField: 剪贴板里有可识别配对信息 → 直接配对;
// 否则露出粘贴栏 (W1 无剪贴板插件, 走 web clipboard API, 失败即露栏)。
function looksLikePairTicket(text) {
  return /^ZPM1~/i.test(text) || /^zeroproxy:\/\//i.test(text) || text.startsWith("{");
}

async function tryQuickClipboardPairOrRevealField() {
  let clip = "";
  try {
    clip = ((await navigator.clipboard.readText()) || "").trim();
  } catch (_) {
    clip = "";
  }
  if (clip && looksLikePairTicket(clip)) {
    const out = await invokeCmd("pair_from_text", { text: clip });
    if (out) {
      showPasteField = false;
      $("paste-input").value = "";
      renderState();
      return;
    }
    $("paste-input").value = clip; // 配对失败 → 预填让用户检查
  }
  showPasteField = true;
  $("paste-row").hidden = false;
  $("paste-input").focus();
}

async function submitPaste() {
  const v = $("paste-input").value.trim();
  if (!v) return;
  const out = await invokeCmd("pair_from_text", { text: v });
  if (out) {
    $("paste-input").value = "";
    showPasteField = false;
    renderState();
  }
}

function toggleDrawer() {
  if (!state || !state.paired) return;
  confirmUnpair = false;
  showDrawer = !showDrawer;
  renderState();
}

async function toggleTheme() {
  if (!state) return;
  const next = state.theme === "dark" ? "light" : "dark";
  runThemeSweep(next);
  await invokeCmd("set_theme", { theme: next });
}

async function toggleLang() {
  if (!state) return;
  const next = state.lang === "zh" ? "en" : "zh";
  const stage = $("stage");
  stage.classList.add("lang-dip");
  setTimeout(async () => {
    await invokeCmd("set_lang", { lang: next });
    stage.classList.remove("lang-dip");
  }, 170);
}

function hideWindow() {
  if (TAURI && TAURI.window && TAURI.window.getCurrentWindow) {
    TAURI.window.getCurrentWindow().hide();
  }
}

// 主题切换径向扫光 (对齐 Mac ZPThemeSweepOverlay 0.82s)。
function runThemeSweep(targetTheme) {
  const el = $("theme-sweep");
  const base = targetTheme === "dark" ? "#07080c" : "#eef2f9";
  const glow = targetTheme === "dark" ? "rgba(10,132,255,0.28)" : "rgba(0,122,255,0.20)";
  el.style.background = `radial-gradient(circle at 50% 42%, ${glow}, ${base} 58%)`;
  el.classList.remove("sweeping");
  void el.offsetWidth; // 强制 reflow 重启动画
  el.classList.add("sweeping");
  setTimeout(() => el.classList.remove("sweeping"), 900);
}

async function pairFromPath(path) {
  const out = await invokeCmd("pair_from_path", { path });
  if (out) renderState();
}

function bindInteractions() {
  $("btn-theme").addEventListener("click", toggleTheme);
  $("btn-lang").addEventListener("click", toggleLang);
  $("btn-prefs").addEventListener("click", toggleDrawer);
  $("btn-hide").addEventListener("click", hideWindow);

  $("btn-paste").addEventListener("click", tryQuickClipboardPairOrRevealField);
  $("btn-import").addEventListener("click", () => invokeCmd("import_zpconnect"));
  $("paste-submit").addEventListener("click", submitPaste);
  $("paste-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") submitPaste();
  });

  $("btn-reprobe").addEventListener("click", () => invokeCmd("reprobe_now"));
  $("btn-sync").addEventListener("click", () => invokeCmd("sync_now"));
  $("btn-open-panel").addEventListener("click", () => invokeCmd("open_panel"));
  $("btn-check-update").addEventListener("click", () => invokeCmd("check_for_updates"));
  $("btn-install-update").addEventListener("click", () => invokeCmd("install_update"));
  $("btn-autostart").addEventListener("click", () => {
    if (!state) return;
    invokeCmd("set_autostart", { enabled: !state.autostart });
  });
  $("btn-logs").addEventListener("click", () => invokeCmd("open_log_dir"));

  $("btn-unbind").addEventListener("click", async () => {
    if (!confirmUnpair) {
      confirmUnpair = true;
      renderState();
      return;
    }
    confirmUnpair = false;
    showDrawer = false;
    await invokeCmd("unpair");
  });

  // 键盘快捷键 (对齐 Mac keyboardShortcuts): Space 开关 / Ctrl+T 主题 /
  // Ctrl+, 偏好抽屉 / Ctrl+W 隐藏。输入框聚焦时 Space 不触发开关。
  window.addEventListener("keydown", (ev) => {
    const tag = (ev.target && ev.target.tagName) || "";
    const editing = tag === "INPUT" || tag === "TEXTAREA";
    if (ev.key === " " && !editing) {
      ev.preventDefault();
      handlePrimaryOrbTap();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && (ev.key === "t" || ev.key === "T")) {
      ev.preventDefault();
      toggleTheme();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && ev.key === ",") {
      ev.preventDefault();
      toggleDrawer();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && (ev.key === "w" || ev.key === "W")) {
      ev.preventDefault();
      hideWindow();
    }
  });

  // 拖放 .zpconnect (Tauri 内部把 DragDrop 转成 tauri://drag-* JS 事件并放行文件 scope)。
  if (listen) {
    let lastDragOver = 0;
    const hideDropOverlay = () => {
      $("drop-overlay").hidden = true;
    };
    listen("tauri://drag-enter", () => {
      lastDragOver = Date.now();
      $("drop-overlay").hidden = false;
    });
    // drag-over 在拖拽悬停窗口期间持续触发 → 刷新静默计时 + 保活遮罩
    // (遮罩被心跳误收后, 下一个 drag-over 立刻把它放回来)。
    listen("tauri://drag-over", () => {
      lastDragOver = Date.now();
      $("drop-overlay").hidden = false;
    });
    listen("tauri://drag-leave", hideDropOverlay);
    listen("tauri://drag-drop", (ev) => {
      hideDropOverlay();
      const paths = ev.payload && ev.payload.paths;
      if (paths && paths.length) pairFromPath(paths[0]);
    });
    // WebView2 (Windows) 的 drag-leave 不保证送达: 拖出窗口外松手、Esc 取消、
    // 拖拽中窗口失焦, 都可能让遮罩留在屏上 (2026-12-26 真机反馈: 卡死)。
    // 心跳兜底: 遮罩在场且 drag-over 静默超过 800ms → 视为拖拽结束, 收幕。
    // WKWebView (macOS 复用本 UI 时) drag-leave 可靠, 心跳对其无害。
    setInterval(() => {
      if ($("drop-overlay").hidden === false && Date.now() - lastDragOver > 800) {
        hideDropOverlay();
      }
    }, 300);
    window.addEventListener("blur", hideDropOverlay);
    window.addEventListener("pointerdown", hideDropOverlay);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) hideDropOverlay();
    });
    // Esc 取消拖拽 → 即时收幕 (不等 800ms 看门狗): WebView2 拖拽态下
    // drag-leave/drop 都不保证送达, Esc 是用户最直接的退路 (2026-12-26 春丽真机反馈)。
    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") hideDropOverlay();
    });
  }
}

// ─────────────────────────────────────────────── 事件接入

function bindEvents() {
  if (!listen) return;

  listen("zp://state", (ev) => {
    state = ev.payload;
    renderState();
  });

  listen("zp://telemetry", (ev) => {
    telemetry = ev.payload;
    orb.activity = activityLevelOf(telemetry);
    // 涟漪世代号变化 → 放双环冲击波 (连接落位 / 断开落位时后端 +1)。
    if (telemetry && telemetry.ripple_gen != null && telemetry.ripple_gen !== lastRippleGen) {
      lastRippleGen = telemetry.ripple_gen;
      orb.rippleStart = performance.now() / 1000;
    }
    if (telemetry && telemetry.connected_secs != null) {
      uptimeBaseMs = Date.now() - telemetry.connected_secs * 1000;
    }
    if (state && (state.phase === "connected" || state.phase === "reconnecting")) {
      renderTelemetryNumbers();
    }
  });
}

// 连接时长每秒 tick (对齐 Mac TimelineView(.periodic by: 1.0))。
function startUptimeTicker() {
  setInterval(() => {
    if (
      state &&
      (state.phase === "connected" || state.phase === "reconnecting") &&
      uptimeBaseMs != null
    ) {
      $("uptime").textContent = fmtDuration((Date.now() - uptimeBaseMs) / 1000);
    }
  }, 1000);
}

// ─────────────────────────────────────────────── 启动

async function boot() {
  setupOrb();
  bindInteractions();
  bindEvents();
  startUptimeTicker();
  try {
    state = await invoke("get_state");
    telemetry = await invoke("get_telemetry");
    if (telemetry && telemetry.ripple_gen != null) lastRippleGen = telemetry.ripple_gen;
    if (telemetry && telemetry.connected_secs != null) {
      uptimeBaseMs = Date.now() - telemetry.connected_secs * 1000;
    }
    renderState();
  } catch (err) {
    $("headline").textContent = String(err);
  }
}

window.addEventListener("DOMContentLoaded", boot);