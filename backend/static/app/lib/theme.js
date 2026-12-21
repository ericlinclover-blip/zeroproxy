/** 主题切换 — 接入官方 Liquid Glass WebGL2 折射畸变光波引擎 (sweepPage)。
 *
 *  使用 liquidglass.onemorethink.dev 同源的 WebGL2 DOM 纹理采样 + 聚能微倾 +
 *  OKLab 余弦色散波前 + 光学边缘折射 + 粒子微光，与外部 field.css 配合满足严格
 *  style-src 'self' CSP（零内联 <style>）。静止零开销；减弱动态偏好下瞬间切换。 */
import { $ } from "./dom.js";
import { sweepFrom, sweepPage, warmSweep } from "./sweep/glass-sweep.js";

// Official liquidglass.onemorethink.dev Light/Dark theme sweep tuning
// (tighter gather keeps UI snappy & deterministic while preserving the exact liquid wave spectacle).
const TURN = {
  gather: 220,
  hold: 1,
  strike: 1,
  snap: 380,
  release: 200,
  run: 2200,
  tight: 28,
  curve: 0.12,
  alpha: 1.1,
  brightness: 1.15,
  dim: 1.15,
  swell: 0.15,
  tones: 0,
  soft: 1.2,
  dusk: 0.09,
};

export function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("zp-theme", t); } catch (e) { /* private mode */ }
}

export function toggleTheme(triggerEl) {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const btn = triggerEl || $("#themeBtn");
  const change = () => applyTheme(next);
  try {
    if (btn && sweepPage({ ...sweepFrom(btn, "top"), tune: TURN, work: Promise.resolve(), change })) {
      return;
    }
  } catch (e) {
    // Graceful instant fallback if WebGL2 / View Transitions unavailable
  }
  change();
}

const themeBtn = $("#themeBtn");
if (themeBtn) {
  // Pre-warm WebGL2 shaders & canvas on first pointer hover so the first click has zero compile hitch
  let warmed = false;
  themeBtn.addEventListener(
    "pointerenter",
    () => {
      if (warmed) return;
      warmed = true;
      try { warmSweep(themeBtn, "top"); } catch {}
    },
    { passive: true }
  );
  themeBtn.onclick = () => toggleTheme(themeBtn);
}
