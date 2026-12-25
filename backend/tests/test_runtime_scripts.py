from __future__ import annotations  # noqa: D100, I001
from typing import Any

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # noqa: PTH100, PTH120
AGENT = os.path.join(ROOT, "backend", "zeroproxy", "client", "runtime", "agent.sh")  # noqa: PTH118
CLI = os.path.join(ROOT, "backend", "zeroproxy", "client", "runtime", "cli")  # noqa: PTH118
PERF = os.path.join(ROOT, "backend", "zeroproxy", "client", "runtime", "perf.sh")  # noqa: PTH118
CGI = os.path.join(ROOT, "backend", "zeroproxy", "client", "luci", "cgi")  # noqa: PTH118
INSTALL = os.path.join(  # noqa: PTH118
    ROOT, "backend", "zeroproxy", "client", "router-install.sh",
)
DIST = os.path.join(ROOT, "backend", "zeroproxy", "client", "agent", "dist")  # noqa: PTH118


def _function(source: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}", source, re.S | re.M)  # noqa: FURB167
    assert match, f"找不到 shell 函数 {name}"  # noqa: S101
    return match.group(0)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:  # noqa: PTH123
        return fh.read()


def _enclosing_function(source: str, offset: int) -> str:
    """返回 offset 所在的 shell 函数正文 (用于"这一行有没有被降级闸门包住"这类断言)。."""
    head = source[:offset]
    starts = [m for m in re.finditer(r"^([A-Za-z_][A-Za-z0-9_]*)\(\) \{", head, re.M)]  # noqa: C416, FURB167
    assert starts, "该行不在任何函数里"  # noqa: S101
    start = starts[-1].start()
    end_match = re.search(r"^\}", source[starts[-1].end():], re.M)  # noqa: FURB167
    end = starts[-1].end() + (end_match.end() if end_match else 0)
    return source[start:end]


def _toolchain(bindir: Any, *names: str) -> None:  # noqa: ANN401
    """把宿主机上的基础命令链进一个临时 PATH (shell 夹具用)。."""
    bindir.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = shutil.which(name)
        assert target, f"宿主机没有 {name}"  # noqa: S101
        os.symlink(target, bindir / name)  # noqa: PTH211


@pytest.mark.parametrize("payload, expected", [  # noqa: PT006
    ("delayed", "配置已校验通过"),
    ("interrupted", "配置已校验通过"),
    ("wrong-digest", "取 dae 失败：下载文件的 SHA-256"),  # noqa: RUF001
    ("corrupt", "取 dae 失败：压缩包损坏"),  # noqa: RUF001
])
def test_perf_prepare_installs_only_a_complete_core(tmp_path: Any, payload: Any, expected: Any) -> Any:  # noqa: ANN401
    """test_perf_prepare_installs_only_a_complete_core。."""
    root = tmp_path / "router"
    root.mkdir()
    archive = tmp_path / "upstream.gz"
    archive.write_bytes(b"broken" if payload == "corrupt" else gzip.compress(b"#!/bin/sh\nexit 0\n"))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if payload == "wrong-digest":
        digest = "0" * 64
    client = f"""
. '{PERF}'
ZP_DIR='{root}'
ZP_PERF_DIR="$ZP_DIR/perf"
ZP_PERF_BIN="$ZP_PERF_DIR/dae"
ZP_PERF_CONF="$ZP_PERF_DIR/dae.dae"
zp_perf_panel() {{ echo 'http://panel.test device secret'; }}
sleep() {{ :; }}
curl() {{
    resume=0
    while [ "$#" -gt 1 ]; do
        case "$1" in
            -o) destination="$2"; shift ;;
            -D) headers="$2"; shift ;;
            -C) resume=1; shift ;;
            -H|-m|-w) shift ;;
        esac
        shift
    done
    case "$1" in
        */arm64)
            count=$(cat "$ZP_DIR/attempts" 2>/dev/null || echo 0)
            echo "$((count + 1))" > "$ZP_DIR/attempts"
            if [ '{payload}' = delayed ] && [ "$count" -lt 13 ]; then echo 503; return 22; fi
            if [ '{payload}' = interrupted ]; then
                if [ "$count" = 0 ]; then
                    head -c 12 '{archive}' > "$destination"
                    echo 200; return 28
                fi
                [ "$resume" = 1 ] && [ "$(wc -c < "$destination" | tr -d ' ')" = 12 ] || exit 99
                tail -c +13 '{archive}' >> "$destination"
                printf 'HTTP/1.1 206 Partial Content\\r\\nX-ZP-Sha256: {digest}\\r\\n\\r\\n' > "$headers"
                echo 206; return 0
            fi
            printf 'HTTP/1.1 200 OK\\r\\nX-ZP-Sha256: {digest}\\r\\n\\r\\n' > "$headers"
            cp '{archive}' "$destination" ;;
        */geo/*) echo geo > "$destination" ;;
        */config\\?*) echo 'global {{' > "$destination" ;;
        *) exit 99 ;;
    esac
    echo 200
}}
zp_perf_prepare
"""
    result = subprocess.run(["sh", "-c", client], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603, S607
    installed = (root / "perf" / "dae").exists()
    assert expected in result.stdout, result.stdout + result.stderr  # noqa: S101
    assert (result.returncode == 0) == installed == (payload in {"delayed", "interrupted"})  # noqa: S101
    assert not list((root / "perf").glob(".dae.*"))  # noqa: S101


def test_apply_config_rejects_failed_validator_without_timeout_command(tmp_path: Any) -> Any:  # noqa: ANN401
    """A failed `mihomo -t` must preserve the previous config on lightweight routers."""
    source = open(AGENT, encoding="utf-8").read()  # noqa: PTH123
    func = _function(source, "apply_config")

    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("grep", "rm", "sleep", "kill", "mkdir", "mv"):
        target = shutil.which(name)
        assert target  # noqa: S101
        os.symlink(target, bindir / name)  # noqa: PTH211

    home = tmp_path / "router"
    home.mkdir()
    old_config = home / "config.yaml"
    old_config.write_text("proxy-groups:\n  - name: old\n", encoding="utf-8")
    validator = home / "mihomo"
    validator.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    validator.chmod(0o755)
    func = func.replace("/etc/zeroproxy/mihomo", str(validator))

    script = f"""
set -u
ZP_DIR={str(home)!r}
CONF="$ZP_DIR/config.yaml"
log() {{ :; }}
ensure_geo() {{ return 0; }}
build_config() {{
  printf '%s\\n' 'proxy-groups:'
  printf '%s\\n' '  - name: invalid-new-config'
}}
core_up() {{ return 1; }}
{func}
apply_config
printf 'rc=%s\\n' "$?"
"""
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": str(bindir)},
        timeout=20,
    check=False)
    assert "rc=1" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101
    assert old_config.read_text(encoding="utf-8") == "proxy-groups:\n  - name: old\n"  # noqa: S101


