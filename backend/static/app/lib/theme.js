/** 主题切换 + WebGL2 液态棱镜折射光波扫屏 (View Transitions API + GLSL 透光色散波峰)。
 *
 *  首屏仍在 index.html <head> 内联执行 (深色模式零白闪)。
 *  点击切换按钮时，执行两段式电影级液态过渡 (~1.42s):
 *    1) Gather / Lean (0–180ms): 按钮处柔和聚能，旧界面向按钮方向轻盈微倾蓄力
 *    2) WebGL2 Translucent Liquid Prism Wave (180–1420ms):
 *       - 原生 View Transitions API 以 240px 柔羽化渐变遮罩平滑融化旧主题（零硬边切割）
 *       - 顶层 WebGL2 GLSL 片段着色器亚像素锁定在融化带正中，绘制优雅起伏的
 *         半透明液态水晶波前、三通道 RGB 棱镜色散边与柔和焦散微光（始终透见下方界面）
 *  静止零开销；prefers-reduced-motion 或不支持 View Transitions 时瞬间切换。 */
import { $ } from "./dom.js";

const TOTAL_MS = 1420;
const GATHER_FRAC = 0.13;
const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let sweeping = false;

export function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("zp-theme", t); } catch (e) { /* private mode */ }
}

/** Exact cubic-bezier(0.22, 0.85, 0.32, 1) solver locked sub-pixel to CSS ::view-transition-old(root). */
function easeSweep(t) {
  const c = Math.max(0, Math.min(1, t));
  const cx = 3 * 0.22, bx = 3 * (0.32 - 0.22) - cx, ax = 1 - cx - bx;
  let u = c;
  for (let i = 0; i < 6; i += 1) {
    const x = ((ax * u + bx) * u + cx) * u - c;
    const dx = (3 * ax * u + 2 * bx) * u + cx;
    if (Math.abs(dx) < 1e-6) break;
    u = Math.max(0, Math.min(1, u - x / dx));
  }
  const cy = 3 * 0.85, by = 3 * (1.0 - 0.85) - cy, ay = 1 - cy - by;
  return ((ay * u + by) * u + cy) * u;
}

const VERT_SRC = `#version 300 es
in vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`;

