from __future__ import annotations  # noqa: D100, I001
from typing import Any

import os
import re
import shutil
import subprocess


def _cut(text: str, start: str, end: str, what: str) -> str:
    """从 text 截出 [start 锚点, end 锚点) 的源码切片; 锚点失效时报明确错误。.

    截出来的是测试要「真跑」的源码片段 (不复制逻辑, 直接抽被测文件)。上游格式
    微调 (引号/换行/函数顺序) 会让锚点找不到 —— 报错应告诉维护者哪个锚点失效了,
    而不是裸 ValueError / 空切片导致的 node ReferenceError。
    """
    try:
        i = text.index(start)
        j = text.index(end, i)
    except ValueError:
        msg = (
            f"测试切片锚点失效 ({what}): 源码里找不到 {start!r} 或其后的 {end!r} —— "
            "若只是格式微调, 请同步更新本测试的切片锚点"
        )
        raise AssertionError(msg) from None
    return text[i:j]


def test_apply_strip_creates_its_initial_structure(tmp_path: Any) -> Any:  # noqa: ANN401
    """The first background-job render must work while #apply-strip is empty."""
    jobs_js = os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "static", "app", "lib", "jobs.js"),  # noqa: PTH118, PTH120
    )
    script = tmp_path / "apply-strip.mjs"
    script.write_text(
        """
import { pathToFileURL } from "node:url";

const classes = new Set(["hidden"]);
const ico = { textContent: "" };
const grow = { innerHTML: "" };
const banner = { className: "", innerText: "" };
const box = {
  dataset: {},
  classList: {
    add(name) { classes.add(name); },
    remove(name) { classes.delete(name); },
  },
  querySelector(sel) {
    if (!box.innerHTML) return null;
    if (sel === ".banner") return banner;
    if (sel === ".ico") return ico;
    if (sel === ".grow") return grow;
    return null;
  },
  querySelectorAll() { return []; },
  set innerHTML(value) {
    box._html = value;
    if (value.includes("class=\\"banner")) {
      banner.innerText = value;
      banner.className = /class=\\"banner ([^\\"]+)/.exec(value)?.[1] || "";
    }
  },
  get innerHTML() { return box._html || ""; },
};

globalThis.document = {
  querySelector(sel) { return sel === "#apply-strip" ? box : null; },
};

const jobs = await import(pathToFileURL(process.argv[2]).href);
jobs.renderApplyStrip({
  state: "running", kind: "apply", index: 2, total: 7, current: "生成配置",
});
console.log(JSON.stringify({
  hidden: classes.has("hidden"),
  grow: grow.innerHTML,
  banner: banner.className,
}));
""",
        encoding="utf-8",
    )
    node_bin = shutil.which("node") or next((p for p in ("/usr/local/bin/node", "/opt/homebrew/bin/node") if os.path.exists(p)), "node")  # noqa: PTH110
    proc = subprocess.run(  # noqa: S603
        [node_bin, str(script), jobs_js],
        capture_output=True,
        text=True,
        timeout=20,
    check=False)
    assert proc.returncode == 0, proc.stderr  # noqa: S101
    assert '"hidden":false' in proc.stdout  # noqa: S101
    assert '"banner":"banner info"' in proc.stdout  # noqa: S101
    assert "正在应用配置" in proc.stdout  # noqa: S101
    assert 'class=\\"bar live\\"' in proc.stdout  # noqa: S101