# ---------------------------------------------------------------- 鉴权 / 契约 (cgi)  # noqa: ERA001
def test_luci_cgi_rejects_get_for_state_changing_actions(tmp_path: Any) -> Any:  # noqa: ANN401
    """A prefetched or cross-site GET must not be able to turn the proxy off."""
    source = open(CGI, encoding="utf-8").read()  # noqa: PTH123
    zdir = tmp_path / "zp"
    zdir.mkdir()
    (zdir / "ui.token").write_text("test-token\n", encoding="utf-8")
    called = tmp_path / "called"
    cli = tmp_path / "cli"
    cli.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{called}"\n', encoding="utf-8")
    cli.chmod(0o755)
    source = source.replace("ZP_DIR=/etc/zeroproxy", f"ZP_DIR={zdir}")
    source = source.replace("CLI=/usr/bin/zeroproxy", f"CLI={cli}")
    source = source.replace("TOKFILE=/etc/zeroproxy/ui.token", f"TOKFILE={zdir / 'ui.token'}")
    script = tmp_path / "cgi"
    script.write_text(source, encoding="utf-8")
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", str(script)],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "REQUEST_METHOD": "GET",
            "QUERY_STRING": "a=toggle&k=test-token",
            "HTTP_COOKIE": "",
        },
        timeout=10,
    check=False)
    assert "Status: 405" in proc.stdout  # noqa: S101
    assert not called.exists()  # noqa: S101


def _run_cgi(tmp_path: Any, *, query: str, method: str, cookies: str, ubus_body: str = "", body: str = "", remote_addr: str = "", host: str = "", extra_env: dict[str, str] | None = None) -> Any:  # noqa: ANN401, PLR0913
    """跑一份路径已改写的 cgi, 返回 (stdout, 被调到的 CLI 参数)。."""
    source = open(CGI, encoding="utf-8").read()  # noqa: PTH123
    zdir = tmp_path / "zp"
    zdir.mkdir(parents=True, exist_ok=True)
    (zdir / "ui.token").write_text("test-token\n", encoding="utf-8")
    called = tmp_path / "called"
    cli = tmp_path / "cli"
    cli.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{called}"\n', encoding="utf-8")
    cli.chmod(0o755)
    source = source.replace("ZP_DIR=/etc/zeroproxy", f"ZP_DIR={zdir}")
    source = source.replace("CLI=/usr/bin/zeroproxy", f"CLI={cli}")
    source = source.replace("TOKFILE=/etc/zeroproxy/ui.token", f"TOKFILE={zdir / 'ui.token'}")
    script = tmp_path / "cgi"
    script.write_text(source, encoding="utf-8")
    env = {
        **os.environ,
        "REQUEST_METHOD": method,
        "QUERY_STRING": query,
        "HTTP_COOKIE": cookies,
        "REMOTE_ADDR": remote_addr,
        "HTTP_HOST": host,
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    }
    if extra_env:
        env.update(extra_env)
    if ubus_body:
        bindir = tmp_path / "ubusbin"
        bindir.mkdir(exist_ok=True)
        ubus = bindir / "ubus"
        ubus.write_text("#!/bin/sh\n" + ubus_body, encoding="utf-8")
        ubus.chmod(0o755)
        env["PATH"] = f"{bindir}:{env['PATH']}"
        # cgi 自己在第 9 行重设了 PATH (cron/cgi 环境的固定路径) —— 把临时目录塞到最前面
        source = source.replace(
            "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
            f"PATH={bindir}:/usr/sbin:/usr/bin:/sbin:/bin",
        )
        script.write_text(source, encoding="utf-8")
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", str(script)],
        input=body,
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    check=False)
    invoked = called.read_text(encoding="utf-8") if called.exists() else ""
    return proc.stdout, invoked


def test_luci_cgi_requires_root_or_app_acl_for_luci_sessions(tmp_path: Any) -> Any:  # noqa: ANN401
    """会话有效 ≠ 有权限: cgi 以 root 执行 CLI, 非 root 会话必须被 ACL 兜住 (P2-8)。."""
    sid = "0123456789abcdef0123456789abcdef"
    cookies = f"sysauth={sid}"
    # root 会话: 放行 (页面本身无需授权, 这里打的是数据接口)
    out, _ = _run_cgi(
        tmp_path / "root",
        query="a=status",
        method="GET",
        cookies=cookies,
        ubus_body="printf '%s\\n' '{\"values\":{\"username\":\"root\"}}'\n",
    )
    assert '"ok":true' in out, out  # noqa: S101
    # 非 root 且没有本应用 ACL: 拒绝
    out, invoked = _run_cgi(
        tmp_path / "guest",
        query="a=toggle",
        method="POST",
        cookies=cookies,
        ubus_body="printf '%s\\n' '{\"values\":{\"username\":\"guest\"}}'\n",
    )
    assert "未授权" in out, out  # noqa: S101
    assert invoked == "", "非 root 会话不该执行 CLI"  # noqa: S101
    # 非 root 但 ACL 明确放行本应用: 放行
    out, invoked = _run_cgi(
        tmp_path / "acl",
        query="a=toggle",
        method="POST",
        cookies=cookies,
        ubus_body="printf '%s\\n' '{\"values\":{\"username\":\"guest\",\"access\":{\"luci-app-zeroproxy\":true}}}'\n",
        body='{"on":"yes"}',
    )
    assert '"ok":true' in out, out  # noqa: S101
    assert invoked.strip() == "on"  # noqa: S101


def test_luci_cgi_status_reports_packets_and_security_headers(tmp_path: Any) -> Any:  # noqa: ANN401
    """Cgi 的 status 必须带 packets (与 zpcore 对齐), 两个入口都发安全头。."""
    out, _ = _run_cgi(
        tmp_path, query="a=status&k=test-token", method="GET", cookies="",
    )
    assert '"packets":0' in out, out  # noqa: S101
    for header in (
        "X-Frame-Options: SAMEORIGIN",
        "Content-Security-Policy: frame-ancestors 'self'",
        "X-Content-Type-Options: nosniff",
    ):
        assert header in out, out  # noqa: S101


def test_luci_cgi_allows_lan_source_without_token(tmp_path: Any) -> Any:  # noqa: ANN401
    """局域网免令牌只对只读动作成立 (与 zpcore 的 authorized 同一套语义).

    v5.3.8 曾把整套写动作 (root 级 CLI) 也开放给任意局域网来源, 且两个入口都不校验
    Origin/Host/Content-Type —— 任意网页可跨站 POST 驱动它们。新契约: 读无感放行 (且
    Host 必须是本地 IP/名字), 写动作必须有令牌 / 页面 GET 时种的 zp_ui cookie / LuCI 会话。
    """
    # 只读 + 局域网 + Host 是局域网 IP: 免令牌放行。
    out, _ = _run_cgi(
        tmp_path, query="a=status", method="GET", cookies="",
        remote_addr="192.168.8.100", host="192.168.8.1",
    )
    assert '"packets":0' in out, out  # noqa: S101
    # 同样的请求换成非局域网来源: 无令牌即未授权 (fail closed)。
    out, _ = _run_cgi(
        tmp_path / "wan", query="a=status", method="GET", cookies="",
        remote_addr="203.0.113.5", host="203.0.113.5",
    )
    assert "未授权" in out, out  # noqa: S101
    # DNS rebinding: 局域网来源但 Host 是外站名 → 不免令牌。
    out, _ = _run_cgi(
        tmp_path / "rebind", query="a=status", method="GET", cookies="",
        remote_addr="192.168.8.100", host="evil.example",
    )
    assert "未授权" in out, out  # noqa: S101
    # 走 nginx+fcgiwrap 时 REMOTE_ADDR 是 127.0.0.1 —— 不代表客户端在局域网, 不算免令牌。
    out, _ = _run_cgi(
        tmp_path / "loopback", query="a=status", method="GET", cookies="",
        remote_addr="127.0.0.1", host="192.168.8.1",
    )
    assert "未授权" in out, out  # noqa: S101


