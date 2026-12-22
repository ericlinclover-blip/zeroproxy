/**
 * v5.2.3: 陈旧页面自检 (stale-page freshness check)。
 *
 * 面板会在用户背后升级 (面板内一键更新, 或 VPS 上跑 upgrade.sh)。升级前就
 * 打开的标签页内存里还是旧 JS/CSS —— 用户点新功能的按钮「没反应」, 而页面
 * 不会给出任何解释。本模块把页面自身版本 (烙在带版本号的 /static/vX.Y.Z/
 * 资源地址里) 与服务器 /api/info 比对, 不一致时给出「点击刷新」提示。
 *
 * 检查时机: 启动后 8s 一次、标签页重新可见时、以及打开期间每 90s 一次。
 * 提示可点 (整条刷新) 或关闭 (关闭后不再打扰, 下次检查重新出现)。
 * 未带版本号的开发环境 (URL 里没有 /vX.Y.Z/) 直接跳过, 不误报。
 */

/** 从资源 URL 中提取版本号 (/static/v5.2.2/app/... → "5.2.2")。 */
export function versionFromUrl(url) {
  const m = /\/v(\d+\.\d+\.\d+)\//.exec(String(url || ""));
  return m ? m[1] : "";
}

export const PAGE_VERSION = versionFromUrl(import.meta.url);

let serverVersion = "";
let promptEl = null;
let dismissed = false;

function renderPrompt() {
  if (promptEl || dismissed || !serverVersion || serverVersion === PAGE_VERSION) return;
  promptEl = document.createElement("div");
  promptEl.className = "zp-update-toast";
  promptEl.setAttribute("role", "status");

  const text = document.createElement("span");
  text.textContent = `面板已更新到 v${serverVersion} · 点击刷新`;

  const close = document.createElement("button");
  close.className = "zp-update-toast-close";
  close.type = "button";
  close.textContent = "×";
  close.setAttribute("aria-label", "知道了");
  close.addEventListener("click", (e) => {
    e.stopPropagation();
    dismissed = true;
    if (promptEl) promptEl.remove();
    promptEl = null;
  });

  promptEl.addEventListener("click", () => location.reload());
  promptEl.append(text, close);
  document.body.appendChild(promptEl);
  requestAnimationFrame(() => {
    if (promptEl) promptEl.classList.add("show");
  });
}

async function check() {
  if (!PAGE_VERSION || document.hidden) return;
  try {
    const r = await fetch("/api/info", { headers: { accept: "application/json" } });
    if (!r.ok) return;
    const j = await r.json();
    if (typeof j.version === "string" && j.version && j.version !== PAGE_VERSION) {
      serverVersion = j.version;
      renderPrompt();
    }
  } catch {
    // 离线 / 服务重启中: 静默, 等下一次检查
  }
}

export function startFreshnessCheck() {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  window.setTimeout(check, 8000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) check();
  });
  window.setInterval(check, 90000);
}