def test_router_luci_app_drop_handler_syntax_and_behavior() -> Any:  # noqa: ANN401
    """验证路由器管理界面 app.js 具有移除路线订阅的流畅交互逻辑：.

    1. 包含 [data-drop] 事件监听
    2. 移除前有确认弹窗
    3. 点击后将按钮文本改为'正在移除…'并禁用防重复提交
    4. 具有平滑卡片过渡动画与 unesc 反转义处理
    5. 失败时能够捕获错误、toast 真实原因并复原按钮与卡片.
    .
    """
    app_js_path = os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "zeroproxy", "client", "luci", "app.js"),  # noqa: PTH118, PTH120
    )
    with open(app_js_path, encoding="utf-8") as f:  # noqa: PTH123
        src = f.read()

    # 1. 语法检查
    node_bin = shutil.which("node") or next((p for p in ("/usr/local/bin/node", "/opt/homebrew/bin/node") if os.path.exists(p)), "node")  # noqa: PTH110
    proc = subprocess.run([node_bin, "-c", app_js_path], capture_output=True, text=True, check=False)  # noqa: S603
    assert proc.returncode == 0, f"app.js 语法错误: {proc.stderr}"  # noqa: S101

    # 2. 交互逻辑断言
    assert "[data-drop]" in src  # noqa: S101
    assert "正在移除…" in src  # noqa: S101
    assert "call('drop'" in src or 'call("drop"' in src  # noqa: S101
    assert "srvEl.style.transition" in src  # noqa: S101
    assert "unesc(r.message" in src  # noqa: S101



# ---------------------------------------------------------------- 静态断言
# 这些不依赖浏览器/网络: 面板是零构建的原生 ES 模块, 用源码约定就能钉住
# "字段有没有被消费 / 有没有引入内联样式 / 备份是否还是 GET / 脚本会不会泄漏进程"。

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))  # noqa: PTH118, PTH120
STATIC = os.path.join(ROOT, "backend", "static")  # noqa: PTH118
APP = os.path.join(STATIC, "app")  # noqa: PTH118
SCRIPTS = os.path.join(ROOT, "scripts")  # noqa: PTH118


def _read(path: Any) -> Any:  # noqa: ANN401
    with open(path, encoding="utf-8") as f:  # noqa: PTH123
        return f.read()


def _node_bin() -> Any:  # noqa: ANN401
    return shutil.which("node") or next(
        (p for p in ("/usr/local/bin/node", "/opt/homebrew/bin/node") if os.path.exists(p)), None,  # noqa: PTH110
    )


def _es_module_ok(path: Any) -> Any:  # noqa: ANN401
    """用 node --check 解析一个原生 ES 模块 (stdin + module 模式)。."""
    node_bin = _node_bin()
    if not node_bin:  # 本机没有 node 时只跑静态断言, 不把"缺工具"当成失败
        return True, "node 不可用"
    with open(path, "rb") as f:  # noqa: PTH123
        source = f.read()
    proc = subprocess.run(  # noqa: S603
        [node_bin, "--input-type=module", "--check"], input=source, capture_output=True,
    check=False)
    return proc.returncode == 0, proc.stderr.decode("utf-8", "replace")


def test_static_has_no_backup_files() -> Any:  # noqa: ANN401
    """4 个 .js.bak 会把旧代码随 /static 匿名分发 (P3 发布卫生), 必须删干净。."""
    leftovers = []
    for base, _dirs, files in os.walk(STATIC):
        for name in files:
            if ".bak" in name:
                leftovers.append(os.path.relpath(os.path.join(base, name), ROOT))  # noqa: PERF401, PTH118
    assert leftovers == []  # noqa: S101


def test_chain_view_surfaces_pin_repair_state() -> Any:  # noqa: ANN401
    """链式视图必须消费 pin 字段并给出明确的重新配对指引 (不得静默)。."""
    src = _read(os.path.join(APP, "views", "chain.js"))  # noqa: PTH118
    for field in ("pin_ok", "needs_repair", "exit_pin", "pin_mismatch"):
        assert field in src, f"chain.js 没有消费后端字段 {field}"  # noqa: S101
    assert "重新配对" in src  # noqa: S101
    # 用户能看到的解释: 客户端那条 "no certificate matches the pinned hash"
    assert "no certificate matches the pinned hash" in src  # noqa: S101
    # 复用现有 banner / badge 组件 (红/黄提示), 不新增内联 style
    assert "banner bad" in src  # noqa: S101
    assert "badge hysteria" in src  # noqa: S101
    assert 'style="' not in src  # noqa: S101