def test_luci_cgi_write_actions_need_credential_and_same_origin(tmp_path: Any) -> Any:  # noqa: ANN401
    """写动作: 局域网来源 + 无凭据 → 未授权; 页面 GET 种 cookie 后可写; 跨站/非 JSON 被拒。."""
    lan = {"remote_addr": "192.168.8.100", "host": "192.168.8.1"}
    # 局域网 + 无凭据的 toggle: 未授权, 且没有执行 CLI。
    out, invoked = _run_cgi(
        tmp_path / "nolancred", query="a=toggle", method="POST", cookies="", body='{"on":true}', **lan,
    )
    assert "未授权" in out, out  # noqa: S101
    assert invoked == ""  # noqa: S101
    # 页面 GET 给局域网浏览器种 zp_ui cookie (无感写动作的凭据)。
    out, _ = _run_cgi(tmp_path / "page", query="", method="GET", cookies="", **lan)
    assert "Set-Cookie:" in out, out  # noqa: S101
    assert "zp_ui=" in out, out  # noqa: S101
    # 拿这份 cookie 的写请求放行 (同源 Origin)。
    out, invoked = _run_cgi(
        tmp_path / "cookie", query="a=toggle", method="POST", cookies="zp_ui=test-token",
        body='{"on":"yes"}', extra_env={"CONTENT_TYPE": "application/json", "HTTP_ORIGIN": "http://192.168.8.1"}, **lan,
    )
    assert '"ok":true' in out, out  # noqa: S101
    assert invoked.strip() == "on", (out, invoked)  # noqa: S101
    # 跨站 Origin (即便带了 cookie) 被拒。
    out, invoked = _run_cgi(
        tmp_path / "cross", query="a=toggle", method="POST", cookies="zp_ui=test-token",
        body='{"on":"yes"}', extra_env={"CONTENT_TYPE": "application/json", "HTTP_ORIGIN": "http://evil.example"}, **lan,
    )
    assert "已拒绝" in out, out  # noqa: S101
    assert invoked == ""  # noqa: S101
    # text/plain 的跨站 beacon 被拒。
    out, invoked = _run_cgi(
        tmp_path / "plain", query="a=toggle", method="POST", cookies="zp_ui=test-token",
        body='{"on":"yes"}', extra_env={"CONTENT_TYPE": "text/plain"}, **lan,
    )
    assert "JSON" in out, out  # noqa: S101
    assert invoked == ""  # noqa: S101


def test_luci_cgi_escapes_control_chars_and_unknown_action() -> Any:  # noqa: ANN401
    """CLI 输出里的裸控制字符与动作名回显都必须转义, 否则前端 JSON.parse 失败。."""
    body = open(CGI, encoding="utf-8").read()  # noqa: PTH123
    jstr = _function(body, "jstr")
    assert "[[:cntrl:]]" in jstr, "jstr 必须清掉控制字符 (裸 TAB 会让 JSON 非法)"  # noqa: S101
    jval_s = _function(body, "jval_s")
    assert "[[:cntrl:]]" in jval_s  # noqa: S101
    assert 'fail "未知操作: $(jval_s "$action")"' in body  # noqa: S101


def test_luci_cgi_toggle_boolean_matches_zpcore() -> Any:  # noqa: ANN401
    """`on:"yes"` 在两个入口不能一个开一个关 (P2-8 的布尔解析不一致)。."""
    body = open(CGI, encoding="utf-8").read()  # noqa: PTH123
    func = _function(body, "run_cli")
    toggle = body.split("    toggle)", 1)[1].split(";;", 1)[0]
    assert "true|1|yes|on" in toggle, toggle  # noqa: S101
    assert func  # run_cli 还在 (动作统一走它)  # noqa: S101


# ---------------------------------------------------------------- TLS 降级
def test_cli_never_disables_certificate_verification_unconditionally() -> Any:  # noqa: ANN401
    """P1-3: 无条件 `-k` / `--no-check-certificate` 不能再出现。.

    判据是"每一处跳过校验的调用都被降级闸门包住": 同一函数里必须出现 zp_tls_error 或
    zp_err_is_tls 判定 (先正常校验, 只有证书错误才降级)。.
    .
    """
    source = _read(CLI)
    assert "zp_tls_error()" in source and "zp_tls_warn()" in source  # noqa: PT018, S101
    offenders = []
    for match in re.finditer(r"-fsSk|--no-check-certificate", source):
        line = source[: match.start()].count("\n") + 1
        text = source.splitlines()[line - 1]
        column = match.start() - (source.rfind("\n", 0, match.start()) + 1)
        if "#" in text[:column]:
            continue  # 注释里提到旧写法不算
        func = _enclosing_function(source, match.start())
        if "zp_tls_error" not in func and "zp_err_is_tls" not in func:
            offenders.append(f"cli:{line}")
    assert not offenders, f"这些位置的证书校验降级没有 TLS 错误判据: {offenders}"  # noqa: S101


def test_perf_shals_never_disables_certificate_verification_unconditionally() -> Any:  # noqa: ANN401
    """test_perf_shals_never_disables_certificate_verification_unconditionally。."""
    source = _read(PERF)
    assert "_zp_perf_tls_rc()" in source  # noqa: S101
    offenders = []
    for match in re.finditer(r"-fsSk|--no-check-certificate", source):
        line = source[: match.start()].count("\n") + 1
        text = source.splitlines()[line - 1]
        column = match.start() - (source.rfind("\n", 0, match.start()) + 1)
        if "#" in text[:column] or "ZP_PERF_PROBE" in text:
            continue  # 注释 / 出口 IP 探针 (探的是 cloudflare, 与面板凭据无关)
        func = _enclosing_function(source, match.start())
        if "_zp_perf_tls_rc" not in func:
            offenders.append(f"perf.sh:{line}")
    assert not offenders, offenders  # noqa: S101


