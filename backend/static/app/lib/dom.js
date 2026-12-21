/** 基础 DOM / 文案工具 —— 无依赖, 其余模块都从这里取。
 *  `$` 只做 querySelector; `esc`/`escAttr` 是模板串里唯一的转义出口
 *  (所有 innerHTML 模板都必须经过它, 这是这个项目的前端 XSS 边界)。 */
export const $ = (s) => document.querySelector(s);
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const escAttr = esc;

/** 把模板里的 `data-w` / `data-bg` 落成真实样式 (CSSOM)。
 *
 *  为什么不能直接写 `style="width:42%"`: 面板的 `style-src` 已经不再放行
 *  `unsafe-inline`, 模板里的内联 style **会被浏览器拦掉** —— 而失败方式是安静的:
 *  进度条 / 流量条只会停在 CSS 默认的 `width:0` 上, 页面上看不出报错, 得开控制台
 *  才知道。所以宽度与数据驱动的底色改走 CSSOM: 模板只写字面量 (data-w / data-bg),
 *  插入文档后由这里逐个赋值 —— `el.style.*` 是脚本操作样式对象, 不受 style-src 管。
 *
 *  传进来的 root 必须**已经在文档里**, 否则 querySelectorAll 找不到那些条子, 它们
 *  会永远停在 0 宽。 */
export function applyWidths(root) {
  if (!root) return;
  root.querySelectorAll("[data-w]").forEach((el) => {
    el.style.width = el.dataset.w + "%";
    if (el.dataset.bg) el.style.setProperty("background", el.dataset.bg);
  });
}

export function toast(msg, options = {}) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  const persistent = options.persistent || options.kind === "error" || /失败|未完成|待确认|无法|未能|还没|未取得/.test(msg);
  if (persistent) {
    const box = $("#operation-notice");
    if (box) {
      box.classList.remove("hidden");
      $("#operation-notice-text").textContent = msg;
      $("#notice-dismiss").onclick = () => box.classList.add("hidden");
      $("#notice-copy").onclick = () => copyText($("#operation-notice-text").textContent);
    }
  }
  t._h = setTimeout(() => t.classList.remove("show"), persistent ? 8000 : 2400);
}

export async function copyText(text) {
  if (typeof text !== "string" || !text) {
    toast("没有可复制的内容，请刷新后重试", { kind: "error" });
    return false;
  }
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const focused = document.activeElement;
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.readOnly = true;
    ta.tabIndex = -1;
    ta.setAttribute("aria-label", "待复制内容");
    ta.style.position = "fixed";
    ta.style.insetInlineStart = "-10000px";
    let copied = false;
    try {
      (document.querySelector("dialog[open]") || document.body).appendChild(ta);
      ta.select();
      copied = document.execCommand("copy");
    } catch (error) { /* Report failure below; never claim an unverified copy. */ }
    finally {
      ta.remove();
      if (focused?.isConnected) focused.focus({ preventScroll: true });
    }
    if (!copied) {
      toast("复制失败，请手动选择并复制内容", { kind: "error" });
      return false;
    }
  }
  toast("已复制");
  const activeBtn = document.activeElement;
  if (activeBtn && activeBtn.tagName === "BUTTON" && activeBtn.classList.contains("btn") && !activeBtn.dataset.copyLock) {
    const prev = activeBtn.textContent;
    if (prev && prev.includes("复制")) {
      activeBtn.dataset.copyLock = "1";
      activeBtn.classList.add("copied");
      activeBtn.textContent = "✓ 已复制";
      setTimeout(() => {
        activeBtn.classList.remove("copied");
        if (activeBtn.textContent === "✓ 已复制") activeBtn.textContent = prev;
        delete activeBtn.dataset.copyLock;
      }, 1400);
    }
  }
  return true;
}

/* ---------------- 视图路由 ---------------- */
export function show(id) {
  ["view-setup", "view-login", "view-dash"].forEach((v) => $("#" + v).classList.add("hidden"));
  $("#" + id).classList.remove("hidden");
  document.body.dataset.view = id;
  const skip = $(".skip-link");
  if (skip) {
    skip.href = id === "view-dash" ? "#workspace-title" : id === "view-setup" ? "#setup-title" : "#login-title";
    skip.textContent = id === "view-dash" ? "跳到工作区" : "跳到表单";
  }
  // 视图一旦选好, 首屏那句"正在连接面板…"就撤掉 (它在等 /api/status 的那段时间里顶着)
  const boot = $("#bootNote");
  if (boot) boot.classList.add("hidden");
}

/** 把某个板块滚到眼前, 并短暂高亮一下。
 *
 *  头部的「一键诊断」「检查更新」结果都落在下方卡片里 —— 不滚过去的话, 用户只看到
 *  按钮文字变了一下, 得自己翻找。这一步替他带路。
 *  已经完整可见的板块不动页面 (例如卡片自己的按钮触发时), 只高亮, 免得白跳一下。
 *  平滑滚动尊重 prefers-reduced-motion —— 该媒体查询管不到 behavior:"smooth"。 */
export function revealSection(sel) {
  const el = typeof sel === "string" ? document.querySelector(sel) : sel;
  if (!el) return;
  document.dispatchEvent(new CustomEvent("zp:reveal-section", { detail: el }));
  const box = el.getBoundingClientRect();
  const fullyVisible = box.top >= 0 && box.bottom <= window.innerHeight;
  if (!fullyVisible) {
    el.scrollIntoView({
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "start",
    });
  }
  el.classList.remove("flash");
  void el.offsetWidth;          // 强制重排, 让动画被连续触发时也能重放
  el.classList.add("flash");
  setTimeout(() => el.classList.remove("flash"), 1500);
}
