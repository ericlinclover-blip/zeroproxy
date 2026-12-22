/** Liquid Glass tactile physics engine (zero deps, strict CSP CSSOM only).
 *  1. Gliding refractive glass lens across pill tabs (#dash-nav & #client-tabs)
 *  2. 3D weighted glass tilt + real-time cursor specular rim highlight (--gx / --gy / --rx3d / --ry3d)
 *  3. Magnetic spring pull on floating glass droplets & primary pills
 *  4. Liquid droplet stretch animation on toggle switches
 *  5. Tactile liquid click ripple bursts & optical KPI metric roll
 *  Zero idle work: only runs during active pointer movement or transitions. */

const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function mountLens(containerSelector, itemSelector) {
  const container = document.querySelector(containerSelector);
  if (!container) return;
  let lens = container.querySelector(":scope > .glass-lens");
  if (!lens) {
    lens = document.createElement("span");
    lens.className = "glass-lens";
    lens.setAttribute("aria-hidden", "true");
    container.prepend(lens);
  }

  let prevLeft = null;
  let stretchTimer = 0;

  const sync = (animate) => {
    const active = container.querySelector(`${itemSelector}.on`);
    if (!active || active.offsetWidth === 0 || active.offsetHeight === 0) {
      lens.classList.remove("ready");
      return;
    }
    const left = active.offsetLeft;
    const top = active.offsetTop;
    const width = active.offsetWidth;
    const height = active.offsetHeight;

    const moved = prevLeft !== null && Math.abs(left - prevLeft) > 2;
    if (!animate || REDUCED() || prevLeft === null) {
      lens.classList.add("no-anim");
    } else {
      lens.classList.remove("no-anim");
    }

    lens.style.setProperty("--lx", `${left}px`);
    lens.style.setProperty("--ly", `${top}px`);
    lens.style.setProperty("--lw", `${width}px`);
    lens.style.setProperty("--lh", `${height}px`);
    lens.classList.add("ready");

    if (moved && animate && !REDUCED()) {
      lens.classList.add("traveling");
      clearTimeout(stretchTimer);
      stretchTimer = setTimeout(() => lens.classList.remove("traveling"), 340);
    }
    prevLeft = left;
  };

  const mo = new MutationObserver(() => requestAnimationFrame(() => sync(true)));
  mo.observe(container, { attributes: true, subtree: true, attributeFilter: ["class"] });

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => requestAnimationFrame(() => sync(false)));
    ro.observe(container);
    container.querySelectorAll(itemSelector).forEach((el) => ro.observe(el));
  }
  window.addEventListener("resize", () => requestAnimationFrame(() => sync(false)), { passive: true });
  window.addEventListener("zp:lang", () => requestAnimationFrame(() => sync(false)));
  document.addEventListener("zp:workspace-changed", () => requestAnimationFrame(() => sync(true)));

  requestAnimationFrame(() => sync(false));
  setTimeout(() => sync(false), 120);
}