def test_agent_report_prefers_bearer_header(tmp_path: Any) -> Any:  # noqa: ANN401
    """设备凭据优先走 Authorization: Bearer (?k= 只作旧面板回退) —— P2-6。."""
    source = _read(AGENT)
    func = _function(source, "http_post")
    assert "Authorization: Bearer" in func  # noqa: S101
    assert 'zp_tls_rc "$_rc"' in func, "证书降级必须只在证书错误时发生"  # noqa: S101
    bindir = tmp_path / "bin"
    _toolchain(bindir, "mktemp", "rm", "sleep", "grep")
    log = tmp_path / "curl.log"
    fake = bindir / "curl"
    fake.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    script = f"""
set -u
log() {{ :; }}
{func}
http_post https://panel.example/c/report '{{"device":"d","k":"sec"}}' sec
printf 'rc=%s\\n' "$?"
"""
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": str(bindir)},
        timeout=20,
    check=False)
    assert "rc=0" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101
    called = log.read_text(encoding="utf-8")
    assert "Authorization: Bearer sec" in called, called  # noqa: S101
    assert "-fsSk" not in called, "首次请求必须是校验证书的那条"  # noqa: S101


def _two_attempt_curl(bindir: Any, log: Any) -> Any:  # noqa: ANN401
    """造一个 curl 替身: 第一次用 $FAKE_CURL_RC 退出, 第二次成功 (用来验降级)。."""
    bindir.mkdir(parents=True, exist_ok=True)
    state = bindir / ".count"
    fake = bindir / "curl"
    fake.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        f'n=0; [ -f "{state}" ] && n="$(cat "{state}")"\n'
        f'n=$((n + 1)); printf "%s\\n" "$n" > "{state}"\n'
        'out=""; hdr=""\n'
        'while [ $# -gt 0 ]; do\n'
        '  case "$1" in\n'
        '    -o) out="$2"; shift 2 ;;\n'
        '    -D) hdr="$2"; shift 2 ;;\n'
        '    *) shift ;;\n'
        '  esac\n'
        'done\n'
        'rc="${FAKE_CURL_RC:-0}"\n'
        '[ "$n" -gt 1 ] && rc=0\n'
        '[ -n "$out" ] && printf "body" > "$out"\n'
        '[ -n "$hdr" ] && printf "X-ZP-Sha256: 00\\r\\n" > "$hdr"\n'
        'exit "$rc"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)


def test_device_secret_fallbacks_are_http_level_only() -> Any:  # noqa: ANN401
    """P2-6: 只有面板明确拒绝 (HTTP 4xx) 才把 secret 拼回 URL。.

    超时/丢包时回退, 等于把 secret 塞进一次可能成功的请求的 URL —— 那是日志泄漏面,
    而它并不能证明"对面是旧面板"。.
    .
    """
    cli = _read(CLI)
    bench = _function(cli, "bench_run")
    assert "401|403|404" in bench, "bench 的 ?k= 回退必须只认 4xx"  # noqa: S101
    post = _function(cli, "http_post_out")
    assert '[ "$_rpo" = "22" ]' in post, "POST 的旧面板回退只认 curl 22 (HTTP 4xx/5xx)"  # noqa: S101
    agent_post = _function(_read(AGENT), "http_post")
    assert '"$_rc" != "22"' in agent_post  # noqa: S101
    perf_get = _function(_read(PERF), "zp_perf_get")
    assert "401" in perf_get and "403" in perf_get  # noqa: PT018, S101


def test_agent_reports_applied_rev_only_after_config_is_applied() -> Any:  # noqa: ANN401
    """P2-9: 心跳要显式报 applied_rev (下载≠应用), 且只在 apply_config 成功后写。."""
    agent = _read(AGENT)
    body = agent.split("心跳上报", 1)[1]
    assert '"applied_rev"' in body  # noqa: S101
    assert '"healthy"' in body  # noqa: S101
    apply_block = agent.split("if apply_config; then", 1)[1].split("\n    fi", 1)[0]
    assert "APPLIED_REV" in apply_block  # noqa: S101
    assert '"$ZP_DIR/applied.rev"' in apply_block  # noqa: S101
    # agent 重启后读回已应用版本 (不必等下一次配置变更)
    head = agent.split('LAST_REV=""', 1)[1][:600]
    assert "APPLIED_REV" in head  # noqa: S101


def test_cli_get_degrades_only_on_certificate_errors(tmp_path: Any) -> Any:  # noqa: ANN401
    """P1-3: 超时/丢包 (curl 28) 不降级; 证书错误 (curl 60) 才降级一次。."""
    source = _read(CLI)
    funcs = "\n".join(
        _function(source, name) for name in ("zp_tls_error", "zp_tls_warn", "http_get_to")
    )
    for rc, want_second in ((28, False), (35, False), (77, False), (60, True)):
        bindir = tmp_path / f"bin{rc}"
        log = tmp_path / f"curl{rc}.log"
        _two_attempt_curl(bindir, log)
        for name in ("mktemp", "rm", "cat"):
            target = shutil.which(name)
            os.symlink(target, bindir / name)  # noqa: PTH211
        script = f"""
set -u
ZP_TLS_WARNED=""
{funcs}
export FAKE_CURL_RC={rc}
http_get_to https://panel.example/c/install.sh {str(tmp_path / f'out{rc}')!r} 5 || rrc=$?
printf 'rc=%s\\n' "${{rrc:-0}}"
"""
        proc = subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", script],
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": str(bindir)},
            timeout=20,
        check=False)
        called = log.read_text(encoding="utf-8")
        assert ("-fsSk" in called) is want_second, (rc, called)  # noqa: S101
        if rc != 60:  # noqa: PLR2004
            # 丢包/超时: 不降级、不告警"证书", 并把原始退出码如实返回
            assert f"rc={rc}" in proc.stdout, proc.stdout  # noqa: S101
            assert "证书校验没通过" not in proc.stderr, proc.stderr  # noqa: S101
        else:
            # 证书错误: 降级一次, 而且说出来
            assert "rc=0" in proc.stdout, proc.stdout  # noqa: S101
            assert "证书校验没通过" in proc.stderr, proc.stderr  # noqa: S101