def test_chain_pin_fields_are_escaped() -> Any:  # noqa: ANN401
    """服务器字段进 innerHTML 前必须经过 esc/escAttr (前端 XSS 边界)。."""
    src = _read(os.path.join(APP, "views", "chain.js"))  # noqa: PTH118
    # exit_pin 的展示值先转成字符串再 esc (pin 是服务器下发字符串, 展示前必须转义)
    assert "esc(pin" in src or "esc(String((c && c.exit_pin)" in src  # noqa: S101
    assert "esc(e.host)" in src and "escAttr(e.id)" in src  # noqa: PT018, S101


def test_clients_view_distinguishes_downloaded_and_applied() -> Any:  # noqa: ANN401
    """"已下载"不能冒充"已应用": 两个 rev 字段都要消费, 且沿用现有 badge 体系。."""
    src = _read(os.path.join(APP, "views", "clients.js"))  # noqa: PTH118
    assert "downloaded_rev" in src  # noqa: S101
    assert "applied_rev" in src  # noqa: S101
    assert "已下载未应用" in src  # noqa: S101
    assert "配置已应用" in src  # noqa: S101
    assert "badge hysteria" in src and "badge trojan" in src  # noqa: PT018, S101
    assert 'style="' not in src  # noqa: S101


def test_backup_ui_uses_post_and_optional_encryption() -> Any:  # noqa: ANN401
    """备份从 GET 跳转改成 POST: 口令走请求头, 不留在 URL / 历史 / access log。."""
    src = _read(os.path.join(APP, "views", "traffic.js"))  # noqa: PTH118
    # 旧实现是按钮 onclick 里直接 window.location.href = "/api/backup"; 不许回来
    assert "backupBtn.onclick = () => { window.location.href" not in src  # noqa: S101
    assert 'fetch("/api/backup"' in src  # noqa: S101
    assert 'method: "POST"' in src  # noqa: S101
    assert "X-ZP-Passphrase" in src  # noqa: S101
    assert "encrypt" in src and "encrypt=1" in src  # noqa: PT018, S101
    # 导出前先弹确认框 (含可选口令), 并写明备份等价 root
    assert "#backup-pass" in src  # noqa: S101
    assert "等价于拿到这台服务器的 root" in src  # noqa: S101
    # 后端要求加密口令 >= 8 位 (备份等价 root); 前端先挡一次, 不把 400 留给用户踩
    assert "passphrase.length < 8" in src  # noqa: S101
    # 恢复接受原文件 (后端自动识别加密), 加密包用字节上传 + 口令头  # noqa: ERA001
    assert "file.arrayBuffer()" in src  # noqa: S101
    assert "#restore-pass" in src  # noqa: S101
    assert 'style="' not in src  # noqa: S101


def test_session_revoke_goes_through_open_confirm() -> Any:  # noqa: ANN401
    """踢出 / 退出本机会话不可恢复, 与其它危险按钮一致: 点击先弹确认再发 DELETE。."""
    src = _read(os.path.join(APP, "views", "panel.js"))  # noqa: PTH118
    # 渲染模板带 data-revoke-self: handler 据此区分「退出本机」与「踢出」两套确认文案
    assert 'data-revoke-self="${item.current ? "1" : ""}"' in src  # noqa: S101
    seg = src.split("[data-revoke-sid]")[1].split("const rotateBtn")[0]
    assert "openConfirm({" in seg  # noqa: S101
    assert seg.index("openConfirm({") < seg.index('method: "DELETE"')  # noqa: S101
    assert 'btn.dataset.revokeSelf === "1"' in seg  # noqa: S101


