"""终端快捷管理 (`z`) —— 面板进不去时那条一定走得通的路。. # noqa: CPY001.

为什么要有它: 面板密码只能从面板里改, **忘了就彻底进不去**; 而"在线更新"那颗按钮
也在面板里。SSH 是最后一条兜底通道, 所以这里只做那两件事 —— 而且**走与面板同一条
代码路径** (同一个 state.json、同一份 account.apply_credentials、同一个 upgrade.sh),
不另起一套逻辑, 免得两边行为漂移。

用法 (安装脚本会把 `z` 放到 /usr/local/bin):

    z              交互式菜单 (1 改账号密码 / 2 在线更新 / 0 退出)
    z passwd       直接改账号密码
    z update       直接在线更新
    z status       看当前域名 / 账号 / 版本 / 服务状态.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import getpass
import os
import subprocess
import sys

from . import __version__, account, config, totp, update
from .config import paths

USAGE = """用法:
  z              进入交互式菜单 (修改账号密码 / 在线更新版本 / 关闭两步验证)
  z passwd       修改面板账号 / 密码
  z totp-reset   紧急关闭面板两步验证 (丢失认证器与恢复码时用)
  z update       在线更新到最新版本
  z status       查看当前域名 / 账号 / 版本 / 服务状态

面板登不进去 (忘记密码或丢失认证器) 时: SSH 到服务器, 敲 z 即可进这个菜单。"""


# ---------------------------------------------------------------- 输入输出
#: 这三件小事都单独抽出来: 测试里替换掉它们就能非交互地跑完整个菜单。


def _out(msg: str = "") -> None:
    print(msg)  # noqa: T201


#: `_ask` 在 EOF / Ctrl-C 时的返回值。菜单靠它区分"用户敲了空回车"与"输入已经没了" ——
#: 以前两者都被吞成空串, 于是 `z </dev/null`(或管道调用)会在菜单里**无限重画**,
#: 每圈还要跑一次 load_state + systemctl is-active。
_EOF = "\x00__eof__"


def _ask(prompt: str) -> str:
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        _out("")
        return _EOF


def _ask_password(prompt: str) -> str:
    """密码不回显 (管道 / 非 TTY 下 getpass 会自动退化成普通读取)。."""
    try:
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        _out("")
        return ""


def _confirm(prompt: str) -> bool:
    return _ask(prompt).strip().lower() in ("y", "yes", "是", "1")


def _writable_or_warn() -> bool:
    """state.json 写不写得进去 —— 写不进去多半是忘了 sudo, 那就别往下走了。."""
    path = paths()["state"]
    if os.path.exists(path) and not os.access(path, os.W_OK):  # noqa: PTH110
        _out(f"× 没有写入权限: {path}")  # noqa: RUF001
        _out("  请用 root 运行: sudo z")
        return False
    return True


# ---------------------------------------------------------------- 状态读取

def _panel_url(state: dict) -> str:
    domain = (state.get("domain") or "").strip()
    if not domain:
        return "(还没配置域名)"
    port = config.PANEL_PORT
    return f"https://{domain}" + ("" if port in (80, 443) else f":{port}")


def _service_state() -> str:
    """面板服务在不在跑 (没有 systemd 的环境如实说"无法判断")。."""
    if not os.path.exists("/run/systemd/system"):  # noqa: PTH110
        return "未使用 systemd"
    try:
        proc = subprocess.run(
            ["systemctl", "is-active", "zeroproxy"],  # noqa: S607
            capture_output=True, text=True, timeout=5,
        check=False)
    except (OSError, subprocess.SubprocessError):
        return "无法判断"
    return {"active": "运行中", "inactive": "已停止", "failed": "启动失败"}.get(
        proc.stdout.strip(), proc.stdout.strip() or "未知",
    )


def status_lines() -> list[str]:
    """status_lines。."""
    state = config.load_state()
    admin = (state.get("admin") or {}).get("username") or "(未初始化)"
    totp_state = "已开启" if totp.enabled(state) else "未开启"
    return [
        f" 面板   {_panel_url(state)}",
        f" 账号   {admin} (两步验证: {totp_state})",
        f" 版本   v{__version__}",
        f" 服务   zeroproxy {_service_state()}",
    ]


# ---------------------------------------------------------------- 1) 改账号密码

def change_credentials(*, username: str | None, password: str) -> int:
    """改管理员凭据。SSH 里不再要求旧密码 —— 这条路本来就是给"忘了密码"用的。."""
    if not _writable_or_warn():
        return 1
    with config.locked():
        state = config.load_state()
        if not state.get("configured"):
            _out("× 面板还没初始化 —— 先在浏览器里打开面板完成初始化, 再来这里改账号")  # noqa: RUF001
            return 1
        try:
            changed, kicked = account.apply_credentials(
                state, username=username, new_password=password,
            )
        except ValueError as exc:
            _out(f"× {exc}")  # noqa: RUF001
            return 1
        config.audit(
            state,
            "account_update_cli",
            "; ".join(changed) + (f" (注销其它会话 {kicked} 个)" if kicked else ""),
            actor="terminal",
        )
        config.save_state(state)
        url = _panel_url(state)
        admin = (state.get("admin") or {}).get("username") or ""
    _out("✓ " + "; ".join(changed))
    if kicked:
        _out(f"  已注销其它 {kicked} 个登录会话 (改密码后旧会话不该继续有效)")
    _out(f"  现在可以用 {admin} / 新密码登录面板: {url}")
    return 0


def _menu_passwd() -> int:
    state = config.load_state()
    current = (state.get("admin") or {}).get("username") or ""
    _out("")
    _out(f"  当前用户名: {current or '(未初始化)'}   (直接回车保持不变)")
    raw_name = _ask("  新用户名: ")
    if raw_name == _EOF:
        _out("已取消")
        return 1
    name = raw_name.strip() or None
    password = _ask_password(f"  新密码 (至少 {account.PASSWORD_MIN} 位): ")
    if not password:
        _out("× 密码为空, 已取消")  # noqa: RUF001
        return 1
    if password != _ask_password("  再输一遍确认: "):
        _out("× 两次输入不一致, 已取消")  # noqa: RUF001
        return 1
    return change_credentials(username=name, password=password)


# ---------------------------------------------------------------- 2) 在线更新

def run_update() -> int:
    """在线更新 —— 与面板「一键更新」用的是同一个 upgrade.sh。."""
    script = paths()["upgrade_script"]
    if not os.path.exists(script):  # noqa: PTH110
        _out(f"× 没找到升级脚本: {script}")  # noqa: RUF001
        _out("  先执行一次 README 里的一键升级命令, 它会随代码把 upgrade.sh 装到面板目录")
        return 1
    _out(f"  当前版本: v{__version__}")
    ok, latest, source = update.remote_version()
    if ok:
        _out(f"  远端最新: v{latest}   (来源 {source})")
        if not update.is_newer(latest, __version__):
            _out("  已经是最新版 —— 继续执行就等于原地重装一次 (可用于修复被改坏的文件)")
    else:
        _out(f"  远端版本检查没成功 ({source})")
        _out("  仍然可以继续: 升级脚本自己会按镜像顺序再试一遍")
    if not _confirm("现在执行升级? [y/N] "):
        _out("已取消")
        return 1
    _out("")
    # 直接把脚本交给用户看: 升级的每一步、失败原因、回滚结果都在它的输出里
    return subprocess.call(["bash", script])  # noqa: S603, S607


def reset_totp() -> int:
    """紧急关闭管理员两步验证 (SSH 终端兜底通道)。."""
    if not _writable_or_warn():
        return 1
    with config.locked():
        state = config.load_state()
        if not state.get("configured"):
            _out("× 面板还没初始化")  # noqa: RUF001
            return 1
        was_on = totp.disable(state)
        if not was_on:
            _out("  当前未开启两步验证，无需重置")  # noqa: RUF001
            return 0
        config.audit(state, "totp_reset_cli", "终端紧急关闭两步验证", actor="terminal",
                     detail_code="totp_reset_cli")
        config.save_state(state)
    _out("✓ 已关闭管理员两步验证 (原密钥与恢复码已清除)")
    _out("  现在可以直接使用用户名和密码登录面板，登录后可重新绑定认证器。")  # noqa: RUF001
    return 0


def _menu_totp_reset() -> int:
    state = config.load_state()
    if not totp.enabled(state):
        _out("  当前未开启两步验证。")
        return 0
    if not _confirm("确认关闭管理员两步验证并清除所有恢复码? [y/N] "):
        _out("已取消")
        return 1
    return reset_totp()


# ---------------------------------------------------------------- 菜单

def _print_menu() -> None:
    _out("")
    _out("=" * 62)
    _out(" ZeroProxy 终端管理")
    for line in status_lines():
        _out(line)
    _out("-" * 62)
    _out(" 1) 修改面板账号 / 密码")
    _out(" 2) 在线更新到最新版本  (与面板「一键更新」同一条路径)")
    _out(" 3) 关闭两步验证 (TOTP) (丢失认证器时的紧急恢复)")
    _out(" 0) 退出")
    _out("=" * 62)


def menu() -> int:
    """menu。."""
    while True:
        _print_menu()
        raw = _ask("请选择 [0-3]: ")
        if raw == _EOF:
            _out("")
            return 0 if not sys.stdin.isatty() else 1
        choice = raw.strip().lower()
        if choice in ("0", "q", "quit", "exit"):
            _out("再见。")
            return 0
        if choice == "1":
            _menu_passwd()
        elif choice == "2":
            run_update()
        elif choice == "3":
            _menu_totp_reset()
        elif not choice:
            continue                      # 空回车只是重画一次, 不当成退出
        else:
            _out(f"× 没有这个选项: {choice} (输入 0 / 1 / 2 / 3)")  # noqa: RUF001


# ---------------------------------------------------------------- 入口

#: `z` / `zeroproxy` 这两个命令的内容 (由安装脚本调用本模块生成 —— 一份实现,
#: 免得 shell 里再抄一遍; 上面那行注释就是"这是我们装的"的判据)。
WRAPPER_MARK = "ZeroProxy 终端快捷管理"
#: 用替换而不是 str.format: 里面全是 shell 的 ${...}, 用 format 得把每个花括号都转义
WRAPPER = f"""#!/usr/bin/env bash
# {WRAPPER_MARK} —— 由 install.sh / upgrade.sh 生成, 手改会在下次升级时被覆盖
export ZP_HOME="__ZP_HOME__"
export PYTHONPATH="__ZP_HOME__${{PYTHONPATH:+:$PYTHONPATH}}"
cd "__ZP_HOME__" 2>/dev/null || true
exec "__ZP_HOME__/venv/bin/python" -m zeroproxy.cli "$@"
"""


def _shell_dq(value: str) -> str:
    """把一段文本转义成能安全放进**双引号**里的形式。.

    `z` 包装脚本里 `export ZP_HOME="__ZP_HOME__"` 是直接替换的: 路径里只要有 `$`、
    反引号或双引号, 生成出来的脚本要么展开成别的东西, 要么直接语法错 —— 装到
    /usr/local/bin 之后就是"z 敲不动", 而用户完全看不出跟路径有关。.
    .
    """
    for ch in ("\\", '"', "`", "$"):
        value = value.replace(ch, "\\" + ch)
    return value


def _is_ours(path: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:  # noqa: PTH123
            return WRAPPER_MARK in fh.read(400)
    except OSError:
        return False


def _writable_dir(path: str, *, create: bool = False) -> bool:
    """这个目录能不能写。`create=True` 时不存在就建 (标准 bin 目录在极简系统上可能没有);.
    从 PATH 里挑候选时不建 —— 不该因为探测就凭空造出目录来。.
    """
    if not os.path.isdir(path):  # noqa: PTH112
        if not create:
            return False
        try:
            os.makedirs(path, exist_ok=True)  # noqa: PTH103
        except OSError:
            return False
    return os.access(path, os.W_OK)


def _pick_bin_dir(explicit: str | None) -> str:
    """挑一个**既写得进去、又已经在 PATH 里**的目录放 z。.

    只认 /usr/local/bin 是不够的: 真机上见过 root 的 PATH 里没有它 (极简镜像 /
    自定义 PATH), 那样装好了敲 z 依然是 command not found —— 用户看到的是"没装上"。
    所以顺序是: 明确指定的 → 标准目录里**在 PATH 中**的那个 → PATH 里第一个可写的。.
    .
    """
    if explicit:
        return explicit                       # 用户 / 演练明确指定, 不再自作主张
    path_dirs = [p for p in (os.environ.get("PATH") or "").split(os.pathsep) if p]
    for candidate in ("/usr/local/bin", "/usr/bin"):
        if candidate in path_dirs and _writable_dir(candidate, create=True):
            return candidate
    for candidate in path_dirs:
        if candidate and _writable_dir(candidate):
            return candidate
    return "/usr/local/bin"                   # 都不行: 交回默认值, 让下面的警告说清


def install_shortcut(bin_dir: str | None = None) -> int:
    """装 `z` 命令 (顺带装一个好记的长名字 `zeroproxy`)。.

    如果 `z` 已经被别人的程序占用 (比如 zoxide), **不覆盖** —— 装长名字并说清楚,
    免得把用户环境里别的东西踩掉。

    安装目录: `ZP_BIN_DIR` → `/usr/local/bin` → `/usr/bin` → PATH 里第一个可写的,
    **同时**在面板目录下放一份 `$ZP_HOME/z` —— 前面几个都不在 PATH 里时, 那一份
    一定敲得动 (打印出来告诉用户)。.
    .
    """
    home = paths()["home"]
    bin_dir = _pick_bin_dir(bin_dir or os.environ.get("ZP_BIN_DIR"))
    body = WRAPPER.replace("__ZP_HOME__", _shell_dq(home))
    # 面板目录里那一份一定会被装上: 它是"PATH 里没有 /usr/local/bin"时的兜底
    targets = [os.path.join(home, "z"), os.path.join(bin_dir, "zeroproxy")]  # noqa: PTH118
    short = os.path.join(bin_dir, "z")  # noqa: PTH118
    if os.path.exists(short) and not _is_ours(short):  # noqa: PTH110
        _out(f"! {short} 已存在且不是本程序装的, 保持不变")
        _out("  请改用 `zeroproxy` 命令 (本次也会一并装好)")
    else:
        targets.insert(1, short)
    try:
        os.makedirs(bin_dir, exist_ok=True)  # noqa: PTH103
        for path in targets:
            if os.path.islink(path):  # noqa: PTH114
                # root 下 open("w") 会顺着符号链接改到链接目标 —— 不跟随, 直接拒绝
                _out(f"! {path} 是符号链接, 跳过 (避免写到链接目标上)")
                continue
            config.atomic_write_text(path, body, mode=0o755)
            _out(f"✓ 终端快捷命令: {path}")
    except OSError as exc:
        _out(f"× 安装快捷命令失败: {exc}")  # noqa: RUF001
        _out(f"  需要 root 权限 (sudo); 也可以直接用 {home}/venv/bin/python -m zeroproxy.cli")
        return 1
    # 装好了但要敲得动才算数: PATH 里没有这个目录时把话说在前头, 别让用户敲完
    # z 看到 command not found 再来猜
    if bin_dir not in (os.environ.get("PATH") or "").split(os.pathsep):
        _out(f"! {bin_dir} 不在 PATH 里 —— 敲 z 可能报 command not found")
        _out(f"  两个现成的用法: {home}/z  或  export PATH=\"{bin_dir}:$PATH\"")  # noqa: Q003
    return 0


def _guarded(fn: Any) -> int:  # noqa: ANN401
    """把 state.json 损坏翻成一句人话。.

    面板那边 `StateError` 会变成 503 维护态; 而 `z` 是"最后的兜底通道", 以前它直接把
    traceback 打给用户 —— 恰恰是这个通道最该说清楚"状态文件坏了, 先备份再修"。.
    .
    """
    try:
        return fn()
    except config.StateError as exc:
        _out(f"× {exc}")  # noqa: RUF001
        _out("  修复后重试; 也可以先备份 data/state.json 再手工修正 JSON 语法。")
        return 1


def _print_status() -> int:
    _out("ZeroProxy 终端管理")
    for line in status_lines():
        _out(line)
    return 0


_CMD_DISPATCH: dict[str, str] = {
    "": "menu", "menu": "menu", "m": "menu",
    "passwd": "_menu_passwd", "password": "_menu_passwd", "pw": "_menu_passwd", "1": "_menu_passwd",
    "update": "run_update", "upgrade": "run_update", "2": "run_update",
    "totp-reset": "reset_totp", "reset-totp": "reset_totp", "2fa-reset": "reset_totp",
    "3": "_menu_totp_reset",
    "status": "_print_status", "show": "_print_status", "info": "_print_status",
}


def main(argv: list[str] | None = None) -> int:  # noqa: D401, RUF100
    """main。."""  # noqa: D401
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0].strip().lower() if args else ""
    fn_name = _CMD_DISPATCH.get(cmd)
    if fn_name is not None:
        return _guarded(globals()[fn_name])
    if cmd == "install-shortcut":
        # 安装脚本用: cli install-shortcut [bin_dir]
        return install_shortcut(args[1] if len(args) > 1 else None)
    if cmd in ("-h", "--help", "help", "-?"):
        _out(USAGE)
        return 0
    _out(f"× 未知命令: {args[0]}")  # noqa: RUF001
    _out(USAGE)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
