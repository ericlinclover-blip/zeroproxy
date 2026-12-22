/** 主题切换 — 接入官方 Liquid Glass WebGL2 折射畸变光波引擎 (sweepPage)。
 *
 *  使用 liquidglass.onemorethink.dev 同源的 WebGL2 DOM 纹理采样 + 聚能微倾 +
 *  OKLab 余弦色散波前 + 光学边缘折射 + 粒子微光，与外部 field.css 配合满足严格
 *  style-src 'self' CSP（零内联 <style>）。静止零开销；减弱动态偏好下瞬间切换。
 *
 *  性能: sweep/ 引擎（约 231KB / 5,155 行）只服务于低频的昼夜切换, 因此改为
 *  按需动态 import —— 不再被首屏无条件拉取。悬停主题按钮即预取; 点击时若引擎
 *  尚未就绪则先瞬间换主题、后台继续加载, 之后的切换自动恢复光波。 */
import { $ } from "./dom.js";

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

let sweepMod = null;
let sweepLoading = null;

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

export function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("zp-theme", t); } catch (e) { /* private mode */ }
}

export function toggleTheme(triggerEl) {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const btn = triggerEl || $("#themeBtn");
  const change = () => applyTheme(next);
  if (sweepMod) {
    try {
      if (btn && sweepMod.sweepPage({ ...sweepMod.sweepFrom(btn, "top"), tune: TURN, work: Promise.resolve(), change })) {
        return;
      }
    } catch (e) {
      // Graceful instant fallback if WebGL2 / View Transitions unavailable
    }
  } else {
    // 引擎未就绪: 本次瞬间切换, 后台加载供下次使用 (失败静默, 下次点击再试)
    loadSweep().catch(() => {});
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
      loadSweep()
        .then((mod) => { try { mod.warmSweep(themeBtn, "top"); } catch (e) { /* noop */ } })
        .catch(() => {});
    },
    { passive: true }
  );
  themeBtn.onclick = () => toggleTheme(themeBtn);
}