def test_update_result_card_has_scoped_selector() -> Any:  # noqa: ANN401
    """升级结果卡单独包一层: `.banner` 不能再被"远端版本源不可达"那条 info 条抢答。."""
    upd = _read(os.path.join(APP, "views", "update.js"))  # noqa: PTH118
    assert 'id="update-result"' in upd  # noqa: S101
    browser = _read(os.path.join(SCRIPTS, "browser_check.cjs"))  # noqa: PTH118
    assert "#update-result .banner" in browser  # noqa: S101
    assert "#update-body .banner" not in browser  # noqa: S101


def test_bootstrap_token_is_scrubbed_from_url() -> Any:  # noqa: ANN401
    """引导令牌 / handoff / 预填用户名用完即 replaceState 清掉, 不留在地址栏与历史。."""
    src = _read(os.path.join(APP, "views", "dashboard.js"))  # noqa: PTH118
    assert 'params.get("token")' in src  # noqa: S101
    assert 'params.get("handoff")' in src  # noqa: S101
    assert 'params.get("user")' in src  # noqa: S101
    assert 'history.replaceState(null, "", location.pathname)' in src  # noqa: S101
    # 读取令牌后必须先清理再继续走网络请求 (顺序: replaceState 在 api(/api/session/handoff) 之前)
    boot = src[src.index("export async function boot()"):]
    assert boot.index("history.replaceState") < boot.index('api("/api/session/handoff"')  # noqa: S101


def test_static_avoids_inline_style_and_inline_handlers() -> Any:  # noqa: ANN401
    """CSP 是 style-src 'self': 内联 style 会被浏览器静默拦掉, 约定走 data-w + CSSOM。."""
    offenders = []
    inline_handler = re.compile(r'\s(on[a-z]+)="')

    def _code_only(source: Any) -> Any:  # noqa: ANN401
        """去掉注释行: dom.js 的说明里会出现 `style="…"` 字样 (不是真的内联样式)。."""
        return "\n".join(
            line
            for line in source.splitlines()
            if not line.lstrip().startswith(("*", "//", "/*"))
        )

    for base, _dirs, files in os.walk(APP):
        for name in files:
            if not name.endswith(".js"):
                continue
            path = os.path.join(base, name)  # noqa: PTH118
            src = _code_only(_read(path))
            if 'style="' in src or inline_handler.search(src):
                offenders.append(os.path.relpath(path, ROOT))
    assert offenders == []  # noqa: S101


def test_browser_scripts_require_playwright_before_spawning() -> Any:  # noqa: ANN401
    """缺 playwright 时必须退出 1 且不留面板子进程 (P1-5 / P2-14)。."""
    for name in ("browser_check.cjs", "clients_check.cjs", "geo_slow_check.cjs"):
        src = _read(os.path.join(SCRIPTS, name))  # noqa: PTH118
        assert 'require("playwright")' in src, name  # noqa: S101
        assert src.index('require("playwright")') < src.index("spawn("), (  # noqa: S101
            f"{name}: require(playwright) 必须在 spawn 面板之前"
        )
        assert "stopServer" in src, f"{name}: 需要统一的子进程收尸函数"  # noqa: S101
        assert "await stopServer()" in src, f"{name}: finally / catch 里必须收掉面板进程"  # noqa: S101
    # router_ui_check 没有子进程, 但同样有"起模拟服务之后才 require"的泄漏路径
    src = _read(os.path.join(SCRIPTS, "router_ui_check.cjs"))  # noqa: PTH118
    assert src.index('require("playwright")') < src.index("makeMock()")  # noqa: S101


def test_browser_scripts_scope_selectors_to_result_containers() -> Any:  # noqa: ANN401
    """选择器必须限定容器: 升级卡的 .banner 与页面其它板块同名, .mini-card 同理由。."""
    browser = _read(os.path.join(SCRIPTS, "browser_check.cjs"))  # noqa: PTH118
    assert "#update-result .banner" in browser  # noqa: S101
    assert "#update-body .banner" not in browser  # noqa: S101
    # 备份接口已改 POST
    assert "request.get(`${base}/api/backup`)" not in browser  # noqa: S101
    assert "request.post(`${base}/api/backup" in browser  # noqa: S101
    clients = _read(os.path.join(SCRIPTS, "clients_check.cjs"))  # noqa: PTH118
    assert "#client-body .mini-card" in clients  # noqa: S101
    assert 'locator(".mini-card")' not in clients  # noqa: S101


