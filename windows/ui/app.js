// ZeroProxy Windows 前端 —— 主窗口逻辑。
// 后端通过 zp://state / zp://telemetry 推送快照，前端负责渲染与命令触发。
"use strict";

const TAURI = window.__TAURI__ || null;
const invoke = TAURI ? TAURI.core.invoke : async () => null;
const listen = TAURI && TAURI.event && TAURI.event.listen;

const $ = (id) => document.getElementById(id);

// ─────────────────────────────────────────────── 前端状态

let state = null;
let telemetry = null;
let lastRippleGen = -1;
let lastNoticeSeen = null;
let showDrawer = false;
let showPasteField = false;
let confirmUnpair = false;
let uptimeBaseMs = null;

const t = () => stringsFor(state ? state.lang : "zh");

// ─────────────────────────────────────────────── 画布调色常量

const PAL = {
  dark: {
    ink: [248, 250, 252],
    accent: [59, 130, 246],
    accent2: [99, 102, 241],
    teal: [45, 212, 191],
    ok: [52, 211, 153],
    warn: [245, 158, 11],
    err: [251, 113, 133],
    white: [255, 255, 255],
    border: [255, 255, 255],
  },
  light: {
    ink: [15, 23, 42],
    accent: [37, 99, 235],
    accent2: [79, 70, 229],
    teal: [13, 148, 136],
    ok: [21, 128, 61],
    warn: [180, 83, 9],
    err: [190, 18, 60],
    white: [255, 255, 255],
    border: [15, 23, 42],
  },
};

function orbSpecFor(phase, dark) {
  const P = PAL[dark ? "dark" : "light"];
  switch (phase) {
    case "connected":
      return dark
        ? {
            primary: [52, 211, 153],
            secondary: [45, 212, 191],
            accent: [59, 130, 246],
            coreTop: [16, 94, 74, 0.9],
            coreMid: [11, 49, 58, 0.94],
            coreEdge: [8, 24, 34, 0.97],
          }
        : {
            primary: [21, 128, 61],
            secondary: [13, 148, 136],
            accent: [37, 99, 235],
            coreTop: [46, 204, 148, 0.92],
            coreMid: [18, 152, 132, 0.92],
            coreEdge: [12, 92, 106, 0.95],
          };
    case "connecting":
    case "pairing":
    case "disconnecting":
      return dark
        ? {
            primary: [59, 130, 246],
            secondary: [99, 102, 241],
            accent: [56, 189, 248],
            coreTop: [28, 66, 128, 0.9],
            coreMid: [18, 36, 76, 0.94],
            coreEdge: [10, 18, 42, 0.97],
          }
        : {
            primary: [37, 99, 235],
            secondary: [79, 70, 229],
            accent: [56, 189, 248],
            coreTop: [72, 160, 255, 0.92],
            coreMid: [37, 108, 235, 0.92],
            coreEdge: [55, 58, 180, 0.95],
          };
    case "reconnecting":
      return {
        primary: P.warn,
        secondary: P.teal,
        accent: [255, 219, 117],
        coreTop: [224, 146, 36, dark ? 0.62 : 0.88],
        coreMid: [130, 74, 24, 0.92],
        coreEdge: [58, 34, 18, 0.96],
      };
    case "error":
      return {
        primary: P.err,
        secondary: P.warn,
        accent: [255, 133, 158],
        coreTop: [212, 54, 82, dark ? 0.58 : 0.88],
        coreMid: [115, 26, 44, 0.93],
        coreEdge: [54, 14, 24, 0.96],
      };
    default:
      return dark
        ? {
            primary: [59, 130, 246],
            secondary: [99, 102, 241],
            accent: [56, 189, 248],
            coreTop: [40, 48, 72, 0.88],
            coreMid: [24, 30, 46, 0.93],
            coreEdge: [14, 17, 30, 0.97],
          }
        : {
            primary: [37, 99, 235],
            secondary: [79, 70, 229],
            accent: [45, 212, 191],
            coreTop: [255, 255, 255, 0.97],
            coreMid: [232, 240, 252, 0.92],
            coreEdge: [208, 222, 244, 0.94],
          };
  }
}

function rgba(c, aMul) {
  const a = (c.length > 3 ? c[3] : 1) * (aMul == null ? 1 : aMul);
  return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
}

// ─────────────────────────────────────────────── 中央液态开关渲染 (紧凑 144px, 去 60 刻度装饰环)

const CANVAS = 144;
const ORB_D = 100;