function initSpecularAndTilt() {
  let raf = 0;
  let lastEvent = null;
  let activeSurface = null;
  let activeMagnet = null;

  const SURFACE_SEL = ".kpi .k, .preset-card, .triage-row";
  const MAGNET_SEL = ".theme-btn, .lang-btn, .field-search, .btn.primary";

  const clearSurface = (el) => {
    if (!el) return;
    el.classList.remove("glass-lit");
    el.style.removeProperty("--tilt-x");
    el.style.removeProperty("--tilt-y");
  };

  const clearMagnet = (el) => {
    if (!el) return;
    el.classList.remove("glass-mag");
    el.style.removeProperty("--mag-x");
    el.style.removeProperty("--mag-y");
  };

  const update = () => {
    raf = 0;
    const e = lastEvent;
    if (!e || REDUCED()) return;

    const surface = e.target instanceof Element ? e.target.closest(SURFACE_SEL) : null;
    if (activeSurface && activeSurface !== surface) {
      clearSurface(activeSurface);
      activeSurface = null;
    }
    if (surface) {
      const rect = surface.getBoundingClientRect();
      if (rect.width && rect.height) {
        const px = e.clientX - rect.left;
        const py = e.clientY - rect.top;
        const nx = (px / rect.width - 0.5) * 2;
        const ny = (py / rect.height - 0.5) * 2;
        surface.style.setProperty("--gx", `${px.toFixed(1)}px`);
        surface.style.setProperty("--gy", `${py.toFixed(1)}px`);
        // Subtle weighted glass 3D tilt (max +/-2.8 deg) on KPI & Preset cards
        if (surface.matches(".kpi .k, .preset-card")) {
          surface.style.setProperty("--tilt-x", `${(-ny * 2.8).toFixed(2)}deg`);
          surface.style.setProperty("--tilt-y", `${(nx * 2.8).toFixed(2)}deg`);
        }
        surface.classList.add("glass-lit");
        activeSurface = surface;
      }
    }

    const magnet = e.target instanceof Element ? e.target.closest(MAGNET_SEL) : null;
    if (activeMagnet && activeMagnet !== magnet) {
      clearMagnet(activeMagnet);
      activeMagnet = null;
    }
    if (magnet) {
      const rect = magnet.getBoundingClientRect();
      if (rect.width && rect.height) {
        const mx = ((e.clientX - (rect.left + rect.width / 2)) / (rect.width / 2)) * 4.5;
        const my = ((e.clientY - (rect.top + rect.height / 2)) / (rect.height / 2)) * 3.5;
        magnet.style.setProperty("--mag-x", `${mx.toFixed(1)}px`);
        magnet.style.setProperty("--mag-y", `${my.toFixed(1)}px`);
        magnet.classList.add("glass-mag");
        activeMagnet = magnet;
      }
    }
  };

  document.addEventListener(
    "pointermove",
    (e) => {
      if (e.pointerType === "touch") return;
      lastEvent = e;
      if (!raf) raf = requestAnimationFrame(update);
    },
    { passive: true }
  );

  document.addEventListener(
    "pointerleave",
    () => {
      clearSurface(activeSurface);
      clearMagnet(activeMagnet);
      activeSurface = null;
      activeMagnet = null;
    },
    { passive: true }
  );
}

function initDropletSwitches() {
  document.addEventListener("change", (e) => {
    if (REDUCED()) return;
    const input = e.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "checkbox") return;
    const wrap = input.closest(".switch, .bigswitch");
    if (!wrap) return;
    wrap.classList.remove("droplet-flip");
    void wrap.offsetWidth;
    wrap.classList.add("droplet-flip");
    clearTimeout(wrap._dropTimer);
    wrap._dropTimer = setTimeout(() => wrap.classList.remove("droplet-flip"), 340);
  });
}

function initLiquidRipples() {
  document.addEventListener("pointerdown", (e) => {
    if (REDUCED() || e.button !== 0) return;
    const target = e.target instanceof Element
      ? e.target.closest(".btn:not(:disabled), .preset-card")
      : null;
    if (!target) return;
    const rect = target.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const ripple = document.createElement("span");
    ripple.className = "glass-ripple";
    ripple.setAttribute("aria-hidden", "true");
    ripple.style.setProperty("--rx", `${(e.clientX - rect.left).toFixed(1)}px`);
    ripple.style.setProperty("--ry", `${(e.clientY - rect.top).toFixed(1)}px`);
    ripple.style.setProperty("--rs", `${Math.ceil(Math.max(rect.width, rect.height) * 1.4)}px`);
    target.appendChild(ripple);
    setTimeout(() => ripple.remove(), 540);
  });
}

function initMetricRoll() {
  const ids = ["#kpi-nodes", "#kpi-lat", "#kpi-uptime"];
  ids.forEach((sel) => {
    const el = document.querySelector(sel);
    if (!el) return;
    let prev = el.textContent;
    const mo = new MutationObserver(() => {
      const next = el.textContent;
      if (next === prev || REDUCED()) return;
      prev = next;
      el.classList.remove("num-roll");
      void el.offsetWidth;
      el.classList.add("num-roll");
    });
    mo.observe(el, { childList: true, characterData: true, subtree: true });
  });
}

function bootGlass() {
  mountLens("#dash-nav", "a[data-workspace]");
  mountLens("#client-tabs", "button.tab");
  initSpecularAndTilt();
  initDropletSwitches();
  initLiquidRipples();
  initMetricRoll();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootGlass, { once: true });
} else {
  bootGlass();
}
