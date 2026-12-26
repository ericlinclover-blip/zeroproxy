/**
 * ZeroProxy i18n — source-text keyed zh/en translation, zero build step.
 *
 * Design:
 * - Default is zh: the DOM is never touched, so every existing behaviour and
 *   test stays exactly as before. English mode is opt-in via the 中/EN button.
 * - Translation is applied to the live DOM: text nodes plus the
 *   placeholder / title / aria-label / alt attributes, rewritten through a
 *   MutationObserver so dynamically rendered content is covered too.
 * - DICT keys are whitespace-normalized source strings (zh -> en).
 *   PATTERNS handle interpolated strings: regex source + an English template
 *   with $1..$n; captures are translated recursively so composite strings
 *   ("在线 · 5 台" style) still end up fully English. Identity-style rules
 *   (substitution leaves the string unchanged) never shadow real rules.
 *   FRAGMENTS are the safety net: for composite strings no rule owns (often
 *   backend-generated), every CJK run with an exact fragment translation is
 *   replaced, so English mode degrades to word-level English instead of
 *   showing raw Chinese.
 * - Switching back to zh restores the original strings from WeakMaps; nodes
 *   are re-translated automatically if the app re-renders them.
 */
import { DICT, PATTERNS, FRAGMENTS } from "./i18n-dict.js";

const LS_KEY = "zp-lang";
const CJK = /[\u4e00-\u9fff\u3400-\u4dbf]/;
const FW_PUNCT = /[\uff1a\uff0c\u3002\uff08\uff09\u300c\u300d\u3001\uff1b\uff01\uff1f]/;
const CJK_OR_FW = /[\u4e00-\u9fff\u3400-\u4dbf\uff1a\uff0c\u3002\uff08\uff09\u300c\u300d\u3001\uff1b\uff01\uff1f]/;
const ATTRS = ["placeholder", "title", "aria-label", "alt"];
const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEXTAREA", "PRE", "IFRAME"]);
const MAX_DEPTH = 4;

const compiled = [];
for (const p of PATTERNS) {
  try {
    compiled.push({ re: new RegExp(p.src), en: p.en });
  } catch {
    // A bad regex must never take the whole panel down; skip that rule.
  }
}

const origText = new WeakMap(); // Text node -> original data
const origAttr = new WeakMap(); // Element -> { attr: originalValue }

let lang = "zh";
let depth = 0;

const norm = (s) => String(s).replace(/\s+/g, " ").trim();

/** Maximal CJK runs inside a string, for the fragment safety net. */
const CJK_RUN = /[\u4e00-\u9fff\u3400-\u4dbf]+/g;

/**
 * Last-resort translation for composite strings no DICT entry or PATTERNS
 * rule owns (typically backend-generated status text): replace every CJK
 * run that has an exact FRAGMENTS translation. Returns null when nothing
 * could be translated, so the caller can fall through to "leave as-is".
 */
function byFragments(n) {
  let changed = false;
  const out = String(n).replace(CJK_RUN, (run) => {
    const en = FRAGMENTS[run];
    if (en === undefined) return run;
    changed = true;
    return en;
  });
  return changed ? out : null;
}

function lookup(n) {
  if (DICT[n]) return DICT[n];
  let fallback = null;
  for (const p of compiled) {
    const m = n.match(p.re);
    if (!m) continue;
    const out = p.en.replace(/\$(\d)/g, (_, d) => {
      const cap = m[+d] ?? "";
      if (!cap) return "";
      if (depth >= MAX_DEPTH) return cap;
      const prev = depth;
      depth = prev + 1;
      try {
        return lookup(cap) ?? cap;
      } finally {
        depth = prev;
      }
    });
    // A rule whose substitution leaves the string unchanged (the "$1 · $2"
    // style catch-alls) must not win over a real translation further down
    // the list — keep scanning, remembering it only as a last resort.
    if (out !== n) return out;
    if (fallback === null) fallback = out;
  }
  return byFragments(n) ?? fallback;
}

const FW_MAP = {
  "\uff1a": ":",
  "\uff0c": ",",
  "\u3002": ".",
  "\uff08": "(",
  "\uff09": ")",
  "\u300c": "\"",
  "\u300d": "\"",
  "\u3001": ",",
  "\uff1b": ";",
  "\uff01": "!",
  "\uff1f": "?",
};