def test_cli_post_prefers_bearer_header(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_cli_post_prefers_bearer_header。."""
    source = _read(CLI)
    func = _function(source, "http_post_out")
    bindir = tmp_path / "bin"
    _toolchain(bindir, "mktemp", "cat", "rm")
    log = tmp_path / "curl.log"
    fake = bindir / "curl"
    fake.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    script = f"""
set -u
zp_tls_error() {{ case "${{1:-}}" in 51|60) return 0 ;; *) return 1 ;; esac; }}
zp_tls_warn() {{ :; }}
{func}
http_post_out https://panel.example/c/report 15 '{{"k":"sec"}}' sec
"""
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": str(bindir)},
        timeout=20,
    check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr  # noqa: S101
    called = log.read_text(encoding="utf-8")
    assert "Authorization: Bearer sec" in called, called  # noqa: S101
    assert "-fsSk" not in called  # noqa: S101


def test_cli_add_requires_replace_for_another_panel() -> Any:  # noqa: ANN401
    """P1-4: 已配对后再接另一台面板必须显式 --replace。."""
    body = _read(CLI)
    add = body.split("    add)", 1)[1].split("    drop)", 1)[0]
    assert "--replace" in add  # noqa: S101
    assert "zeroproxy add --replace <链接>" in add  # noqa: S101
    assert "exit 2" in add  # noqa: S101


def test_cli_update_is_pinned_to_the_install_panel() -> Any:  # noqa: ANN401
    """P1-4: update 的 base 固定为装机面板, 不认后来 add 进来的服务器。."""
    body = _read(CLI)
    update = body.split("    update)", 1)[1].split("    update-log)", 1)[0]
    assert "panel.base" in update  # noqa: S101
    assert "_pin_base" in update  # noqa: S101
    # 安装脚本必须在装机时写下这个文件, 否则老设备升级后永远缺它
    install = _read(INSTALL)
    assert '> "$ZP_DIR/panel.base"' in install  # noqa: S101


def test_cli_update_verifies_the_panel_install_script_sha256() -> Any:  # noqa: ANN401
    """test_cli_update_verifies_the_panel_install_script_sha256。."""
    body = _read(CLI)
    update = body.split("    update)", 1)[1].split("    update-log)", 1)[0]
    assert "X-ZP-Install-Sha256" in update  # noqa: S101
    assert "file_sha256" in update  # noqa: S101
    assert "header_get" in update  # noqa: S101


def test_install_probe_only_degrades_on_certificate_errors(tmp_path: Any) -> Any:  # noqa: ANN401
    """P1-3: 超时/丢包不降级 —— 只有证书错误才置 insecure。."""
    source = _read(INSTALL)
    func = _function(source, "http_probe")
    bindir = tmp_path / "bin"
    _toolchain(bindir, "mktemp", "rm", "grep")
    for name, rc, want in (("timeout", 28, ""), ("handshake", 35, ""), ("local-ca", 77, ""), ("tls", 60, "insecure")):
        script = f"""
set -u
HTTP=curl
TLS_OPTS=""
TLS_WHY=""
warn() {{ :; }}
http_get() {{ return {rc}; }}
{func}
http_probe https://panel.example/api/status || true
printf 'tls=%s\\n' "$TLS_OPTS"
"""
        proc = subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", script],
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": str(bindir)},
            timeout=20,
        check=False)
        assert f"tls={want}" in proc.stdout, (name, proc.stdout, proc.stderr)  # noqa: S101


def test_install_verifies_panel_sha256_for_downloads(tmp_path: Any) -> Any:  # noqa: ANN401
    """P1-2: 面板下发的 X-ZP-Sha256 必须比对, 不一致就丢弃。."""
    source = _read(INSTALL)
    assert "zp_verify_sha()" in source  # noqa: S101
    for site in ('zp_verify_sha "$_tmp" "$_tmp.hdr" "本地控制面', 'zp_verify_sha "$_b" "$_b.hdr"'):
        assert site in source, f"缺摘要闸门: {site}"  # noqa: S101
    func = _function(source, "zp_verify_sha")
    bindir = tmp_path / "bin"
    _toolchain(bindir, "mktemp", "rm", "grep", "cut", "head", "sed", "tr")
    digest = "a" * 64
    fake = bindir / "sha256sum"
    fake.write_text(f"#!/bin/sh\nprintf '%s  %s\\n' {digest} \"$1\"\n", encoding="utf-8")
    fake.chmod(0o755)
    target = tmp_path / "blob"
    target.write_bytes(b"payload")
    hdr = tmp_path / "blob.hdr"

    script = f"""
set -u
warn() {{ printf 'WARN %s\\n' "$*" >&2; }}
note() {{ :; }}
{func}
zp_verify_sha {str(target)!r} {str(hdr)!r} 测试 || rc=$?
printf 'rc=%s\\n' "${{rc:-0}}"
"""
    hdr.write_text("X-ZP-Sha256: " + "b" * 64 + "\r\n", encoding="utf-8")
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": str(bindir)},
        timeout=20,
    check=False)
    assert "rc=1" in proc.stdout, (proc.stdout, proc.stderr)  # noqa: S101
    hdr.write_text("X-ZP-Sha256: " + digest + "\r\n", encoding="utf-8")
    proc = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": str(bindir)},
        timeout=20,
    check=False)
    assert "rc=0" in proc.stdout, (proc.stdout, proc.stderr)  # noqa: S101


# ---------------------------------------------------------------- 供应链 (面板侧)  # noqa: ERA001
def test_pinned_sha256_table_holds_official_release_digests() -> Any:  # noqa: ANN401
    """test_pinned_sha256_table_holds_official_release_digests。."""
    from zeroproxy import router_client as rc  # noqa: PLC0415

    # mihomo: CORE_VERSION 的每一档都要有固定摘要, 否则面板只能回到"警告 + 未校验"
    for arch in rc.ARCHES:
        name = rc.asset_name(arch)
        assert re.fullmatch(r"[0-9a-f]{64}", rc.expected_sha256(name)), name  # noqa: S101
    # dae: 同上  # noqa: ERA001
    for arch in rc.PERF_ASSET:
        assert re.fullmatch(r"[0-9a-f]{64}", rc.expected_sha256(rc.PERF_ASSET[arch])), arch  # noqa: S101


def test_verify_asset_rejects_a_tampered_payload(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_verify_asset_rejects_a_tampered_payload。."""
    from zeroproxy import router_client as rc  # noqa: PLC0415

    blob = tmp_path / "blob.gz"
    blob.write_bytes(b"tampered")
    real = hashlib.sha256(b"genuine").hexdigest()
    monkeypatch.setattr(rc, "PINNED_SHA256", {**rc.PINNED_SHA256, "fake-asset.gz": real})
    monkeypatch.setattr(rc, "SUPPLY_VERIFY", True)
    ok, why = rc.verify_asset(str(blob), "fake-asset.gz", kind="测试")
    assert not ok and "sha256" in why  # noqa: PT018, S101
    # 没登记的资产: 如实记录后放行 (绝不静默当"校验过")
    ok, why = rc.verify_asset(str(blob), "unknown-asset.gz", kind="测试")
    assert ok and "未校验" in why  # noqa: PT018, S101


