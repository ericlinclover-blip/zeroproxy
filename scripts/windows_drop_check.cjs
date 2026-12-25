/**
 * 拖放遮罩修复验证 (2026-12-26):
 *   1. CSS 级联修复 —— hidden 属性压得住 display:flex (6 个元素逐一验证);
 *   2. 拖拽全环 —— drag-enter/over/leave/drop 经 Tauri stub 模拟;
 *   3. 看门狗 —— drag-leave 缺席时 (WebView2 已知行为) 800ms 静默收幕;
 *   4. blur 收幕;
 *   5. Esc 即时收幕 (不等看门狗);
 *   6. toast 4.2s 后真正消失 (同根因修复)。
 * 用真实 ui/index.html + ui/styles.css + ui/app.js (file://), 非复刻片段。
 */
const path = require("path");
for (const extra of (process.env.ZP_NODE_PATH || "").split(path.delimiter)) {
  if (extra && !module.paths.includes(extra)) module.paths.push(extra);
}
const { chromium } = require("playwright");

const UI = "/Users/eric/Desktop/sbpn/zeroproxy/windows/ui";
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`  ${ok ? "✓" : "✗"} ${name}${detail ? " — " + detail : ""}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch(
    process.env.ZP_CHROME_PATH ? { executablePath: process.env.ZP_CHROME_PATH } : {}
  );
  const page = await browser.newPage();

  // Tauri stub: 捕获 listen 回调 + 记录 invoke。必须在 app.js 之前注入。
  await page.addInitScript(() => {
    window.__tauriHandlers = {};
    window.__tauriInvokes = [];
    window.__TAURI__ = {
      core: {
        invoke: async (cmd, args) => {
          window.__tauriInvokes.push({ cmd, args });
          return null;
        },
      },
      event: {
        listen: (name, cb) => {
          window.__tauriHandlers[name] = cb;
          return Promise.resolve(() => {});
        },
      },
    };
  });

  await page.goto("file://" + path.join(UI, "index.html"));
  await page.waitForTimeout(300); // 等 DOMContentLoaded boot 完成

  const vis = (id) =>
    page.evaluate((el) => {
      const e = document.getElementById(el);
      const cs = getComputedStyle(e);
      return { display: cs.display, h: e.offsetHeight, hiddenAttr: e.hidden };
    }, id);

  // ── 1. 初始态: 6 个 hidden 元素全部不可见 ──
  const hiddenEls = ["drop-overlay", "toast", "update-banner", "paste-row", "connected-capsule", "standby-pill"];
  for (const id of hiddenEls) {
    const v = await vis(id);
    check(`初始 hidden 生效: #${id}`, v.display === "none" && v.h === 0, JSON.stringify(v));
  }

  // ── 2. CSS 开关: hidden=false 可见 / hidden=true 不可见 ──
  await page.evaluate(() => { document.getElementById("drop-overlay").hidden = false; });
  let v = await vis("drop-overlay");
  check("drag-enter 语义: hidden=false → 可见", v.display === "flex" && v.h > 0, JSON.stringify(v));
  await page.evaluate(() => { document.getElementById("drop-overlay").hidden = true; });
  v = await vis("drop-overlay");
  check("drag-leave 语义: hidden=true → 不可见 (修复前卡死点)", v.display === "none" && v.h === 0, JSON.stringify(v));

  // ── 3. 拖拽全环 (Tauri 事件经 stub 触发) ──
  const fire = (name, ev) =>
    page.evaluate(([n, e]) => {
      const cb = window.__tauriHandlers[n];
      if (!cb) throw new Error("handler 未注册: " + n);
      cb(e || {});
    }, [name, ev]);

  await fire("tauri://drag-enter");
  v = await vis("drop-overlay");
  check("drag-enter → 遮罩出现", v.hiddenAttr === false && v.h > 0, JSON.stringify(v));

  await fire("tauri://drag-over");
  v = await vis("drop-overlay");
  check("drag-over → 遮罩保持", v.hiddenAttr === false, JSON.stringify(v));

  // 看门狗: 1.1s 无 drag-over (模拟 drag-leave 缺席) → 应收幕
  await sleep(1100);
  v = await vis("drop-overlay");
  check("看门狗: drag-over 静默 800ms → 遮罩自动收起 (drag-leave 缺席兜底)", v.hiddenAttr === true && v.h === 0, JSON.stringify(v));

  // drag-drop 全环: enter → drop → 收幕 + pair_from_path 被调用
  await page.evaluate(() => { window.__tauriInvokes.length = 0; });
  await fire("tauri://drag-enter");
  await fire("tauri://drag-drop", { payload: { paths: ["C:\\Users\\eric\\Downloads\\pair.zpconnect"] } });
  await sleep(150);
  v = await vis("drop-overlay");
  const invokes = await page.evaluate(() => window.__tauriInvokes.map((i) => i.cmd));
  const dropArgs = await page.evaluate(() => {
    const i = window.__tauriInvokes.find((x) => x.cmd === "pair_from_path");
    return i ? i.args : null;
  });
  check("drag-drop → 遮罩收起", v.hiddenAttr === true && v.h === 0, JSON.stringify(v));
  check("drag-drop → pair_from_path 被调用", invokes.includes("pair_from_path"), JSON.stringify(invokes));
  check("drag-drop → 路径透传", dropArgs && dropArgs.path === "C:\\Users\\eric\\Downloads\\pair.zpconnect", JSON.stringify(dropArgs));

  // drag-leave 正常路径
  await fire("tauri://drag-enter");
  await fire("tauri://drag-leave");
  v = await vis("drop-overlay");
  check("drag-leave → 遮罩收起 (正常路径)", v.hiddenAttr === true && v.h === 0, JSON.stringify(v));

  // blur 兜底
  await fire("tauri://drag-enter");
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  v = await vis("drop-overlay");
  check("窗口 blur → 遮罩收起 (拖拽中失焦兜底)", v.hiddenAttr === true && v.h === 0, JSON.stringify(v));

  // Esc 即时收幕 (2026-12-26 春丽真机反馈: 不等 800ms 看门狗)
  await fire("tauri://drag-enter");
  await page.evaluate(() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })));
  v = await vis("drop-overlay");
  check("Esc → 遮罩即时收起 (不等看门狗)", v.hiddenAttr === true && v.h === 0, JSON.stringify(v));

  // ── 4. toast 生命周期 (同根因: hidden 修复后 4.2s 真消失) ──
  await page.evaluate(() => showToast("修复验证 toast"));
  await sleep(100);
  v = await vis("toast");
  check("showToast → toast 可见", v.hiddenAttr === false && v.h > 0, JSON.stringify(v));
  await sleep(4600);
  v = await vis("toast");
  check("4.2s 后 toast 真正消失 (修复前胶囊常驻)", v.display === "none" && v.h === 0, JSON.stringify(v));

  await browser.close();

  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} 通过`);
  process.exit(failed.length ? 1 : 0);
})().catch((e) => {
  console.error("验证脚本异常:", e);
  process.exit(1);
});