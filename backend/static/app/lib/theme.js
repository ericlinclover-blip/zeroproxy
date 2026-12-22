/** 主题切换 — 径向 Liquid Glass WebGL2 折射畸变光波引擎 (sweepPage)。
 *
 *  点击右上角昼夜按钮时，从按钮圆心释放环形液态玻璃光波：
 *  - 入夜 (→ dark) 呈现深空靛蓝到月白的冷色光晕；
 *  - 破晓 (→ light) 呈现琥珀晨曦到晴空暖白的日光色温。
 *  配合外部 field.css 满足严格 style-src 'self' CSP（零内联 <style>）。
 *  静止零开销；减弱动态偏好下瞬间切换。
 *
 *  性能: sweep/ 引擎保持按需动态 import（不阻塞首屏），在空闲期或指针悬停时
 *  静默预热；首次即点也会短等加载或退化为浏览器原生 View Transition，杜绝硬切。 */
import { $ } from "./dom.js";

const REDUCED = () =>
  typeof window !== "undefined" &&
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Tuned radial wave choreography (~0.85s main sweep, ~1.25s total settle)
const WAVE_TUNE = {
  anticipation: 0.10,
  travel: 1.45,
  linger: -0.25,
  rimFade: 1.05,
  hairlineLinger: 0.28,
  hairlineFade: 0.90,
  pull: 11,
  inhale: 22,
  amplitude: 19,
  lensWidth: 96,
  aberration: 0.44,
  swell: 13,
  blur: 8.5,
  blurAhead: 36,
  blurBehind: 88,
  lead: 62,
  tail: 125,
  strength: 0.68,
  rimStrength: 0.64,
  rimSoftness: 175,
  hairlineWidth: 1.35,
  hairlineOpacity: 0.85,
  gatherGlow: 0.26,
  gatherDots: 0.55,
  particleCount: 42,
  particleSize: 1.5,
  particleLife: 1.12,
  particleSpread: 0.72,
};

const TURN = {
  wave: WAVE_TUNE,
  letGo: 200,
  gather: 160,
  hold: 1,
  strike: 1,
  snap: 260,
  release: 180,
  run: 1150,
  tight: 24,
  curve: 0.14,
  alpha: 1.05,
  brightness: 1.15,
  dim: 1.15,
  swell: 0.18,
  tones: 0.35,
  soft: 1.2,
  dusk: 0.06,
};

// Palette order read by sweepPage: [deep, vivid, light, pale]
const PALETTE_TO_DARK = ["#1e1b4b", "#3b82f6", "#38bdf8", "#e0f2fe"];
const PALETTE_TO_LIGHT = ["#c2410c", "#f59e0b", "#38bdf8", "#fef3c7"];

let sweepMod = null;
let sweepLoading = null;
let warmed = false;
let pulseTimer = 0;

/** 动态加载 sweep 引擎; 失败后清空缓存, 允许下次点击重试。 */
function loadSweep() {
  if (sweepMod) return Promise.resolve(sweepMod);
  if (!sweepLoading) {
    sweepLoading = import("./sweep/glass-sweep.js")
      .then((mod) => { sweepMod = mod; return mod; })
      .catch((err) => { sweepLoading = null; throw err; });
  }
  return sweepLoading;
}

function prewarm(btn) {
  if (warmed || REDUCED()) return;
  warmed = true;
  loadSweep()
    .then((mod) => {
      if (btn?.isConnected) {
        try { mod.warmSweep(btn, "center"); } catch (e) { /* noop */ }
      }
    })
    .catch(() => { warmed = false; });
}

function pulseButton(btn) {
  if (!btn || REDUCED()) return;
  btn.classList.remove("theme-turning");
  void btn.offsetWidth;
  btn.classList.add("theme-turning");
  clearTimeout(pulseTimer);
  pulseTimer = setTimeout(() => btn.classList.remove("theme-turning"), 620);
}

export function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("zp-theme", t); } catch (e) { /* private mode */ }
}

function runSweep(mod, btn, next, change) {
  const colors = next === "dark" ? PALETTE_TO_DARK : PALETTE_TO_LIGHT;
  const origin = btn?.isConnected
    ? mod.sweepFrom(btn, "center")
    : { at: { x: innerWidth - 44, y: 36 }, from: "center" };
  return mod.sweepPage({ ...origin, colors, tune: TURN, work: Promise.resolve(), change });
}

export async function toggleTheme(triggerEl) {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const btn = triggerEl || $("#themeBtn");
  const change = () => applyTheme(next);
  pulseButton(btn);

  if (REDUCED()) {
    change();
    return;
  }

  let mod = sweepMod;
  if (!mod) {
    // Allow a brief grace window for the dynamic chunk on the very first click
    // (mobile / keyboard / fast pointer) so the first toggle still ripples cleanly.
    mod = await Promise.race([
      loadSweep().catch(() => null),
      new Promise((resolve) => setTimeout(() => resolve(null), 260)),
    ]);
  }

  if (mod) {
    try {
      if (runSweep(mod, btn, next, change)) return;
    } catch (e) {
      // Graceful fallback below if WebGL2 / View Transitions unavailable
    }
  }

  if (typeof document.startViewTransition === "function") {
    try {
      document.startViewTransition(change);
      return;
    } catch (e) { /* fall through */ }
  }
  change();
}

const themeBtn = $("#themeBtn");
if (themeBtn) {
  themeBtn.addEventListener("pointerenter", () => prewarm(themeBtn), { passive: true });
  themeBtn.addEventListener("focus", () => prewarm(themeBtn), { passive: true });
  themeBtn.onclick = () => { void toggleTheme(themeBtn); };
  // Idle pre-warm after initial paint so touch/mobile and Cmd+K toggles animate on first click too.
  if (typeof requestIdleCallback === "function") {
    requestIdleCallback(() => prewarm(themeBtn), { timeout: 2200 });
  } else {
    setTimeout(() => prewarm(themeBtn), 1400);
  }
}