def test_changed_frontend_modules_parse_as_es_modules() -> Any:  # noqa: ANN401
    """零构建的 ES 模块语法必须能直接进浏览器 (node --check 兜底)。."""
    checked = 0
    for base, _dirs, files in os.walk(APP):
        for name in files:
            if not name.endswith(".js"):
                continue
            path = os.path.join(base, name)  # noqa: PTH118
            ok, err = _es_module_ok(path)
            assert ok, f"{os.path.relpath(path, APP)} 语法错误: {err[:400]}"  # noqa: S101
            checked += 1
    assert checked >= 15, f"预期检查至少 15 个前端 JS 模块，实际检查了 {checked} 个"  # noqa: PLR2004, RUF001, S101


def test_device_toggle_reconciles_an_unknown_save_without_false_success(tmp_path: Any) -> Any:  # noqa: ANN401
    """A lost POST response must be read back; old matching actual is insufficient."""
    from pathlib import Path  # noqa: PLC0415
    source = (Path(__file__).parents[1] / "static/app/views/clients.js").read_text()
    function = source[source.index("async function toggleDevice("):source.index("\nfunction renameDevice(")]
    script = tmp_path / "toggle.mjs"
    script.write_text("""
import assert from 'node:assert/strict';
let syncTimers = {}, syncGenerations = {}, callbacks = [];
const pendingToggles = new Set(), messages = [];
const S = {dash: {devices: {items: [{id: 'router', desired: false, actual: false, online: true, control: 'panel'}]}}};
const document = {querySelectorAll: () => []};
const setTimeout = (fn) => {callbacks.push(fn); return callbacks.length;};
const clearTimeout = () => {};
const toast = message => messages.push(message);
const renderClients = () => {};
const api = async () => {throw Object.assign(new Error('lost reply'), {unknown: true});};
let observed = {id: 'router', desired: false, actual: false, online: true, state_fresh: true, control: 'panel'};
const refreshDevices = async () => ({items: [observed]});
""" + function + """
await toggleDevice('router', true);
assert.equal(S.dash.devices.items[0].desired, false, 'unknown save was optimistically confirmed');
await callbacks.shift()();
assert.equal(callbacks.length, 1, 'old desired/actual ended confirmation');
observed = {...observed, desired: true, actual: true};
await callbacks.shift()();
assert.equal(callbacks.length, 0, 'fresh matching target did not finish');
assert.equal(pendingToggles.size, 0);
assert.match(messages[0], /正在确认/);
""")
    result = subprocess.run([shutil.which("node") or "node", str(script)], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr  # noqa: S101


def test_subscription_token_masked_by_default_and_reveal_on_click(tmp_path: Any) -> Any:  # noqa: ANN401
    """订阅链接含令牌默认打码, 点击才显示完整; 复制/二维码仍走完整链接。."""
    from pathlib import Path  # noqa: PLC0415
    source = (Path(__file__).parents[1] / "static/app/lib/dialog.js").read_text()
    # 1) maskSubToken 是纯函数: 只打码 /sub/<token> 的令牌段, 其它链接原样返回。
    snippet = _cut(source, "const SUB_TOKEN_RE", "export function openQr", "dialog 打码助手切片")
    script = tmp_path / "mask.mjs"
    script.write_text("""
import assert from 'node:assert/strict';
""" + snippet + """
const token = 'AbCdEfGhIjKlMnOpQrStUvWxYz012345';
assert.equal(maskSubToken(`https://p.example/sub/${token}?format=clash`),
  'https://p.example/sub/AbCd••••••••2345?format=clash');
assert.equal(maskSubToken(`https://p.example/sub/${token}`),
  'https://p.example/sub/AbCd••••••••2345');
assert.equal(maskSubToken('vless://uuid@host:443?security=tls'), 'vless://uuid@host:443?security=tls');
assert.equal(maskSubToken(''), '');
assert.equal(maskSubToken('https://p.example/sub/short'), 'https://p.example/sub/•••••');
assert.ok(!maskSubToken(`https://p.example/sub/${token}`).includes(token));
// v5.4.5: 子路径形态泛化 —— 线上域名部署面板挂在 /panel 下, 旧正则只匹配
// 无子路径形态, 打码因此未生效。前缀泛化 + 惰性匹配取最早 /sub/ 段。
assert.equal(maskSubToken(`https://us.i3.pub/panel/sub/${token}`),
  'https://us.i3.pub/panel/sub/AbCd••••••••2345');
assert.equal(maskSubToken(`https://p.example:8899/sub/${token}`),
  'https://p.example:8899/sub/AbCd••••••••2345');
assert.equal(maskSubToken(`https://p.example/c/sub/${token}?format=clash`),
  'https://p.example/c/sub/AbCd••••••••2345?format=clash');
assert.equal(maskSubToken(`https://p.example/sub/${token}?next=https://x/sub/inner`),
  'https://p.example/sub/AbCd••••••••2345?next=https://x/sub/inner');
// v5.4.5 审查修复: 令牌锚定为最后一段路径。路径含多个 /sub/ 时不锚定会错打
// 第一段 (b 被当令牌、真令牌明文漏出) —— 锚定后整体不打码, 宁可不打码不打错段。
assert.equal(maskSubToken(`https://p.example/a/sub/b/${token}`),
  `https://p.example/a/sub/b/${token}`);
// /sub/sub/<token> 形态: 惰性前缀回溯后正确打码最后一段。
assert.equal(maskSubToken(`https://p.example/sub/sub/${token}`),
  'https://p.example/sub/sub/AbCd••••••••2345');
""")
    result = subprocess.run([shutil.which("node") or "node", str(script)], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr  # noqa: S101
    # 2) openQr 与订阅区三行同走 renderSubLink (公共助手): 默认打码 + 点击切换; 复制仍走完整链接。
    assert "maskSubToken(full)" in source  # noqa: S101
    assert 'classList.toggle("masked"' in source  # noqa: S101
    assert 'renderSubLink($("#qr-link")' in source  # noqa: S101
    assert "copyText(qrState.link)" in source  # noqa: S101
    # v5.4.5: 切换状态记在 dataset 上 (maskable 决定是否可点, revealed 记录展开态)。
    assert "dataset.maskable" in source  # noqa: S101
    assert "dataset.revealed" in source  # noqa: S101
    # v5.4.5 审查修复: 令牌锚定为最后一段路径 (后面只允许查询串), 防多 /sub/ 段错打。
    assert "([A-Za-z0-9_-]+)(\\?[^\\s]*)?$" in source  # noqa: S101
    # 3) 轮换订阅令牌: 与会话列表拉开距离 (sub-rotate-zone), 且确认弹窗不得回归掉。
    css = (Path(__file__).parents[1] / "static/app/style/components.css").read_text()
    assert ".qr-link.masked" in css  # noqa: S101
    assert ".sub-rotate-zone" in css  # noqa: S101
    panel = (Path(__file__).parents[1] / "static/app/views/panel.js").read_text()
    assert "sub-rotate-zone" in panel  # noqa: S101
    assert "openConfirm({" in panel  # noqa: S101
    assert "轮换主订阅令牌?" in panel  # noqa: S101


def test_masked_link_toggles_both_ways_and_danger_zone_collapsed(tmp_path: Any) -> Any:  # noqa: ANN401
    """v5.4.5: 打码链接点击双向切换显示/隐藏; 维护区危险区默认折叠、确认弹窗保留。."""
    from pathlib import Path  # noqa: PLC0415
    source = (Path(__file__).parents[1] / "static/app/lib/dialog.js").read_text()
    # 抽 打码正则 + renderSubLink, node shim 下跑真实助手 (不复制逻辑)。
    snippet = _cut(source, "const SUB_TOKEN_RE", "export function openQr", "dialog 打码助手切片")
    script = tmp_path / "toggle.mjs"
    script.write_text("""
import assert from 'node:assert/strict';
const link = 'https://us.i3.pub/panel/sub/AbCdEfGhIjKlMnOpQrStUvWxYz012345';
const mkEl = () => ({ textContent: '', title: '', dataset: {},
  classList: { contains: () => true, toggle: () => {} } });
const el = mkEl();
""" + snippet + """
// renderSubLink 公共助手: 默认打码 (子路径形态)
renderSubLink(el, link);
assert.ok(el.textContent.startsWith('https://us.i3.pub/panel/sub/AbCd'));
assert.ok(el.textContent.includes('••••••••'));
assert.ok(!el.textContent.includes(link));
assert.equal(el.dataset.maskable, '1');
// 第一次点击: 展开完整链接
el.onclick();
assert.equal(el.textContent, link);
assert.equal(el.dataset.revealed, '1');
// 第二次点击: 收回打码 (双向切换, 不是单向展开)
el.onclick();
assert.ok(el.textContent.includes('••••••••'));
assert.ok(!el.textContent.includes(link));
assert.equal(el.dataset.revealed, '0');
// 不可打码的链接 (无 /sub/<token> 形态, 如 vless://): 点击无效果
const plain = mkEl();
renderSubLink(plain, 'vless://uuid@host:443?security=tls');
assert.equal(plain.textContent, 'vless://uuid@host:443?security=tls');
assert.equal(plain.dataset.maskable, '0');
const before = plain.textContent;
plain.onclick();
assert.equal(plain.textContent, before);
assert.equal(plain.dataset.revealed, '0');
console.log('toggle OK');
""")
    result = subprocess.run([shutil.which("node") or "node", str(script)], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr  # noqa: S101
    assert "toggle OK" in result.stdout  # noqa: S101

    # 危险区接线: 维护区四处危险按钮全部入 <details> (默认收起, 不预展开)。
    panel = (Path(__file__).parents[1] / "static/app/views/panel.js").read_text()
    index = (Path(__file__).parents[1] / "static/index.html").read_text()
    css = (Path(__file__).parents[1] / "static/app/style/components.css").read_text()
    # totp-disable / 会话踢出 / 轮换订阅 三处。
    assert panel.count('<details class="danger-zone') == 3  # noqa: S101, PLR2004
    assert index.count('<details class="danger-zone">') == 1  # noqa: S101
    assert 'danger-zone" open' not in panel + index  # noqa: S101
    assert 'sub-rotate-zone" open' not in panel  # noqa: S101
    assert ".danger-zone > summary" in css  # noqa: S101
    assert ".danger-zone > .dz-body" in css  # noqa: S101
    # 确认弹窗保留: 踢出/轮换/关闭两步验证仍各走 openConfirm。
    assert panel.count("openConfirm({") >= 3  # noqa: S101, PLR2004
    # 新文案入词典 (title 属性与 summary 文本由运行时 i18n 翻译)。
    dic = (Path(__file__).parents[1] / "static/app/lib/i18n-dict.js").read_text()
    assert '"危险操作"' in dic  # noqa: S101
    assert '"订阅链接已显示 — 点击打码"' in dic  # noqa: S101


def test_subscription_rows_render_masked_by_default(tmp_path: Any) -> Any:  # noqa: ANN401
    """订阅区三行必须经 renderSubLink 打码渲染 (v5.4.7 回归钉)。.

    根因: 打码此前只接进 QR 弹窗, 这三行各自 textContent 铺完整链接, 「设备与订阅」页上
    令牌明文可见 —— 正则修得再对也打不到用户眼前 (v5.4.4/v5.4.6 两次未生效)。
    真实渲染断言 (非字符串存在): 抽 dashboard 行渲染代码 + dialog renderSubLink, node DOM
    shim 下真跑, 断言三行默认打码、点击显隐切换、复制仍用状态层完整链接。若有人把行改回
    裸 textContent=完整链接, 本测试即红。
    """
    from pathlib import Path  # noqa: PLC0415
    dialog = (Path(__file__).parents[1] / "static/app/lib/dialog.js").read_text()
    dash = (Path(__file__).parents[1] / "static/app/views/dashboard.js").read_text()
    # 抽 dialog.js 的 maskSubToken + renderSubLink (公共助手)。
    helper = _cut(dialog, "const SUB_TOKEN_RE", "export function openQr", "dialog maskSubToken + renderSubLink 切片")
    # 抽 dashboard.js 的订阅行渲染块 (含块尾 `});`; 回调体内无 `});`)。
    row_block = _cut(dash, '["base64", "clash", "singbox"].forEach', "});", "dashboard 订阅行渲染块") + "});"
    script = tmp_path / "rows.mjs"
    script.write_text("""
import assert from 'node:assert/strict';
const TOKEN = 'AbCdEfGhIjKlMnOpQrStUvWxYz012345';
const S = { dash: { subscription_formats: {
  base64: `https://us.i3.pub/panel/sub/${TOKEN}`,
  clash: `https://us.i3.pub/panel/sub/${TOKEN}?format=clash`,
  singbox: `https://us.i3.pub/panel/sub/${TOKEN}?format=singbox`,
} } };
const els = {};
const mkEl = () => {
  const on = new Set();
  return {
    textContent: '', title: '', dataset: {},
    classList: {
      contains: (c) => on.has(c),
      toggle: (c, force) => { if (force) on.add(c); else on.delete(c); },
    },
  };
};
const $ = (sel) => (els[sel] ||= mkEl());
const withSubExit = (url) => url;
""" + helper + """
""" + row_block + """
// 真实渲染: 三行默认打码 (令牌不现明文, .masked 指针 affordance 在位)
for (const fmt of ["base64", "clash", "singbox"]) {
  const el = $("#sub-" + fmt);
  assert.ok(el.textContent.includes("••••••••"), fmt + " 未打码: " + el.textContent);
  assert.ok(!el.textContent.includes(TOKEN), fmt + " 令牌明文漏出");
  assert.ok(el.textContent.startsWith("https://us.i3.pub/panel/sub/AbCd"));
  assert.equal(el.dataset.maskable, "1");
  assert.ok(el.classList.contains("masked"), fmt + " 缺 .masked");
  assert.ok(!el.title.includes(TOKEN), fmt + " title 漏令牌");
}
// 点击 Base64 行展开完整链接; 再点收回打码 (双向切换)
const b64 = $("#sub-base64");
b64.onclick();
assert.equal(b64.textContent, S.dash.subscription_formats.base64);
assert.equal(b64.dataset.revealed, "1");
b64.onclick();
assert.ok(b64.textContent.includes("••••••••"));
assert.equal(b64.dataset.revealed, "0");
// 复制仍用状态层完整链接 (行打码只动 textContent, 不动 S.dash)
assert.equal(S.dash.subscription_formats.clash, `https://us.i3.pub/panel/sub/${TOKEN}?format=clash`);
console.log("rows OK");
""")
    result = subprocess.run([shutil.which("node") or "node", str(script)], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr  # noqa: S101
    assert "rows OK" in result.stdout  # noqa: S101
    # affordance 钉: 三行的 masked 类必须有命中的 cursor 样式 —— 类在、样式不命中,
    # 用户就看不出这三行可点切换 (审查 25fedfc 建议 #1 的回归钉)。
    css = (Path(__file__).parents[1] / "static/app/style/components.css").read_text()
    assert ".fmt-row .val.masked { cursor: pointer; }" in css  # noqa: S101
