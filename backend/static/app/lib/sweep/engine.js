/** Minimal zero-dependency driver shim for the official Liquid Glass sweepPage engine.
 *  Provides only the 3 primitives used by glass-gather.js & glass-sweep.js:
 *  clamp, surfaceColorOf, and getGlassEngine().drive(step). */

export function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

function isVisibleColor(c) {
  if (!c || c === "transparent") return false;
  const m = c.match(/rgba?\([^)]*,\s*([0-9.]+)\s*\)/);
  if (m && parseFloat(m[1]) === 0) return false;
  return true;
}

export function surfaceColorOf(el) {
  for (let a = el; a; a = a.parentElement) {
    const c = getComputedStyle(a).backgroundColor;
    if (isVisibleColor(c)) return c;
  }
  return getComputedStyle(document.documentElement).colorScheme.includes("dark") ? "black" : "white";
}

let cachedEngine;

function hasWebGL2() {
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2");
    if (!gl) return false;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

export function getGlassEngine() {
  if (cachedEngine !== undefined) return cachedEngine;
  if (typeof window === "undefined" || !hasWebGL2()) {
    cachedEngine = null;
    return null;
  }

  const drivers = new Set();
  let running = false;
  let last = 0;

  const tick = (now) => {
    const dt = last ? Math.min((now - last) / 1000, 1 / 30) : 1 / 60;
    last = now;
    let moving = false;
    for (const step of [...drivers]) {
      if (step(dt)) moving = true;
      else drivers.delete(step);
    }
    if (moving) {
      requestAnimationFrame(tick);
    } else {
      running = false;
      last = 0;
    }
  };

  cachedEngine = {
    drive(step) {
      drivers.add(step);
      if (!running) {
        running = true;
        requestAnimationFrame(tick);
      }
      return () => {
        drivers.delete(step);
      };
    },
  };
  return cachedEngine;
}
