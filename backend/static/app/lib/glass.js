/** Liquid Glass tactile physics engine (zero deps, strict CSP CSSOM only).
 *  1. Gliding refractive glass lens across pill tabs (#dash-nav & #client-tabs)
 *  2. Real-time cursor-tracking specular rim highlight (--gx / --gy) on glass surfaces
 *  3. Liquid droplet stretch animation on toggle switches
 *  4. Tactile liquid click ripple bursts on buttons & preset cards
 *  5. Optical blur-roll micro-animation when KPI metrics refresh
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
      stretchTimer = setTimeout(() => lens.classList.remove("traveling"), 300);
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
  document.addEventListener("zp:workspace-changed", () => requestAnimationFrame(() => sync(true)));

  requestAnimationFrame(() => sync(false));
  setTimeout(() => sync(false), 120);
}

function initSpecularTracking() {
  let raf = 0;
  let lastEvent = null;
  let activeSurface = null;

  const SELECTOR = ".kpi .k, .preset-card, .btn.primary, .triage-row";

  const update = () => {
    raf = 0;
    const e = lastEvent;
    if (!e || REDUCED()) return;
    const target = e.target instanceof Element ? e.target.closest(SELECTOR) : null;
    if (activeSurface && activeSurface !== target) {
      activeSurface.classList.remove("glass-lit");
      activeSurface = null;
    }
    if (!target) return;
    const rect = target.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    target.style.setProperty("--gx", `${(e.clientX - rect.left).toFixed(1)}px`);
    target.style.setProperty("--gy", `${(e.clientY - rect.top).toFixed(1)}px`);
    target.classList.add("glass-lit");
    activeSurface = target;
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
      if (activeSurface) {
        activeSurface.classList.remove("glass-lit");
        activeSurface = null;
      }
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
    setTimeout(() => ripple.remove(), 520);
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
  initSpecularTracking();
  initDropletSwitches();
  initLiquidRipples();
  initMetricRoll();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootGlass, { once: true });
} else {
  bootGlass();
}