const orb = {
  ctx: null,
  phase: "unpaired",
  activity: 0,
  hovering: false,
  hoverPoint: { x: 0.5, y: 0.3 },
  rippleStart: null,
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
    phase === "pairing" ||
    phase === "connecting" ||
    phase === "disconnecting" ||
    phase === "reconnecting";
  const activity = orb.activity;
  const spec = orbSpecFor(phase, dark);

  // 仅在活跃流量或 busy 时明显呼吸；空载保持沉稳克制
  const energy =
    phase === "connected"
      ? 0.48 + activity * 0.45
      : isBusy
        ? 0.85
        : phase === "error"
          ? 0.45
          : orb.hovering
            ? 0.32
            : 0.16;

  const breathe =
    isBusy || (phase === "connected" && activity > 0.02)
      ? Math.sin(tSec * (isBusy ? 3.4 : 1.4)) * 0.5 + 0.5
      : 0.35;

  const cx = CANVAS / 2;
  const cy = CANVAS / 2;
  const R = ORB_D / 2;

  // 1. 状态切换冲击波 (仅连接/断开落位触发)
  if (orb.rippleStart !== null) {
    const elapsed = tSec - orb.rippleStart;
    for (let idx = 0; idx < 2; idx++) {
      const local = elapsed - idx * 0.14;
      if (local >= 0 && local < 1.15) {
        const p = local / 1.15;
        const eased = 1 - Math.pow(1 - p, 3);
        const waveR = R + 5 + eased * 22;
        const alpha = (1 - p) * (idx === 0 ? 0.58 : 0.32);
        ctx.beginPath();
        ctx.arc(cx, cy, waveR, 0, Math.PI * 2);
        ctx.strokeStyle = rgba(idx === 0 ? spec.primary : spec.secondary, alpha);
        ctx.lineWidth = Math.max(0.8, (idx === 0 ? 2.4 : 1.4) * (1 - p));
        ctx.stroke();
      }
    }
    if (elapsed > 1.32) orb.rippleStart = null;
  }

  // 2. 柔和背景光晕
  const haloR = R * (1.36 + breathe * 0.07 * energy + (orb.hovering ? 0.05 : 0));
  const haloMul = dark ? 0.95 : 0.7;
  const hg = ctx.createRadialGradient(cx, cy, R * 0.32, cx, cy, haloR);
  hg.addColorStop(0.25, rgba(spec.primary, 0.3 * energy * haloMul));
  hg.addColorStop(0.65, rgba(spec.secondary, 0.14 * energy * haloMul));
  hg.addColorStop(1, "rgba(0,0,0,0)");
  ctx.beginPath();
  ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
  ctx.fillStyle = hg;
  ctx.fill();

  // 3. 数据驱动外环 (静息为细实环；有实时流量时按吞吐比例点亮进度弧；busy 为扫光弧)
  const ringR = R + 6;
  ctx.beginPath();
  ctx.arc(cx, cy, ringR, 0, Math.PI * 2);
  ctx.strokeStyle = isActive
    ? rgba(spec.primary, dark ? 0.28 : 0.22)
    : rgba(P.border, orb.hovering ? 0.28 : 0.14);
  ctx.lineWidth = 1.4;
  ctx.stroke();

  if (isBusy) {
    const start = tSec * 3.1;
    const end = start + Math.PI * 0.68;
    const lg = ctx.createLinearGradient(cx - ringR, cy, cx + ringR, cy);
    lg.addColorStop(0, rgba(spec.primary, 0.08));
    lg.addColorStop(0.65, rgba(spec.primary, 0.95));
    lg.addColorStop(1, "rgba(255,255,255,0.92)");
    ctx.beginPath();
    ctx.arc(cx, cy, ringR, start, end);
    ctx.strokeStyle = lg;
    ctx.lineWidth = 2.4;
    ctx.lineCap = "round";
    ctx.stroke();
    ctx.lineCap = "butt";
  } else if (phase === "connected" && activity > 0.01) {
    const span = Math.max(0.22, activity) * Math.PI * 2;
    ctx.beginPath();
    ctx.arc(cx, cy, ringR, -Math.PI / 2, -Math.PI / 2 + span);
    ctx.strokeStyle = rgba(spec.primary, 0.85);
    ctx.lineWidth = 2.2;
    ctx.lineCap = "round";
    ctx.stroke();
    ctx.lineCap = "butt";
  }

  // 4. 球体投影
  ctx.save();
  ctx.shadowColor = dark
    ? "rgba(0,0,0,0.52)"
    : isActive
      ? rgba(spec.primary, 0.25)
      : "rgba(15,23,42,0.16)";
  ctx.shadowBlur = 14;
  ctx.shadowOffsetY = 8;
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.fillStyle = dark ? "rgba(0,0,0,0.32)" : "rgba(255,255,255,0.6)";
  ctx.fill();
  ctx.restore();

  // 5. 球体玻璃质感
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.clip();

  const bg = ctx.createRadialGradient(
    cx - R * 0.2,
    cy - R * 0.24,
    3,
    cx - R * 0.2,
    cy - R * 0.24,
    R * 1.18
  );
  bg.addColorStop(0, rgba(spec.coreTop));
  bg.addColorStop(0.58, rgba(spec.coreMid));
  bg.addColorStop(1, rgba(spec.coreEdge));
  ctx.beginPath();
  ctx.arc(cx, cy, R + 1, 0, Math.PI * 2);
  ctx.fillStyle = bg;
  ctx.fill();

  // 内部柔和流光 (仅在活跃或悬停时轻幅位移)
  const motionRate = isBusy ? 1.6 : phase === "connected" && activity > 0.02 ? 0.65 : 0;
  for (let i = 0; i < 2; i++) {
    const angle = tSec * motionRate * (i === 0 ? 1 : -0.8) + i * Math.PI;
    const orbitR = R * 0.28;
    const bx = cx + Math.cos(angle) * orbitR + (orb.hoverPoint.x - 0.5) * 12;
    const by = cy + Math.sin(angle) * orbitR + (orb.hoverPoint.y - 0.5) * 12;
    const br = R * 0.68;
    const blobColor = i === 0 ? spec.primary : spec.secondary;
    const blobOpacity = isActive || isBusy ? (dark ? 0.36 : 0.28) : dark ? 0.18 : 0.14;
    const bg2 = ctx.createRadialGradient(bx, by, 2, bx, by, br);
    bg2.addColorStop(0, rgba(blobColor, blobOpacity));
    bg2.addColorStop(1, rgba(blobColor, 0));
    ctx.beginPath();
    ctx.arc(bx, by, br, 0, Math.PI * 2);
    ctx.fillStyle = bg2;
    ctx.fill();
  }

  // 上缘玻璃弯月高光
  const capY = cy - R * 0.9;
  const capH = R * 0.72;
  const mg = ctx.createLinearGradient(cx, capY, cx, capY + capH);
  mg.addColorStop(0, `rgba(255,255,255,${dark ? 0.34 : 0.72})`);
  mg.addColorStop(1, "rgba(255,255,255,0.01)");
  ctx.beginPath();
  ctx.ellipse(cx, capY + capH / 2, R * 0.72, capH / 2, 0, 0, Math.PI * 2);
  ctx.fillStyle = mg;
  ctx.fill();

  ctx.restore();

  // 6. 锐利玻璃边缘
  const bev = ctx.createLinearGradient(cx - R * 0.5, cy - R, cx + R * 0.5, cy + R);
  bev.addColorStop(0, `rgba(255,255,255,${dark ? 0.65 : 0.95})`);
  bev.addColorStop(0.5, rgba(spec.primary, isActive ? 0.55 : 0.28));
  bev.addColorStop(1, `rgba(255,255,255,${dark ? 0.25 : 0.58})`);
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.strokeStyle = bev;
  ctx.lineWidth = 1.3;
  ctx.stroke();

  // 7. 中央徽记
  drawEmblem(ctx, tSec, cx, cy, spec, P, dark, isActive || isBusy, isBusy, phase);
}