function normalizeEnPunct(s) {
  if (!s || !FW_PUNCT.test(s)) return s;
  return String(s)
    .replace(/[\uff1a\uff0c\u3002\uff08\uff09\u300c\u300d\u3001\uff1b\uff01\uff1f]/g, (ch) => FW_MAP[ch] || ch)
    .replace(/([:,;])(?=\S)/g, "$1 ")
    .replace(/ {2,}/g, " ");
}

function translateStr(raw) {
  const n = norm(raw);
  const hit = CJK.test(n) ? lookup(n) : null;
  if (hit != null) return normalizeEnPunct(hit);
  if (FW_PUNCT.test(raw)) return normalizeEnPunct(raw);
  return null;
}

/** Public translator: wraps a source string for the current language. */
export function t(s) {
  if (!s || lang !== "en" || !CJK_OR_FW.test(String(s))) return s;
  const en = translateStr(String(s));
  return en == null ? s : en;
}

export function currentLang() {
  return lang;
}

export function onLangChange(fn) {
  window.addEventListener("zp:lang", (e) => fn(e.detail.lang));
}

function translateText(node) {
  if (!node.data || !CJK_OR_FW.test(node.data)) return;
  const en = translateStr(node.data);
  // Guard: an identical result (identity patterns, untranslated capture
  // fragments) must NOT be re-assigned — setData fires a mutation record even
  // when the value is unchanged, which would self-feed the observer forever.
  if (en == null || en === node.data) return;
  if (!origText.has(node)) origText.set(node, node.data);
  node.data = en;
}

function translateAttrs(el) {
  for (const a of ATTRS) {
    const v = el.getAttribute(a);
    if (!v || !CJK_OR_FW.test(v)) continue;
    const en = translateStr(v);
    if (en == null || en === v) continue; // same self-feed guard as above
    let m = origAttr.get(el);
    if (!m) {
      m = {};
      origAttr.set(el, m);
    }
    if (!(a in m)) m[a] = v;
    el.setAttribute(a, en);
  }
}

function walkText(root, fn) {
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const p = node.parentElement;
      if (!p) return NodeFilter.FILTER_REJECT;
      if (SKIP_TAGS.has(p.tagName)) return NodeFilter.FILTER_REJECT;
      if (p.isContentEditable) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  let n;
  while ((n = w.nextNode())) fn(n);
}

function walkEls(root, fn) {
  const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  let n;
  while ((n = w.nextNode())) fn(n);
}

function applyTo(root) {
  walkText(root, translateText);
  walkEls(root, translateAttrs);
}

function restoreFrom(root) {
  walkText(root, (node) => {
    const o = origText.get(node);
    if (o != null) {
      node.data = o;
      origText.delete(node);
    }
  });
  walkEls(root, (el) => {
    const m = origAttr.get(el);
    if (m) {
      for (const a in m) el.setAttribute(a, m[a]);
      origAttr.delete(el);
    }
  });
}

/**
 * Source text of an element for capture/restore patterns. Views that save
 * `label.textContent`, swap in busy text and write it back lose the Chinese
 * source in EN mode: textContent assignment replaces the text node, and the
 * engine only translates nodes containing CJK, so the restored English node
 * survives a switch back to Chinese ("Node speed test" residue). Reading the
 * engine's recorded source first keeps the round-trip language-neutral.
 * Returns null when the element carries no translatable text of its own.
 * Known limitation: origText is keyed by node object (WeakMap), so nodes
 * cloned from already-translated DOM (innerHTML/textContent copies) carry no
 * record and fall through to the textContent fallback; no current caller
 * hits that path.
 */
export function srcText(el) {
  if (!el) return null;
  let found = null;
  walkText(el, (node) => {
    // 有意不早退: walkText 回调无 break 语义, 单按钮子树极小, 走完全树成本可忽略。
    if (found) return;
    const o = origText.get(node);
    if (o != null) {
      found = o;
      return;
    }
    if (CJK.test(node.data)) found = node.data;
  });
  return found;
}

function updateButton() {
  const btn = document.getElementById("langBtn");
  if (!btn) return;
  const zh = lang === "zh";
  btn.textContent = zh ? "EN" : "中";
  btn.setAttribute("aria-label", zh ? "Switch to English" : "Switch to Chinese");
  btn.setAttribute("title", zh ? "Switch to English" : "Switch to Chinese");
}

const reduceMotion = () =>
  typeof window !== "undefined" &&
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let pulseTimer = 0;
let fadeTimer = 0;
let swapTimer = 0;
let activeTargets = [];
// 换文延迟期间记录待切换的目标语言: 连点时第二次点击基于「即将生效的
// 语言」翻转, 而不是基于还没换过去的旧语言 (否则连点等于只切一次)。
let pendingLang = "";