def test_agent_sha256_matches_dist_sumfile() -> Any:  # noqa: ANN401
    """test_agent_sha256_matches_dist_sumfile。."""
    from zeroproxy import router_client as rc  # noqa: PLC0415

    sums = os.path.join(DIST, "SHA256SUMS")  # noqa: PTH118
    assert os.path.isfile(sums), "dist/SHA256SUMS 不存在 —— 重跑 scripts/build-agent.sh"  # noqa: PTH113, S101
    entries = {}
    with open(sums, encoding="utf-8") as fh:  # noqa: PTH123
        for line in fh:
            parts = line.split()
            if len(parts) >= 2:  # noqa: PLR2004
                entries[parts[-1]] = parts[0]
    assert len(entries) >= 6, entries  # noqa: PLR2004, S101
    for arch in rc.ARCHES:
        name = f"zpcore-{arch}-{rc.AGENT_VERSION}.gz"
        if name not in entries:
            continue  # mips64/mips64le 是"不发"的档 (路由器会退回固件界面)
        assert rc.agent_sha256(arch) == entries[name], name  # noqa: S101
        disk = os.path.join(DIST, name)  # noqa: PTH118
        if not os.path.isfile(disk):  # noqa: PTH113
            # 制品出 git (方案 A) 之后, 新克隆 / CI 磁盘上没有 .gz —— 摘要与
            # 文件的一致性只能在构建过的机器 (开发机 / 跑过 build-agent) 上核。
            continue
        digest = hashlib.sha256()
        with open(disk, "rb") as fh:  # noqa: PTH123
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        assert digest.hexdigest() == entries[name], f"{name} 的 SHA256SUMS 与文件不一致"  # noqa: S101
    # 旧版本制品不能留在 dist 里 (面板按 AGENT_VERSION 挑文件)
    stale = [n for n in os.listdir(DIST) if n.endswith(".gz") and f"-{rc.AGENT_VERSION}.gz" not in n]  # noqa: PTH208
    assert not stale, f"dist 里还有旧版本制品: {stale}"  # noqa: S101
    # 清单条目集合必须恰好是这六档 —— 防「多登记一档」(mips64/mips64le 在 ARCHES 里
    # 但不随常规构建发布, 见 build-agent.sh 的 COMMON 与 ALL)。
    expected_sums = {f"zpcore-{a}-{rc.AGENT_VERSION}.gz" for a in _SHIPPED_ARCHES}
    assert set(entries) == expected_sums, (  # noqa: S101
        f"SHA256SUMS 条目集合漂移: 实际={sorted(entries)} 期望={sorted(expected_sums)} —— "
        "真要发布更多架构, 请同步更新 _SHIPPED_ARCHES 与 build-agent.sh 的 COMMON"
    )


#: build-agent.sh 常规构建 (COMMON) 发布的六档。mips64/mips64le 只有 `all` 模式才构建,
#: 历史上 14 个版本全部只发这六档 —— 入库集合按它钉住 (Wave B2 第 1 项防增长)。
_SHIPPED_ARCHES = ("amd64", "arm64", "armv6", "armv7", "mips", "mipsle")