function drawEmblem(ctx, tSec, cx, cy, spec, P, dark, activeGlow, isBusy, phase) {
  const useDarkInk = !dark && !activeGlow;

  ctx.beginPath();
  ctx.arc(cx, cy, 24, 0, Math.PI * 2);
  ctx.fillStyle = useDarkInk
    ? "rgba(255,255,255,0.62)"
    : `rgba(255,255,255,${activeGlow ? 0.14 : 0.07})`;
  ctx.fill();
  ctx.strokeStyle = useDarkInk
    ? rgba(P.border, 0.35)
    : `rgba(255,255,255,${activeGlow ? 0.36 : 0.18})`;
  ctx.lineWidth = 0.85;
  ctx.stroke();

  ctx.save();
  ctx.translate(cx, cy);
  if (isBusy) ctx.rotate((((tSec * 72) % 360) * Math.PI) / 180);
  ctx.shadowColor = rgba(spec.primary, activeGlow ? 0.6 : 0.14);
  ctx.shadowBlur = activeGlow ? 8 : 3;
  const grad = ctx.createLinearGradient(0, -11, 0, 11);
  if (useDarkInk) {
    grad.addColorStop(0, rgba(P.accent));
    grad.addColorStop(1, rgba(P.accent2));
  } else {
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(1, "rgba(255,255,255,0.84)");
  }
  ctx.strokeStyle = grad;
  ctx.fillStyle = grad;
  ctx.lineWidth = 1.8;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  drawGlyph(ctx, phase);
  ctx.restore();
}

