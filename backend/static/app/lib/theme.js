/** 主题切换 + Liquid Glass 棱镜光波扫屏过渡 (View Transitions API + Canvas 棱镜波峰)。
 *
 *  首屏那一步仍在 index.html <head> 内联执行 (深色模式零白闪)。
 *  点击切换按钮时，使用浏览器原生 View Transitions API 从按钮圆心扩散新主题，
 *  并同步在波峰边缘绘制 60fps 色散棱镜光环（静止零开销，尊重 prefers-reduced-motion）。 */
import { $ } from "./dom.js";

const SWEEP_MS = 680;
const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let sweeping = false;

export function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("zp-theme", t); } catch (e) { /* private mode */ }
}

/** Exact cubic-bezier(0.22, 1, 0.36, 1) solver so the Canvas prism crest locks sub-pixel to CSS clip-path. */
function cubicBezierY(t) {
  // Solve x(u) = t for P1=(0.22, 1), P2=(0.36, 1) via Newton-Raphson (5 iterations -> < 1e-6 error)
  const cx = 3 * 0.22, bx = 3 * (0.36 - 0.22) - cx, ax = 1 - cx - bx;
  let u = t;
  for (let i = 0; i < 6; i += 1) {
    const x = ((ax * u + bx) * u + cx) * u - t;
    const dx = (3 * ax * u + 2 * bx) * u + cx;
    if (Math.abs(dx) < 1e-6) break;
    u = Math.max(0, Math.min(1, u - x / dx));
  }
  const cy = 3, by = -3, ay = 1;
  return ((ay * u + by) * u + cy) * u;
}

/** Renders an iridescent chromatic-dispersion liquid glass crest locked onto the expanding wipe seam. */
function runPrismaticWave(cx, cy, maxR, toTheme, duration) {
  const canvas = document.createElement("canvas");
  canvas.className = "zp-theme-wave";
  canvas.setAttribute("aria-hidden", "true");
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = window.innerWidth;
  const h = window.innerHeight;
  canvas.width = Math.max(1, Math.round(w * dpr));
  canvas.height = Math.max(1, Math.round(h * dpr));
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(dpr, dpr);
  document.documentElement.appendChild(canvas);

  const toDark = toTheme === "dark";
  const t0 = performance.now();

  const frame = (now) => {
    const raw = Math.min(1, (now - t0) / duration);
    const e = cubicBezierY(raw);
    const r = e * maxR;
    const fade = raw < 0.1 ? raw / 0.1 : raw > 0.72 ? Math.max(0, (1 - raw) / 0.28) : 1;

    ctx.clearRect(0, 0, w, h);
    if (r > 4 && fade > 0.01) {
      // Place 100% of the chromatic prism crest just inside the live ::view-transition-new(root) circle
      // so the full cyan -> electric-blue -> violet dispersion band renders live at 60fps right along the frontier.
      const band = Math.max(96, Math.min(188, maxR * 0.135));
      const innerR = Math.max(0, r - band);
      const outerR = r;

      const grad = ctx.createRadialGradient(cx, cy, innerR, cx, cy, outerR);
      if (toDark) {
        grad.addColorStop(0.00, "rgba(99, 102, 241, 0)");
        grad.addColorStop(0.32, `rgba(139, 92, 246, ${(0.34 * fade).toFixed(3)})`);
        grad.addColorStop(0.68, `rgba(14, 165, 233, ${(0.68 * fade).toFixed(3)})`);
        grad.addColorStop(0.88, `rgba(125, 211, 252, ${(0.88 * fade).toFixed(3)})`);
        grad.addColorStop(0.96, `rgba(255, 255, 255, ${(0.92 * fade).toFixed(3)})`);
        grad.addColorStop(1.00, `rgba(186, 230, 253, ${(0.45 * fade).toFixed(3)})`);
      } else {
        grad.addColorStop(0.00, "rgba(99, 102, 241, 0)");
        grad.addColorStop(0.30, `rgba(129, 140, 248, ${(0.36 * fade).toFixed(3)})`);
        grad.addColorStop(0.64, `rgba(56, 189, 248, ${(0.68 * fade).toFixed(3)})`);
        grad.addColorStop(0.86, `rgba(186, 230, 253, ${(0.88 * fade).toFixed(3)})`);
        grad.addColorStop(0.96, `rgba(255, 255, 255, ${(0.96 * fade).toFixed(3)})`);
        grad.addColorStop(1.00, `rgba(255, 255, 255, ${(0.55 * fade).toFixed(3)})`);
      }

      ctx.save();
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
      if (innerR > 0) ctx.arc(cx, cy, innerR, 0, Math.PI * 2, true);
      ctx.fill();

      // Razor specular caustic line hugging the exact expanding frontier
      if (r > 6) {
        ctx.strokeStyle = toDark
          ? `rgba(224, 242, 254, ${(0.82 * fade).toFixed(3)})`
          : `rgba(255, 255, 255, ${(0.95 * fade).toFixed(3)})`;
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.arc(cx, cy, r - 2, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.restore();
    }

    if (raw < 1) {
      requestAnimationFrame(frame);
    } else {
      canvas.remove();
    }
  };
  requestAnimationFrame(frame);
}

export function toggleTheme(triggerEl) {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  if (REDUCED() || typeof document.startViewTransition !== "function" || sweeping) {
    applyTheme(next);
    return;
  }

  const el = triggerEl || $("#themeBtn");
  const rect = el ? el.getBoundingClientRect() : null;
  const cx = rect && rect.width ? rect.left + rect.width / 2 : window.innerWidth - 36;
  const cy = rect && rect.height ? rect.top + rect.height / 2 : 36;
  const maxR = Math.hypot(Math.max(cx, window.innerWidth - cx), Math.max(cy, window.innerHeight - cy));

  const root = document.documentElement;
  root.style.setProperty("--vt-x", `${cx.toFixed(1)}px`);
  root.style.setProperty("--vt-y", `${cy.toFixed(1)}px`);
  root.style.setProperty("--vt-r", `${Math.ceil(maxR)}px`);
  root.dataset.themeSweep = next;

  sweeping = true;
  try {
    const vt = document.startViewTransition(() => {
      applyTheme(next);
    });
    vt.ready.then(() => runPrismaticWave(cx, cy, maxR, next, SWEEP_MS)).catch(() => {});
    vt.finished.finally(() => {
      delete root.dataset.themeSweep;
      sweeping = false;
    });
  } catch (e) {
    delete root.dataset.themeSweep;
    sweeping = false;
    applyTheme(next);
  }
}

const themeBtn = $("#themeBtn");
if (themeBtn) {
  themeBtn.onclick = () => toggleTheme(themeBtn);
}
