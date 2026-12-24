/** ZeroProxy · 升级光幕过渡的逻辑侧。
 *
 *  在线升级完成后, update.js 不再干等 2.5 秒然后 location.reload() 白闪一下,
 *  而是升起一层液态玻璃光幕 (style/veil.css) 遮住重载瞬间:
 *
 *    旧页  veilRise()   升幕 → 停一会儿让用户看清「升级完成」→ 设旗标 → reload
 *    新页  head 内联脚本按旗标给 <html> 挂 .zp-veil-pending, 光幕首屏即在场
 *          (同一形态, 不重播升幕) → initVeil() 稍停 → 溶开 → 清旗标
 *
 *  旗标用 sessionStorage: 它能活过一次 location.reload(), 又不会像 localStorage
 *  那样跨标签页泄漏、也不需要污染 URL。隐私模式下不可用就退回普通重载 —— 顶多
 *  白闪一下, 不影响功能。
 *
 *  两段动画的「切点」都落在光幕全不透明、徽标静止于 scale(1) 的那一刻, 两侧渲染
 *  同一套标记与样式, 所以肉眼看到的是一段连续动画。光环/光池/呼吸是循环动画,
 *  相位在切点处本就对不齐, 但它们足够 ambient, 差几毫秒无人察觉。
 */

const FLAG = "zp-veil";

function veilEl() {
  return document.getElementById("zpVeil");
}

function pending() {
  return document.documentElement.classList.contains("zp-veil-pending");
}

/** 旧页升幕。加 .live 淡入整层, .rise 让徽标/文案弹入。 */
export function veilRise() {
  const v = veilEl();
  if (!v) return;
  v.classList.add("live", "rise");
  document.body.classList.add("zp-veil-locked");
}

/** 新页揭示: 稍停 (让用户看清「升级完成」, 也等 boot 把面板就绪) → 溶开 → 清理。
 *  停留时长与 veil.css 的 .out 动画时长解耦, 改这里即可调节奏。 */
export function veilReveal(holdMs = 800, fadeMs = 640) {
  const v = veilEl();
  if (!v || !pending()) return;
  setTimeout(() => {
    v.classList.add("out");
    setTimeout(() => {
      try { sessionStorage.removeItem(FLAG); } catch (e) { /* 隐私模式 */ }
      document.documentElement.classList.remove("zp-veil-pending");
      v.classList.remove("live", "rise", "out");
      document.body.classList.remove("zp-veil-locked");
    }, fadeMs);
  }, holdMs);
}

/** 新页入口 (main.js 调用): 旗标在场就启动揭示。旗标不在则什么都不做。 */
export function initVeil() {
  if (pending()) veilReveal();
}