def test_dist_tracked_set_is_pinned() -> None:
    """防增长: dist/ 的**入库文件集合**必须恰好是 SHA256SUMS (信任锚)。.

    根因 (Wave B2 第 1 项): .git 曾 325MB, 几乎全部来自 client/agent/dist/ ——
    14 个 agent 版本各 6 份 .gz, 旧版本永不删除, 每版再净增约 18MB。方案 A
    (2026-12-25 拍板) 已让制品出 git: .gz 走 GitHub Release 资产 (release.py
    step_assets 上传, 面板惰性拉取), dist/ 入库的只剩 SHA256SUMS —— 拉下来的
    制品拿它验摘要, 它是留在 git 里的信任锚。本测试钉住「入库集合」: 任何
    .gz 想通过 `git add -A` 偷偷回归 (或第 7/8 档、临时产物混进来) 都会红。
    工作区侧的「旧版本不留存」由 test_agent_sha256_matches_dist_sumfile 把守,
    两者合起来 = 工作区与 git 两个维度都不许悄悄长。
    """
    dist_rel = os.path.join("backend", "zeroproxy", "client", "agent", "dist")  # noqa: PTH118
    try:
        res = subprocess.run(  # noqa: S603
            ["git", "ls-files", "--", dist_rel], cwd=ROOT, capture_output=True, text=True,  # noqa: S607
            timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git 不可用")
    if res.returncode != 0 or not os.path.exists(os.path.join(ROOT, ".git")):  # noqa: PTH110, PTH118
        pytest.skip("不是 git checkout (tarball 运行时没有索引可查)")
    # 比对**去前缀后的相对路径**而不是 basename: 子目录里的同名副本 (如
    # dist/backup/zpcore-amd64-….gz) 也要被钉出来。
    tracked = {os.path.relpath(p, dist_rel) for p in res.stdout.splitlines() if p.strip()}

    expected = {"SHA256SUMS"}
    assert tracked == expected, (  # noqa: S101
        f"dist 入库集合漂移 (方案 A 之后只该有信任锚 SHA256SUMS): "
        f"多出={sorted(tracked - expected)} 缺少={sorted(expected - tracked)} —— "
        ".gz 制品走 Release 资产, 不该再进 git (见 scripts/release.py step_assets)"
    )


def test_install_script_sha256_header_matches_rendered_script() -> Any:  # noqa: ANN401
    """test_install_script_sha256_header_matches_rendered_script。."""
    from zeroproxy import router_client as rc  # noqa: PLC0415

    body = rc.render_script("https://panel.example:8899", "deadbeef")
    assert rc.sha256_hex(body.encode("utf-8")) == rc.install_script_sha256(  # noqa: S101
        "https://panel.example:8899", "deadbeef",
    )


# ---------------------------------------------------------------- 心跳报文
def test_report_fields_use_device_capabilities_and_measured_bench(tmp_path: Any) -> Any:  # noqa: ANN401
    """Heartbeat telemetry must come from caps and the saved bench result."""
    source = open(AGENT, encoding="utf-8").read()  # noqa: PTH123
    funcs = "\n".join(
        _function(source, name)
        for name in ("json_escape", "caps_get", "ipv6_flag", "tun_mtu_flag", "report_fields_json")
    )
    (tmp_path / "caps").write_text(
        "schema=2\nipv6=0\ntun_mtu=1420\noffload=1\n",
        encoding="utf-8",
    )
    (tmp_path / "bench").write_text(
        "direct_kbps=1200\nproxy_kbps=500\n",
        encoding="utf-8",
    )
    script = f"""
set -u
ZP_DIR={str(tmp_path)!r}
ZP_STATE="$ZP_DIR/.state"
ZP_VERSION=1.2.3
DP_REPORT=tun
COV_REPORT=full
OVERRIDE=off
{funcs}
report_fields_json
"""
    proc = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert proc.returncode == 0, proc.stderr  # noqa: S101
    report = json.loads(proc.stdout)
    assert report["ipv6"] == "0"  # noqa: S101
    assert report["mtu"] == "1420"  # noqa: S101
    assert report["offload"] == "1"  # noqa: S101
    assert report["bench_direct"] == "1200"  # noqa: S101
    assert report["bench_proxy"] == "500"  # noqa: S101
    assert report["override"] == "off"  # noqa: S101


def test_report_fields_include_each_level_reason_when_nothing_is_covered(tmp_path: Any) -> Any:  # noqa: ANN401
    """When no datapath works, the heartbeat must explain all failed levels."""
    source = open(AGENT, encoding="utf-8").read()  # noqa: PTH123
    funcs = "\n".join(
        _function(source, name)
        for name in ("json_escape", "caps_get", "ipv6_flag", "tun_mtu_flag", "report_fields_json")
    )
    (tmp_path / "caps").write_text(
        "schema=2\nipv6=0\ntun_mtu=1500\nwhy.tun=no tun\nwhy.tproxy=no nft\nwhy.redirect=no ipt\n",
        encoding="utf-8",
    )
    script = f"""
set -u
ZP_DIR={str(tmp_path)!r}
ZP_STATE="$ZP_DIR/.state"
ZP_VERSION=1.2.3
DP_REPORT=none
COV_REPORT=none
OVERRIDE=
{funcs}
report_fields_json
"""
    proc = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert proc.returncode == 0, proc.stderr  # noqa: S101
    report = json.loads(proc.stdout)
    assert report["why"] == "tun: no tun · tproxy: no nft · redirect: no ipt"  # noqa: S101


def test_switch_core_does_not_claim_success_when_api_never_starts(tmp_path: Any) -> Any:  # noqa: ANN401
    """A failed core start must not create the core.up success marker."""
    source = open(AGENT, encoding="utf-8").read()  # noqa: PTH123
    func = _function(source, "switch_core").replace(
        "/etc/init.d/zeroproxy", str(tmp_path / "initd"),
    )
    initd = tmp_path / "initd"
    initd.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    initd.chmod(0o755)
    script = f"""
set -u
ZP_DIR={str(tmp_path)!r}
sleep() {{ :; }}
local_api_ready() {{ return 1; }}
http_get() {{ return 7; }}
flush_dns() {{ :; }}
{func}
switch_core on
printf 'rc=%s\\n' "$?"
"""
    proc = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert "rc=1" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101
    assert not (tmp_path / "core.up").exists()  # noqa: S101


def test_wait_core_api_uses_a_single_short_probe() -> Any:  # noqa: ANN401
    """The outer readiness loop must not multiply the panel HTTP retry budget."""
    source = open(INSTALL, encoding="utf-8").read()  # noqa: PTH123
    func = _function(source, "wait_core_api")
    script = f"""
set -u
ZP_API=127.0.0.1:9090
calls=0
sleep() {{ :; }}
http_get() {{ calls=999; return 1; }}
http_probe_once() {{ calls=$((calls + 1)); return 0; }}
{func}
wait_core_api
printf 'rc=%s calls=%s\\n' "$?" "$calls"
"""
    proc = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert "rc=0 calls=1" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101


def test_run_with_timeout_returns_as_soon_as_command_exits() -> Any:  # noqa: ANN401
    """A fast validator must not consume the whole timeout budget."""
    source = open(INSTALL, encoding="utf-8").read()  # noqa: PTH123
    func = _function(source, "run_with_timeout")
    script = f"""
set -u
{func}
run_with_timeout 30 /bin/sh -c 'exit 0'
printf 'ok=%s\\n' "$?"
run_with_timeout 30 /bin/sh -c 'exit 7'
printf 'bad=%s\\n' "$?"
"""
    proc = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    assert "ok=0" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101
    assert "bad=7" in proc.stdout, proc.stdout + proc.stderr  # noqa: S101


def test_router_cgi_reports_actual_wan_directions_and_unknowns(tmp_path: Any) -> Any:  # noqa: ANN401
    """Read each real counter independently; unavailable counters stay unknown."""
    import json  # noqa: PLC0415
    zdir = tmp_path / "zp"
    zdir.mkdir()
    (zdir / "ui.token").write_text("counter-test\n")
    (zdir / "applied.rev").write_text("revision-123\n")
    netdir = tmp_path / "net" / "wan-test" / "statistics"
    netdir.mkdir(parents=True)
    (netdir / "rx_bytes").write_text("8000\n")
    (netdir / "tx_bytes").write_text("2000\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    ip = bindir / "ip"
    ip.write_text('#!/bin/sh\nif [ "$1 $2 $3" = "route show default" ]; then echo "default via 192.0.2.1 dev wan-test"; else exit 1; fi\n')
    ip.chmod(0o755)
    source = open(CGI, encoding="utf-8").read()  # noqa: PTH123
    source = source.replace("ZP_DIR=/etc/zeroproxy", f"ZP_DIR={zdir}")
    source = source.replace("TOKFILE=/etc/zeroproxy/ui.token", f"TOKFILE={zdir / 'ui.token'}")
    source = source.replace("PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"PATH={bindir}:/usr/bin:/bin:/usr/sbin:/sbin")
    source = source.replace("/sys/class/net/", str(tmp_path / "net") + "/")
    script = tmp_path / "cgi"
    script.write_text(source)
    def read_status() -> Any:  # noqa: ANN401
        """read_status。."""
        result = subprocess.run(["/bin/sh", str(script)], env={**os.environ,"QUERY_STRING":"a=status&k=counter-test","REQUEST_METHOD":"GET"},capture_output=True,text=True,timeout=10, check=False)  # noqa: S603
        assert result.returncode == 0, result.stderr  # noqa: S101
        return json.loads(result.stdout.split("\n\n",1)[1])
    result = read_status()
    assert (result["wan"],result["wan_rx"],result["wan_tx"]) == ("10000","8000","2000")  # noqa: S101
    assert result["applied_rev"] == "revision-123"  # noqa: S101
    (netdir / "rx_bytes").unlink()
    result = read_status()
    assert result["wan"] == result["wan_rx"] == result["wan_tx"] == ""  # noqa: S101


@pytest.mark.parametrize("fail_move", [False, True])
def test_luci_upgrade_refreshes_offline_wrapper_without_losing_previous_file(tmp_path: Any, fail_move: Any) -> Any:  # noqa: ANN401
    """Offline repair must restore the new host-aware wrapper after an upgrade."""
    source = _read(INSTALL)
    start = source.index("luci_builtin() {")
    end = source.index("\n# 把内置的三件套", start)
    builtin = source[start:end]
    cache = _function(source, "luci_builtin_cache")
    bindir = tmp_path / "bin"
    _toolchain(bindir, "cat", "head", "mkdir", "rm", *([] if fail_move else ["mv"]))
    if fail_move:
        move = bindir / "mv"
        move.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        move.chmod(0o755)
    cached = tmp_path / "luci"
    cached.mkdir()
    old = "'use strict';\n// old fixed-height wrapper\n"
    (cached / "status.js").write_text(old, encoding="utf-8")
    for name in ("menu.json", "acl.json"):
        (cached / name).write_text('{"custom":"preserve"}\n', encoding="utf-8")
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", _function(source, "ui_file_ok") + "\n" + builtin + "\n" + cache + "\nluci_builtin_cache"],
        env={**os.environ, "PATH": str(bindir), "ZP_DIR": str(tmp_path)},
        capture_output=True, text=True, timeout=10,
    check=False)
    assert result.returncode == 0, result.stderr  # noqa: S101
    expected = old if fail_move else _read(os.path.join(os.path.dirname(CGI), "status.js"))  # noqa: PTH118, PTH120
    assert (cached / "status.js").read_text(encoding="utf-8") == expected  # noqa: S101
    assert (cached / "menu.json").read_text(encoding="utf-8") == '{"custom":"preserve"}\n'  # noqa: S101
    assert not list(cached.glob("*.new.*"))  # noqa: S101


def _control_loop_script(tmp_path: Any) -> Any:  # noqa: ANN401
    """Run the shipped loop with network/data-plane adapters replaced by fixtures."""
    source = _read(AGENT)
    servers = tmp_path / "servers"
    servers.mkdir()
    for name in ("one", "two"):
        (servers / f"{name}.json").write_text(json.dumps({"base": f"https://{name}", "id": name, "secret": "secret"}))
    functions = "\n".join(_function(source, n) for n in (
        "field_of", "key_of", "server_files", "count_servers", "remember_control",
        "json_get", "json_get_bool", "retry_delay", "diagnostic_payload", "accept_diagnostic", "installation_payload", "installation_ack",
    ))
    prelude = f"""
ZP_DIR={str(tmp_path)!r}
SERVERS="$ZP_DIR/servers"
ZP_VERSION=test
LAST_REV=same
LAST_PULL=$(date +%s)
FAILS=0
STABLE_COUNT=0
STABLE_THRESHOLD=3
SLEEP_STABLE=30
SLEEP_UNSTABLE=5
ROUND=0
SWITCH_PENDING=''
{functions}
migrate_servers() {{ ROUND=$((ROUND + 1)); }}
refresh_state() {{ :; }}
ui_url() {{ :; }}
zp_live_mode() {{ printf 'tun'; }}
actual_covered() {{ printf 'full'; }}
core_up() {{ return 1; }}
proxy_up() {{ return 1; }}
perf_intending() {{ return 1; }}
report_fields_json() {{ printf '{{}}'; }}
revision_read() {{ :; }}
revision_write() {{ :; }}
revision_vector() {{ printf 'same'; }}
log() {{ printf '%s\\n' "$*"; }}
switch_core() {{ printf 'SWITCH=%s\\n' "$1"; }}
wait_runtime() {{ return 0; }}
revision_commit() {{ :; }}
apply_config() {{ return 0; }}
"""
    return prelude, source[source.index("while true; do"):]


def test_agent_outage_backoff_counts_failed_rounds(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_agent_outage_backoff_counts_failed_rounds。."""
    prelude, loop = _control_loop_script(tmp_path)
    adapters = """
exchange_panels() { :; }
sleep() { printf 'DELAY=%s\\n' "$1"; [ "$ROUND" -lt 4 ] || exit 0; }
"""
    result = subprocess.run(["sh", "-c", prelude + adapters + loop], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    assert re.findall(r"DELAY=(\d+)", result.stdout) == ["5", "10", "20", "30"]  # noqa: S101
    assert result.stdout.count("第 1 次") == 1  # noqa: S101
    assert "SWITCH=" not in result.stdout  # noqa: S101


def test_agent_partial_outage_preserves_other_panels_off_intent(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_agent_partial_outage_preserves_other_panels_off_intent。."""
    prelude, loop = _control_loop_script(tmp_path)
    adapters = """
remember_control https://two false
exchange_panels() {
    printf '%s' '{"desired":true,"rev":"0123456789abcdef"}' > "$EXCHANGE_DIR/one.json.response"
}
sleep() { exit 0; }
"""
    result = subprocess.run(["sh", "-c", prelude + adapters + loop], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    assert "SWITCH=on" not in result.stdout  # noqa: S101


def test_agent_resumes_after_offline_panel_explicitly_releases_off(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_agent_resumes_after_offline_panel_explicitly_releases_off。."""
    prelude, loop = _control_loop_script(tmp_path)
    adapters = """
remember_control https://two false
exchange_panels() {
    printf '%s' '{"desired":true,"rev":"0123456789abcdef"}' > "$EXCHANGE_DIR/one.json.response"
    if [ "$ROUND" -ge 2 ]; then
        printf '%s' '{"desired":true,"rev":"0123456789abcdef"}' > "$EXCHANGE_DIR/two.json.response"
    fi
}
sleep() { [ "$ROUND" -lt 2 ] || exit 0; }
"""
    result = subprocess.run(["sh", "-c", prelude + adapters + loop], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    assert result.stdout.count("SWITCH=on") == 1  # noqa: S101
    assert (tmp_path / "revisions" / "two.control").read_text().strip() == "true"  # noqa: S101


def test_agent_recovery_resets_outage_backoff(tmp_path: Any) -> Any:  # noqa: ANN401
    """test_agent_recovery_resets_outage_backoff。."""
    prelude, loop = _control_loop_script(tmp_path)
    adapters = """
exchange_panels() {
    if [ "$ROUND" -eq 3 ]; then
        printf '%s' '{"desired":false,"rev":"0123456789abcdef"}' > "$EXCHANGE_DIR/one.json.response"
    fi
}
sleep() { printf 'DELAY=%s\\n' "$1"; [ "$ROUND" -lt 5 ] || exit 0; }
"""
    result = subprocess.run(["sh", "-c", prelude + adapters + loop], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603, S607
    assert result.returncode == 0, result.stderr  # noqa: S101
    assert re.findall(r"DELAY=(\d+)", result.stdout) == ["5", "10", "5", "5", "10"]  # noqa: S101


@pytest.mark.parametrize("state, sockets, expected, inherited", [  # noqa: PT006
    (None, ('tcp LISTEN 0 128 0.0.0.0:80 *:* users:(("nginx",pid=8,fd=3))\n'
            'udp UNCONN 0 0 0.0.0.0:8443 *:*'), 0, "32001/udp [public]"),
    (None, 'tcp LISTEN 0 128 0.0.0.0:8443 *:* users:(("other",pid=8,fd=3))', 1, "other"),
    ({"nodes": {"vless-xhttp": False}, "ports": {"hysteria": 32000}, "hysteria_hopping": False},
     "", 0, "32000/udp [public]"),
])
def test_server_deployment_preflight_plan(tmp_path: Any, state: Any, sockets: Any, expected: Any, inherited: Any) -> Any:  # noqa: ANN401, E501, RUF100
    """test_server_deployment_preflight_plan。."""
    with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as source:  # noqa: PTH118, PTH123
        installer = source.read()
    if state is not None:
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "state.json").write_text(json.dumps(state))
    scripts = [_function(installer, name) for name in ("deployment_ports", "deployment_preflight")]
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", "\n".join(scripts) + """
        info() { printf '%s\\n' "$*"; }
        ss() { printf '%s\\n' "$SOCKETS"; }
        ufw() { [ "$1" = status ] || exit 125; printf '%s\\n' 'Status: active'; }
        PORT_PLAN="$(deployment_ports)" && deployment_preflight
        """],
        env={**os.environ, "ZP_HOME": str(tmp_path), "PANEL_PORT": "8899",
             "BIND_PORT": "9900", "SOCKETS": sockets},
        capture_output=True, text=True, timeout=10,
    check=False)
    assert result.returncode == expected, result.stdout + result.stderr  # noqa: S101
    assert inherited in result.stdout  # noqa: S101
    assert "云安全组: 未检查" in result.stdout  # noqa: S101
    assert "51820/udp" not in result.stdout  # noqa: S101
    if state is not None:
        assert "8445/tcp" not in result.stdout  # noqa: S101
        assert "31001/udp" not in result.stdout  # noqa: S101