/**
 * Collect every currently visible content surface (dashboard main, floating nav,
 * auth views, footer, open dialogs) so language switching transitions cohesively
 * instead of dipping only #workspace-main while nav/auth snap abruptly.
 */
function transitionTargets() {
  if (typeof document === "undefined") return [];
  const list = [];
  const add = (el) => {
    if (el && !el.classList?.contains("hidden") && !list.includes(el)) list.push(el);
  };
  const dash = document.getElementById("view-dash");
  if (dash && !dash.classList?.contains("hidden")) {
    add(document.getElementById("workspace-main"));
    add(document.getElementById("dash-nav"));
  } else {
    add(document.getElementById("view-login"));
    add(document.getElementById("view-setup"));
  }
  if (typeof document.querySelector === "function") {
    add(document.querySelector(".footer"));
  }
  if (typeof document.querySelectorAll === "function") {
    document.querySelectorAll("dialog[open]").forEach(add);
  }
  return list;
}

function clearDipping() {
  for (const el of activeTargets) el.classList?.remove("zp-dipping");
  activeTargets = [];
}

/**
 * User-initiated switch transition: elastic glass press on the button plus a
 * cohesive soft-focus breath across all visible surfaces (440ms keyframes).
 * Text swaps during the calm 32%–46% valley (~155ms) so width/wrap changes and
 * glass-lens resizes settle invisibly before refocusing.
 */
function animateSwitch(btn, swap) {
  if (typeof window === "undefined" || typeof document === "undefined") {
    swap();
    return;
  }
  if (reduceMotion()) {
    swap();
    return;
  }
  if (btn) {
    btn.classList.remove("zp-pulse");
    void btn.offsetWidth; // restart the keyframes on rapid re-clicks
    btn.classList.add("zp-pulse");
    window.clearTimeout(pulseTimer);
    pulseTimer = window.setTimeout(() => btn.classList.remove("zp-pulse"), 520);
  }
  clearDipping();
  const targets = transitionTargets();
  if (targets.length) {
    activeTargets = targets;
    for (const el of targets) {
      el.classList.remove("zp-dipping");
      void el.offsetWidth; // restart the keyframes on rapid re-clicks
      el.classList.add("zp-dipping");
    }
    const lead = targets[0];
    lead.addEventListener("animationend", clearDipping, { once: true });
    window.clearTimeout(fadeTimer);
    fadeTimer = window.setTimeout(clearDipping, 720);
  }
  window.clearTimeout(swapTimer);
  // 440ms keyframes hold a calm soft-focus valley from 32% (~141ms) to 46% (~202ms);
  // swapping at 155ms hides text reflow and nav pill width adjustment completely.
  swapTimer = window.setTimeout(swap, 155);
}

const mo =
  typeof MutationObserver !== "undefined"
    ? new MutationObserver((muts) => {
        if (lang !== "en") return;
        for (const m of muts) {
          if (m.type === "characterData") {
            translateText(m.target);
          } else if (m.type === "childList") {
            for (const n of m.addedNodes) {
              if (n.nodeType === 3) translateText(n);
              else if (n.nodeType === 1) applyTo(n);
            }
          } else if (m.type === "attributes" && m.target.nodeType === 1) {
            translateAttrs(m.target);
          }
        }
      })
    : null;

export function setLang(next, persist = true) {
  lang = next === "en" ? "en" : "zh";
  if (persist) {
    try {
      localStorage.setItem(LS_KEY, lang);
    } catch {
      // Private mode etc. — the session still works, the choice just won't stick.
    }
  }
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  const root = document.documentElement;
  if (lang === "en") applyTo(root);
  else restoreFrom(root);
  updateButton();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("zp:lang", { detail: { lang } }));
  }
}

function init() {
  let saved = null;
  try {
    saved = localStorage.getItem(LS_KEY);
  } catch {
    saved = null;
  }
  lang = saved === "en" ? "en" : "zh";
  if (document.documentElement) {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    if (lang === "en") applyTo(document.documentElement);
  }
  const btn = document.getElementById("langBtn");
  if (btn)
    btn.addEventListener("click", () => {
      const base = pendingLang || lang;
      const next = base === "zh" ? "en" : "zh";
      pendingLang = next;
      animateSwitch(btn, () => {
        pendingLang = "";
        setLang(next);
      });
    });
  updateButton();
  if (mo && document.documentElement) {
    mo.observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: ATTRS,
    });
  }
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();