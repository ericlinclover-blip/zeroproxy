/** 弹窗层: 确认框 + 二维码。不再有 .modal-mask 的显隐开关 —— 两个 <dialog> 由
 *  浏览器托管, 这里只同步 `.hidden` 状态并处理各自的清理 (二维码不留在内存里,
 *  待确认动作不残留)。openConfirm / openQr 供其余视图调用。 */
import { $, copyText } from "./dom.js";

/* ---------------- 原生 <dialog> 开关 ----------------
 * showModal() / close() 把焦点陷阱、Esc 关闭、关闭后焦点回到原处、背景 inert 都交给浏览器,
 * 不再需要手写的 keydown 监听和 div 遮罩。
 * `.hidden` 与 [open] 双向同步: 回归脚本按 `.hidden` 断言, 同时它是 CSS 的兜底状态
 * (dialog 一旦被写成 display:grid 就盖掉了 UA 的 display:none, 靠它收口)。 */
export function openDialog(sel) {
  const el = $(sel);
  if (!el || el.open) return;
  el.classList.remove("hidden");
  el.showModal();
}
export function closeDialog(sel) {
  const el = $(sel);
  if (!el) return;
  if (el.open) el.close();
  el.classList.add("hidden");     // 同步收口, 不等 close 事件
}

/* 通用确认弹窗: 代替浏览器原生 confirm(), 好把"会做什么 / 不动什么"写清楚 */
let confirmAction = null;
export function openConfirm({ title, html, okLabel, onOk }) {
  $("#confirm-title").textContent = title;
  $("#confirm-body").innerHTML = html;
  $("#confirm-ok").textContent = okLabel || "确定";
  confirmAction = onOk;
  openDialog("#confirm-mask");
}
export function closeConfirm() {
  closeDialog("#confirm-mask");
  confirmAction = null;
}
$("#confirm-cancel").onclick = closeConfirm;
$("#confirm-ok").onclick = async () => {
  const fn = confirmAction;
  closeConfirm();
  if (fn) await fn();
};

/* ---------------- 二维码弹窗 ----------------
 * 以前的弹窗把整条 vless:// 链接当副标题铺在卡片里: 长链接不换行, 直接顶出卡片
 * 右边被裁掉, 位图二维码被缩到 260px 又糊成一团。现在: 标题下只放一句人话摘要,
 * 二维码走 SVG (无级缩放), 完整链接单独一行截断显示 + 一键复制, 另配保存 PNG。 */
export const SUB_FMT_LABEL = { base64: "Base64", clash: "Clash", singbox: "sing-box" };
let qrState = { link: "", png: "", file: "" };

/* 订阅链接的路径里带着订阅令牌 (/sub/<32 位 token>) —— 整条明文铺出来, 隔着一个
 * 屏幕都能把令牌抄走。默认只打码令牌段, 点击切换显示/隐藏; 复制与二维码仍然
 * 用完整链接 (qrState.link 不打码, 打码只发生在展示层)。
 * 域名部署时面板挂在 /panel 等子路径下, 链接形如 https://域名/panel/sub/<token>
 * —— 旧正则只匹配无子路径形态, 线上正是因此不打码。前缀泛化为任意路径段,
 * 惰性匹配取最早的 /sub/ 段。令牌锚定为最后一个路径段 (后面只允许查询串):
 * 路径里出现多个 /sub/ 时 (如 /a/sub/b/TOKEN), 不锚定会把 b 当令牌打码、
 * 真令牌明文漏出 —— 锚定后这类形态整体不打码, 宁可不打码也不打错段。
 * 后端实际只发出 /sub/<token>[?query] 与 /c/sub/<设备>[?query] 两种形态, 锚定不影响。 */
const SUB_TOKEN_RE = /^(https?:\/\/[^/?#]+(?:\/[^/?#]+)*?\/sub\/)([A-Za-z0-9_-]+)(\?[^\s]*)?$/;
export function maskSubToken(link) {
  const m = SUB_TOKEN_RE.exec(String(link || ""));
  if (!m) return String(link || "");
  const token = m[2];
  const masked = token.length <= 10
    ? "•".repeat(token.length)
    : `${token.slice(0, 4)}${"•".repeat(8)}${token.slice(-4)}`;
  return m[1] + masked + (m[3] || "");
}

export function openQr({ title, sub, link, svg, png, file }) {
  $("#qr-title").textContent = title;
  $("#qr-sub").textContent = sub || "手机 App 扫码导入";
  $("#qr-img").src = svg;
  const full = String(link || "");
  const shown = maskSubToken(full);
  const maskable = shown !== full;
  const linkEl = $("#qr-link");
  linkEl.textContent = shown;
  linkEl.title = maskable ? "订阅令牌已打码 — 点击显示完整链接" : full;
  linkEl.classList.toggle("masked", maskable);
  // 每次打开重置切换状态: maskable 决定点击是否有意义, revealed 记录当前是否已展开。
  linkEl.dataset.maskable = maskable ? "1" : "0";
  linkEl.dataset.revealed = "0";
  qrState = { link: full, png, file: file || "zeroproxy-qr.png" };
  openDialog("#qr-mask");
}

export function closeQr() {
  closeDialog("#qr-mask");
  $("#qr-img").removeAttribute("src");   // 关闭后别把二维码留在内存里
}

/* 打码的订阅链接点击切换显示/隐藏 (双向: 再点一次收回打码); 复制与二维码始终
 * 用完整链接。不可打码的链接 (无 /sub/<token> 形态) dataset.maskable=0, 点击无效果。
 * .masked class 只承载指针 affordance, 展开后也不摘 (仍然可点)。 */
$("#qr-link").onclick = () => {
  const el = $("#qr-link");
  if (el.dataset.maskable !== "1") return;
  const revealed = el.dataset.revealed === "1";
  el.dataset.revealed = revealed ? "0" : "1";
  el.textContent = revealed ? maskSubToken(qrState.link) : qrState.link;
  el.title = revealed
    ? "订阅令牌已打码 — 点击显示完整链接"
    : "订阅链接已显示 — 点击打码";
};

$("#qr-copy").onclick = () => copyText(qrState.link);
$("#qr-save").onclick = () => {
  const a = document.createElement("a");
  a.href = qrState.png;
  a.download = qrState.file;
  document.body.appendChild(a);
  a.click();
  a.remove();
};
$("#qr-close").onclick = closeQr;

/* 两个弹窗共用的收尾: Esc / 点遮罩 / close() 都会触发 close 事件 —— 统一把 .hidden
 * 补回去并做各自的清理 (二维码不留在内存里, 待确认动作不残留)。原来这两件事各由一段
 * 全局 keydown + 一段遮罩 onclick 完成, 现在浏览器负责 Esc 与遮罩, 只留这一处。 */
[["#qr-mask", () => $("#qr-img").removeAttribute("src")],
 ["#confirm-mask", () => { confirmAction = null; }],
 ["#find-mask", () => {}]].forEach(([sel, cleanup]) => {
  const el = $(sel);
  // cancel 在 Esc 的按键处理里同步触发, close 是随后排队的一个任务 —— 两个都挂上:
  // 前者保证"按下 Esc 的那一刻状态就已经对", 后者覆盖 close() 与点遮罩。
  el.addEventListener("cancel", () => { el.classList.add("hidden"); cleanup(); });
  el.addEventListener("close", () => {
    // A queued close event may belong to a previous opening of this dialog.
    if (el.open) return;
    el.classList.add("hidden"); cleanup();
  });
  el.addEventListener("click", (e) => { if (e.target === el) el.close(); });   // 点遮罩 = 关闭
});