function drawGlyph(ctx, phase) {
  if (phase === "unpaired") {
    ctx.save();
    ctx.rotate(-Math.PI / 4);
    ctx.beginPath();
    ctx.ellipse(-4.5, 0, 6, 3.6, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(4.5, 0, 6, 3.6, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
    return;
  }
  if (
    phase === "pairing" ||
    phase === "connecting" ||
    phase === "reconnecting" ||
    phase === "disconnecting"
  ) {
    const r = 10;
    const c = 2.0;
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
  // power glyph
  ctx.beginPath();
  ctx.arc(0, 1.4, 7.8, -Math.PI / 2 + 0.66, -Math.PI / 2 - 0.66 + Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(0, -10.2);
  ctx.lineTo(0, -2.0);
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
    (orb.phase === "connected" && orb.activity > 0.02) ||
    orb.phase === "connecting" ||
    orb.phase === "pairing" ||
    orb.phase === "disconnecting" ||
    orb.phase === "reconnecting";
  if (activeAnim || now - lastOrbDrawMs >= 100) {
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
    if (ev.key === "Enter" && !ev.repeat) handlePrimaryOrbTap();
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

// ─────────────────────────────────────────────── 火花线 (带真实峰值刻度)

function drawSparkline(values) {
  const cv = $("sparkline");
  const scaleEl = $("sparkline-scale");
  if (!cv) return;
  const s = t();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = cv.clientWidth || 160;
  const h = 28;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const arr = Array.isArray(values) && values.length >= 2 ? values : [];
  const rawPeak = arr.length ? Math.max.apply(null, arr) : 0;

  if (scaleEl) {
    scaleEl.textContent = rawPeak > 0 ? `${s.peakPrefix} ${fmtSpeed(rawPeak)}` : s.noTraffic;
  }

  const dark = !state || state.theme !== "light";
  const P = PAL[dark ? "dark" : "light"];

  // 无流量时画克制的虚线底基线，不伪造波动
  if (rawPeak <= 0) {
    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(0, h - 4);
    ctx.lineTo(w, h - 4);
    ctx.strokeStyle = rgba(P.border, 0.22);
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.restore();
    return;
  }

  const peak = Math.max(rawPeak, 4096);
  const pts = arr.map((v, i) => {
    const x = (i / (arr.length - 1)) * w;
    const norm = Math.min(1, Math.max(0, v / peak));
    return { x, y: h - Math.max(2.5, norm * (h - 5)) };
  });

  // 曲线下方柔光面积填充
  ctx.beginPath();
  ctx.moveTo(pts[0].x, h);
  ctx.lineTo(pts[0].x, pts[0].y);
  for (let i = 1; i < pts.length; i++) {
    const prev = pts[i - 1];
    const curr = pts[i];
    ctx.quadraticCurveTo(prev.x, prev.y, (prev.x + curr.x) / 2, (prev.y + curr.y) / 2);
  }
  ctx.lineTo(pts[pts.length - 1].x, pts[pts.length - 1].y);
  ctx.lineTo(pts[pts.length - 1].x, h);
  ctx.closePath();
  const fillGrad = ctx.createLinearGradient(0, 0, 0, h);
  fillGrad.addColorStop(0, rgba(P.teal, dark ? 0.28 : 0.2));
  fillGrad.addColorStop(1, rgba(P.accent, 0.02));
  ctx.fillStyle = fillGrad;
  ctx.fill();

  // 折线描边
  ctx.beginPath();
  ctx.moveTo(pts[0].x, pts[0].y);
  for (let i = 1; i < pts.length; i++) {
    const prev = pts[i - 1];
    const curr = pts[i];
    ctx.quadraticCurveTo(prev.x, prev.y, (prev.x + curr.x) / 2, (prev.y + curr.y) / 2);
  }
  ctx.lineTo(pts[pts.length - 1].x, pts[pts.length - 1].y);
  const strokeGrad = ctx.createLinearGradient(0, 0, w, 0);
  strokeGrad.addColorStop(0, rgba(P.accent));
  strokeGrad.addColorStop(1, rgba(P.teal));
  ctx.strokeStyle = strokeGrad;
  ctx.lineWidth = 1.75;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.stroke();
}

// ─────────────────────────────────────────────── 格式化与人话映射

function fmtSpeed(bytesPerSec) {
  const v = Math.max(0, bytesPerSec || 0);
  if (v < 1024) return `${Math.round(v)} B/s`;
  if (v < 1048576) return `${(v / 1024).toFixed(1)} KB/s`;
  if (v < 1073741824) return `${(v / 1048576).toFixed(1)} MB/s`;
  return `${(v / 1073741824).toFixed(2)} GB/s`;
}

function fmtDuration(secs) {
  const s = t();
  if (secs == null) return `${s.uptimePrefix} 00:00`;
  const sec = Math.max(0, Math.floor(secs));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const rem = sec % 60;
  const p = (n) => String(n).padStart(2, "0");
  const clock = h > 0 ? `${h}:${p(m)}:${p(rem)}` : `${p(m)}:${p(rem)}`;
  return `${s.uptimePrefix} ${clock}`;
}

function fmtSyncAgo(tsSecs, s) {
  if (!tsSecs) return s.syncedReady;
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - tsSecs);
  if (diff < 60) return s.syncedJustNow;
  if (diff < 3600) return s.syncedMinutesAgo(Math.floor(diff / 60));
  return s.syncedHoursAgo(Math.floor(diff / 3600));
}

function latencyClass(ms) {
  if (ms < 120) return "ok";
  if (ms < 260) return "warn";
  return "err";
}

function activityLevelOf(tel) {
  if (!tel) return 0;
  const mbps = ((tel.up_rate || 0) + (tel.down_rate || 0)) / 1048576;
  if (mbps <= 0.005) return 0;
  return Math.min(1, Math.log10(1 + mbps * 9) / 1.8);
}

/**
 * 将底层节点名（如 `ZeroProxy VLESS-Reality` / `HK-Hysteria2`）转为面向普通用户的人话主标签，
 * 并把协议标识拆到次级标签。
 */
function formatNodeDisplay(rawNode, domain, s) {
  if (!rawNode) return { label: "—", proto: "" };
  if (rawNode === "自动优选") return { label: s.autoNode, proto: "" };

  let proto = "";
  const protoPatterns = [
    [/链式/i, "链式中转"],
    [/vless[\s-]*reality/i, "VLESS Reality"],
    [/hysteria[\s-]*2|\bhy2\b/i, "Hysteria 2"],
    [/\btuic\b/i, "TUIC"],
    [/\bvless\b/i, "VLESS"],
    [/\bvmess\b/i, "VMess"],
    [/\btrojan\b/i, "Trojan"],
    [/shadowsocks|\bss\b/i, "Shadowsocks"],
  ];
  let cleaned = rawNode.replace(/^ZeroProxy\s+/i, "").trim();
  for (const [re, name] of protoPatterns) {
    if (re.test(cleaned)) {
      proto = name;
      cleaned = cleaned.replace(re, "").replace(/^[\s\-·_|]+|[\s\-·_|]+$/g, "").trim();
      break;
    }
  }

  // 若剩余节点名已有可读地名或自定义名则优先保留，否则由节点名/域名推断地区人话
  const combined = `${rawNode} ${domain || ""}`;
  const regionMap = [
    [/\b(us|usa)\b|美国|洛杉矶|硅谷|西雅图|纽约/i, "us"],
    [/\b(hk|hkg)\b|香港/i, "hk"],
    [/\b(jp|jpn|tokyo|osaka)\b|日本|东京|大阪/i, "jp"],
    [/\b(sg|sgp|sin)\b|新加坡|狮城/i, "sg"],
    [/\b(tw|twn|taipei)\b|台湾|台北/i, "tw"],
    [/\b(kr|kor|seoul)\b|韩国|首尔/i, "kr"],
    [/\b(uk|gb|lon)\b|英国|伦敦/i, "uk"],
    [/\b(de|fra)\b|德国|法兰克福/i, "de"],
    [/\b(fr|par)\b|法国|巴黎/i, "fr"],
    [/\b(ca|tor|van)\b|加拿大/i, "ca"],
    [/\b(au|syd)\b|澳大利亚|澳洲/i, "au"],
    [/\b(nl|ams)\b|荷兰|阿姆斯特丹/i, "nl"],
  ];
  let inferredRegion = "";
  for (const [re, code] of regionMap) {
    if (re.test(combined)) {
      inferredRegion = s.regions[code] || "";
      break;
    }
  }

  if (cleaned && cleaned.length >= 2 && !/^[a-z0-9._-]+\.[a-z]{2,}$/i.test(cleaned)) {
    return { label: cleaned, proto };
  }
  return { label: inferredRegion || s.expressRoute, proto };
}

// ─────────────────────────────────────────────── 渲染

function renderState() {
  if (!state) return;
  const s = t();

  document.body.classList.toggle("dark", state.theme !== "light");
  document.body.classList.toggle("light", state.theme === "light");

  orb.phase = state.phase;
  orb.activity = activityLevelOf(telemetry);

  // 顶栏: 只展示品牌名 ZeroProxy（裸域名收纳进更多详情）
  $("brand-name").textContent = "ZeroProxy";
  $("btn-theme").title = state.theme === "dark" ? s.themeToLight : s.themeToDark;
  $("btn-lang").textContent = state.lang === "zh" ? "EN" : "中文";
  $("btn-lang").title = state.lang === "zh" ? s.langTipToEn : s.langTipToZh;

  const prefsBtn = $("btn-prefs");
  prefsBtn.hidden = !state.paired;
  $("lbl-prefs").textContent = s.prefsButton;
  prefsBtn.title = s.prefsTip;
  prefsBtn.classList.toggle("active", !!(showDrawer && state.paired));
  prefsBtn.setAttribute("aria-expanded", showDrawer && state.paired ? "true" : "false");

  // 主状态标题与真实状态副标题
  $("headline").textContent = s.headline[state.phase] || state.headline;
  if (state.phase === "error") {
    $("subtitle").textContent = state.subtitle;
  } else if (state.phase === "connected") {
    const rTitle = s.routingTitle[state.routing_mode] || state.routing_mode;
    const tTitle = s.takeoverTitle[state.takeover_mode] || state.takeover_mode;
    const syncText = fmtSyncAgo(state.last_sync_ts, s);
    $("subtitle").textContent = `${rTitle} · ${tTitle} · ${syncText}`;
  } else if (state.port_drain) {
    $("subtitle").textContent = s.subtitle.portDrain;
  } else {
    $("subtitle").textContent = s.subtitle[state.phase] || state.subtitle;
  }

  // 更新横幅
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
    renderTelemetryNumbers();
  } else {
    $("standby-routing").textContent = s.routingTitle[state.routing_mode] || state.routing_mode;
    $("standby-takeover").textContent = s.takeoverTitle[state.takeover_mode] || state.takeover_mode;
    $("standby-badge").textContent = s.standbyBadge;
  }
}

function renderTelemetryNumbers() {
  const s = t();
  const tel = telemetry;
  const rawNode = (tel && tel.active_node) || "";
  const parsed = formatNodeDisplay(rawNode, state ? state.domain : "", s);
  $("active-node").textContent = parsed.label;
  const protoEl = $("active-proto");
  if (parsed.proto) {
    protoEl.hidden = false;
    protoEl.textContent = parsed.proto;
  } else {
    protoEl.hidden = true;
  }
  $("btn-reprobe").title = rawNode ? `${s.reprobeTip} (${rawNode})` : s.reprobeTip;

  const pill = $("latency-pill");
  const fasterBtn = $("btn-faster-node");
  if (tel && tel.latency_ms != null) {
    pill.hidden = false;
    pill.textContent = `${tel.latency_ms} ms`;
    pill.className = `latency-pill ${latencyClass(tel.latency_ms)}`;
    const isHigh = tel.latency_ms >= 260;
    fasterBtn.hidden = !isHigh;
    $("lbl-faster-node").textContent = s.fasterNode;
  } else {
    pill.hidden = true;
    fasterBtn.hidden = true;
  }

  $("uptime").textContent = fmtDuration(tel ? tel.connected_secs : null);
  $("speed-down").textContent = fmtSpeed(tel ? tel.down_rate : 0);
  $("speed-up").textContent = fmtSpeed(tel ? tel.up_rate : 0);
  drawSparkline(tel ? tel.rate_history : null);
}

const ROUTING_MODES = ["smart", "precision", "global"];
const EXIT_MODES = ["follow", "entry", "smart", "landing"];
const TAKEOVER_MODES = [
  { wire: "system-proxy", cmd: "smartProxy" },
  { wire: "tun", cmd: "enhancedTun" },
];

function renderDrawer(s) {
  $("label-routing").textContent = s.routingSection;
  $("label-exit").textContent = s.exitSection;
  $("label-takeover").textContent = s.takeoverSection;

  const segR = $("seg-routing");
  segR.innerHTML = "";
  for (const m of ROUTING_MODES) {
    const selected = state.routing_mode === m;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "seg-btn" + (selected ? " selected" : "");
    b.setAttribute("aria-pressed", selected ? "true" : "false");

    const head = document.createElement("span");
    head.className = "seg-head";
    if (selected) {
      const ck = document.createElement("span");
      ck.className = "seg-check";
      ck.textContent = "✓";
      head.appendChild(ck);
    }
    const label = document.createElement("span");
    label.textContent = s.routingTitle[m] || m;
    head.appendChild(label);

    const hint = document.createElement("span");
    hint.className = "seg-hint";
    hint.textContent = s.routingHint[m] || "";

    b.appendChild(head);
    b.appendChild(hint);
    b.addEventListener("click", () => invokeCmd("set_routing_mode", { mode: m }));
    segR.appendChild(b);
  }

  const segE = $("seg-exit");
  if (segE) {
    segE.innerHTML = "";
    const currentExit = state.exit_mode || "follow";
    for (const m of EXIT_MODES) {
      const selected = currentExit === m || (m === "follow" && !state.exit_mode);
      const b = document.createElement("button");
      b.type = "button";
      b.className = "seg-btn" + (selected ? " selected" : "");
      b.setAttribute("aria-pressed", selected ? "true" : "false");
      const head = document.createElement("span");
      head.className = "seg-head";
      const label = document.createElement("span");
      label.textContent = (s.exitTitle && s.exitTitle[m]) || m;
      head.appendChild(label);
      const hint = document.createElement("span");
      hint.className = "seg-hint";
      hint.textContent = (s.exitHint && s.exitHint[m]) || "";
      b.appendChild(head);
      b.appendChild(hint);
      b.addEventListener("click", () => invokeCmd("set_exit_mode", { mode: m }));
      segE.appendChild(b);
    }
  }

  const segT = $("seg-takeover");
  segT.innerHTML = "";
  for (const item of TAKEOVER_MODES) {
    const selected = state.takeover_mode === item.wire;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "seg-btn" + (selected ? " selected" : "");
    b.setAttribute("aria-pressed", selected ? "true" : "false");

    const head = document.createElement("span");
    head.className = "seg-head";
    if (selected) {
      const ck = document.createElement("span");
      ck.className = "seg-check";
      ck.textContent = "✓";
      head.appendChild(ck);
    }
    const title = document.createElement("span");
    title.textContent = s.takeoverTitle[item.wire] || item.wire;
    head.appendChild(title);

    const hint = document.createElement("span");
    hint.className = "seg-hint";
    if (item.wire === "tun") {
      b.disabled = !state.service_online;
      hint.textContent = state.service_online
        ? s.takeoverHint[item.wire] || ""
        : s.tunOfflineHint;
    } else {
      hint.textContent = s.takeoverHint[item.wire] || "";
    }
    b.appendChild(head);
    b.appendChild(hint);
    b.addEventListener("click", () => invokeCmd("set_takeover_mode", { mode: item.cmd }));
    segT.appendChild(b);
  }

  // TUN 常驻服务未注册 → 独立友好卡片 + 一键修复按钮 + 失败原因
  const repairBox = $("tun-repair-box");
  if (!state.service_online) {
    repairBox.hidden = false;
    const repairing = !!state.service_repairing;
    repairBox.classList.toggle("repairing", repairing);
    $("tun-repair-title").textContent = repairing ? s.tunRepairingTitle : s.tunRepairTitle;
    $("tun-repair-desc").textContent = repairing ? s.tunRepairingDesc : s.tunRepairDesc;
    const repairBtn = $("btn-repair-service");
    repairBtn.disabled = repairing;
    repairBtn.textContent = repairing ? s.tunRepairingAction : s.tunRepairAction;

    const errEl = $("tun-repair-error");
    if (state.service_error && !repairing) {
      errEl.hidden = false;
      errEl.textContent = state.service_error;
    } else {
      errEl.hidden = true;
    }
  } else {
    repairBox.hidden = true;
  }

  $("drawer-reconnect-note").textContent = s.reconnectNote;

  // 开机自启真 Switch
  $("lbl-autostart").textContent = s.autostart;
  $("lbl-autostart-state").textContent = state.autostart ? s.autostartOn : s.autostartOff;
  const autoBtn = $("btn-autostart");
  autoBtn.setAttribute("aria-checked", state.autostart ? "true" : "false");
  autoBtn.title = s.autostartTip;

  // 版本信息（纯文本）+ 检查更新按钮解耦 + 内联结果
  $("lbl-version-title").textContent = s.versionTitle;
  $("lbl-version").textContent = `v${state.app_version}`;
  const us = state.update_state;
  const checking = !!(us && (us.state === "checking" || us.state === "downloading"));
  $("lbl-check-update").textContent =
    us && us.state === "downloading"
      ? s.downloadingUpdate
      : checking
        ? s.checkingUpdate
        : s.checkUpdate;
  $("btn-check-update").disabled = checking;

  const resEl = $("update-check-result");
  if (state.update_check_result) {
    resEl.hidden = false;
    resEl.textContent = state.update_check_result;
  } else {
    resEl.hidden = true;
  }

  // 折叠「更多与排障」
  $("lbl-more").textContent = s.moreSection;
  $("lbl-server-key").textContent = s.serverKey;
  $("val-server").textContent = state.domain || "—";
  $("lbl-device-key").textContent = s.deviceKey;
  $("val-device").textContent = state.device_name || "—";

  $("lbl-sync").textContent = s.syncConfig;
  $("lbl-open-panel").textContent = s.openPanel;
  $("lbl-logs").textContent = s.logs;
  $("btn-logs").title = s.logsTip;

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
      /* ignore */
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
  // 未配对态 (含配对失败落入 error 但 paired 仍为 false 时) 始终引导粘贴/配对, 而非误触发 toggle_connection
  if (!state.paired) {
    tryQuickClipboardPairOrRevealField();
  } else {
    invokeCmd("toggle_connection");
  }
}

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
    $("paste-input").value = clip;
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
  }, 150);
}

function hideWindow() {
  if (TAURI && TAURI.window && TAURI.window.getCurrentWindow) {
    TAURI.window.getCurrentWindow().hide();
  }
}

function runThemeSweep(targetTheme) {
  const el = $("theme-sweep");
  const base = targetTheme === "dark" ? "#090b10" : "#eef2f8";
  const glow = targetTheme === "dark" ? "rgba(59,130,246,0.26)" : "rgba(37,99,235,0.18)";
  el.style.background = `radial-gradient(circle at 50% 35%, ${glow}, ${base} 58%)`;
  el.classList.remove("sweeping");
  void el.offsetWidth;
  el.classList.add("sweeping");
  setTimeout(() => el.classList.remove("sweeping"), 700);
}

async function pairFromPath(path) {
  const out = await invokeCmd("pair_from_path", { path });
  if (out) renderState();
}

function bindInteractions() {
  $("btn-theme").addEventListener("click", toggleTheme);
  $("btn-lang").addEventListener("click", toggleLang);
  $("btn-prefs").addEventListener("click", toggleDrawer);

  $("btn-paste").addEventListener("click", tryQuickClipboardPairOrRevealField);
  $("btn-import").addEventListener("click", () => invokeCmd("import_zpconnect"));
  $("paste-submit").addEventListener("click", submitPaste);
  $("paste-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") submitPaste();
  });

  $("btn-reprobe").addEventListener("click", () => invokeCmd("reprobe_now"));
  $("btn-faster-node").addEventListener("click", () => invokeCmd("switch_faster_node"));
  $("btn-repair-service").addEventListener("click", () => invokeCmd("repair_service"));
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

  // 键盘快捷键: Space 开关 / Ctrl+T 主题 / Ctrl+, 设置抽屉 / Ctrl+W 隐藏至托盘
  window.addEventListener("keydown", (ev) => {
    const tag = (ev.target && ev.target.tagName) || "";
    const editing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    // 焦点在按钮/链接上时 Space 属于该控件自身 (否则按 Space 激活「解绑」等按钮会变成误切连接)。
    const onControl = tag === "BUTTON" || tag === "A";
    if (ev.key === " " && !editing && !onControl) {
      ev.preventDefault();
      if (!ev.repeat) handlePrimaryOrbTap(); // 长按不连发切换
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

  // 拖放 .zpconnect (含 WebView2 drag-leave 丢失看门狗 + blur / Escape 即时收幕)
  if (listen) {
    let lastDragOver = 0;
    const hideDropOverlay = () => {
      $("drop-overlay").hidden = true;
    };
    listen("tauri://drag-enter", () => {
      lastDragOver = Date.now();
      $("drop-overlay").hidden = false;
    });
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