const FRAG_SRC = `#version 300 es
precision highp float;

uniform vec2 u_res;
uniform vec2 u_origin;
uniform float u_maxR;
uniform float u_waveR;
uniform float u_progress;
uniform float u_time;
uniform float u_toDark;

out vec4 outColor;

float bell(float d, float w) {
  float x = d / max(w, 1.0);
  return exp(-x * x);
}

void main() {
  vec2 pos = vec2(gl_FragCoord.x, u_res.y - gl_FragCoord.y);
  vec2 delta = pos - u_origin;
  float dist = length(delta);
  float ang = atan(delta.y, delta.x);

  float gatherFrac = 0.13;
  float gatherP = clamp(u_progress / gatherFrac, 0.0, 1.0);
  float sweepP = clamp((u_progress - gatherFrac) / (1.0 - gatherFrac), 0.0, 1.0);

  // Delicate luminous gather glow pulsing at the toggle droplet
  float gatherEnv = sin(gatherP * 3.14159265) * (1.0 - smoothstep(0.0, 0.30, sweepP));
  float orb = exp(-pow(dist / mix(22.0, 118.0, gatherP), 1.9)) * gatherEnv;

  // Envelope: smooth launch and silky dissipation at screen corner
  float waveEnv = smoothstep(0.0, 0.10, sweepP) * (1.0 - smoothstep(0.76, 1.0, sweepP));

  // Graceful architectural liquid undulation (silky wave, never jagged)
  float ripple =
    sin(ang * 3.0 + u_time * 2.4) * 18.0 +
    sin(ang * 6.0 - u_time * 3.5 + 1.2) * 8.5 +
    cos(ang * 10.0 + u_time * 4.8) * 3.5;
  float crestR = u_waveR + ripple * waveEnv;

  float d = dist - crestR;
  float bandW = clamp(u_maxR * 0.072, 68.0, 132.0);

  // Refined 3-channel RGB optical prism dispersion across the curved glass crest
  float disp = 24.0 + 6.0 * sin(ang * 5.0 + u_time * 3.0);
  float rWave = bell(d + disp, bandW * 0.92);
  float gWave = bell(d,        bandW * 0.70);
  float bWave = bell(d - disp, bandW * 0.85);

  // Subtle gossamer caustic ridge & liquid shimmer
  float shimmer = 0.84 + 0.16 * sin(ang * 14.0 - u_time * 6.0 + dist * 0.012);
  float caustic = bell(d - 4.0, bandW * 0.16) * shimmer;
  float wake = bell(d + bandW * 0.62, bandW * 0.42) * 0.42;

  // Translucent Liquid Crystal palettes (page stays legible through the wave)
  vec3 cViolet = u_toDark > 0.5 ? vec3(0.55, 0.36, 0.96) : vec3(0.48, 0.52, 0.96);
  vec3 cBlue   = u_toDark > 0.5 ? vec3(0.06, 0.52, 1.00) : vec3(0.14, 0.62, 1.00);
  vec3 cCyan   = u_toDark > 0.5 ? vec3(0.22, 0.78, 0.98) : vec3(0.24, 0.84, 0.96);
  vec3 cCore   = u_toDark > 0.5 ? vec3(0.86, 0.96, 1.00) : vec3(1.00, 1.00, 1.00);

  vec3 waveCol =
    cViolet * rWave * 0.48 +
    cBlue   * gWave * 0.46 +
    cCyan   * bWave * 0.52 +
    cCore   * caustic * 0.56 +
    cViolet * wake * 0.28;
  // Normalize color smoothly so it stays luminous glass, never blown-out solid white
  waveCol = clamp(waveCol, 0.0, 1.0);

  float maxAlpha = u_toDark > 0.5 ? 0.58 : 0.50;
  float waveAlpha = clamp((rWave * 0.26 + gWave * 0.30 + bWave * 0.28 + caustic * 0.46 + wake * 0.14) * waveEnv, 0.0, maxAlpha);

  vec3 orbCol = mix(cBlue, cCore, clamp(orb, 0.0, 1.0));
  vec3 col = clamp(waveCol * waveEnv + orbCol * orb * 0.75, 0.0, 1.0);
  float alpha = clamp(waveAlpha + orb * 0.48, 0.0, 0.66);

  outColor = vec4(col * alpha, alpha);
}`;

function compileShader(gl, type, src) {
  const s = gl.createShader(type);
  if (!s) return null;
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    gl.deleteShader(s);
    return null;
  }
  return s;
}

function initWebGLWave(canvas) {
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: false,
    depth: false,
    stencil: false,
    premultipliedAlpha: true,
    preserveDrawingBuffer: false,
  });
  if (!gl) return null;
  const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
  if (!vs || !fs) return null;
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    gl.deleteProgram(prog);
    return null;
  }
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, "a_pos");
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  gl.useProgram(prog);

  const uRes = gl.getUniformLocation(prog, "u_res");
  const uOrigin = gl.getUniformLocation(prog, "u_origin");
  const uMaxR = gl.getUniformLocation(prog, "u_maxR");
  const uWaveR = gl.getUniformLocation(prog, "u_waveR");
  const uProgress = gl.getUniformLocation(prog, "u_progress");
  const uTime = gl.getUniformLocation(prog, "u_time");
  const uToDark = gl.getUniformLocation(prog, "u_toDark");

  return {
    draw(w, h, dpr, cx, cy, maxR, waveR, progress, timeSec, toDark) {
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(uRes, w * dpr, h * dpr);
      gl.uniform2f(uOrigin, cx * dpr, cy * dpr);
      gl.uniform1f(uMaxR, maxR * dpr);
      gl.uniform1f(uWaveR, waveR * dpr);
      gl.uniform1f(uProgress, progress);
      gl.uniform1f(uTime, timeSec);
      gl.uniform1f(uToDark, toDark ? 1.0 : 0.0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    destroy() {
      gl.deleteBuffer(buf);
      gl.deleteProgram(prog);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}

function initCanvas2DFallback(canvas) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  return {
    draw(w, h, dpr, cx, cy, maxR, waveR, progress, _timeSec, toDark) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const sweepP = Math.max(0, (progress - GATHER_FRAC) / (1 - GATHER_FRAC));
      const fade = sweepP < 0.1 ? sweepP / 0.1 : sweepP > 0.76 ? Math.max(0, (1 - sweepP) / 0.24) : 1;
      if (waveR <= 4 || fade <= 0.01) return;
      const band = Math.max(96, Math.min(180, maxR * 0.13));
      const innerR = Math.max(0, waveR - band * 0.55);
      const outerR = waveR + band * 0.55;
      const g = ctx.createRadialGradient(cx, cy, innerR, cx, cy, outerR);
      g.addColorStop(0.0, "rgba(99,102,241,0)");
      g.addColorStop(0.32, `rgba(139,92,246,${(0.24 * fade).toFixed(3)})`);
      g.addColorStop(0.50, toDark ? `rgba(56,189,248,${(0.46 * fade).toFixed(3)})` : `rgba(255,255,255,${(0.54 * fade).toFixed(3)})`);
      g.addColorStop(0.72, `rgba(10,132,255,${(0.28 * fade).toFixed(3)})`);
      g.addColorStop(1.0, "rgba(10,132,255,0)");
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
      if (innerR > 0) ctx.arc(cx, cy, innerR, 0, Math.PI * 2, true);
      ctx.fill();
    },
    destroy() {},
  };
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
  const w = window.innerWidth;
  const h = window.innerHeight;
  const maxR = Math.hypot(Math.max(cx, w - cx), Math.max(cy, h - cy));
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  const root = document.documentElement;
  root.style.setProperty("--vt-x", `${cx.toFixed(1)}px`);
  root.style.setProperty("--vt-y", `${cy.toFixed(1)}px`);
  root.style.setProperty("--vt-r", `${Math.ceil(maxR)}px`);
  root.dataset.themeSweep = next;

  const canvas = document.createElement("canvas");
  canvas.className = "zp-theme-wave";
  canvas.setAttribute("aria-hidden", "true");
  canvas.width = Math.max(1, Math.round(w * dpr));
  canvas.height = Math.max(1, Math.round(h * dpr));

  const renderer = initWebGLWave(canvas) || initCanvas2DFallback(canvas);
  const toDark = next === "dark";

  sweeping = true;
  let rafId = 0;

  const cleanup = () => {
    cancelAnimationFrame(rafId);
    if (renderer) renderer.destroy();
    canvas.remove();
    delete root.dataset.themeSweep;
    sweeping = false;
  };

  try {
    const vt = document.startViewTransition(() => {
      applyTheme(next);
      root.appendChild(canvas);
    });

    vt.ready
      .then(() => {
        const t0 = performance.now();
        const tick = (now) => {
          const elapsed = now - t0;
          const p = Math.min(1, elapsed / TOTAL_MS);
          // Match exact CSS keyframe --vt-p progression:
          // 0 -> 0.13: -0.18 -> -0.14 (gather); 0.13 -> 1.0: -0.14 -> 1.24 (eased sweep)
          let vtP;
          if (p <= GATHER_FRAC) {
            vtP = -0.18 + 0.04 * (p / GATHER_FRAC);
          } else {
            const sp = (p - GATHER_FRAC) / (1 - GATHER_FRAC);
            vtP = -0.14 + 1.38 * easeSweep(sp);
          }
          const waveR = vtP * maxR;
          if (renderer) renderer.draw(w, h, dpr, cx, cy, maxR, waveR, p, elapsed * 0.001, toDark);
          if (p < 1 && sweeping) {
            rafId = requestAnimationFrame(tick);
          }
        };
        rafId = requestAnimationFrame(tick);
      })
      .catch(() => {});

    vt.finished.finally(cleanup);
  } catch (e) {
    cleanup();
    applyTheme(next);
  }
}

const themeBtn = $("#themeBtn");
if (themeBtn) {
  themeBtn.onclick = () => toggleTheme(themeBtn);
}
