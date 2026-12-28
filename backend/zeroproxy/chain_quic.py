"""链式代理的 QUIC 内层 —— 用 Hysteria 2 (QUIC/UDP) 承载「入口 → 落地」那一跳。. # noqa: CPY001, EXE002.

为什么要有它
------------
默认的链式内层是 VLESS + TCP + Reality: 客户端的 TCP 被装进两段 TCP 里
(客户端→入口 一段, 入口→落地 一段), 也就是 **TCP over TCP**。跨洋链路的 RTT
有 170-200ms, 内层 TCP 的拥塞窗口爬升本来就慢, 一旦丢包两层各自重传、互相等对方
—— 真机实测香港→美东单流只有 ~62 Mbps, 4 并发才 147 Mbps, 而同一台机器上单层
Reality 转发能跑到 200+ MB/s (瓶颈在网络路径, 不在 CPU)。

换成 QUIC/UDP (Hysteria 2) 后: 没有 TCP 队头阻塞, 没有双层重传的互相拖累,
UDP 传输也不受运营商对长肥管道 TCP 的整形影响。

为什么用面板托管进程, 而不是再加 systemd 单元
----------------------------------------------
落地端要开一个**独立**的 UDP 监听 (独立密码, 可单独吊销), 入口端要跑一个本地
hysteria 客户端把 SOCKS5 交给 Xray 当出站 —— 两个角色都是"按需存在"的。做成面板
的子进程有三个好处:

  * 本地开发环境与生产走**同一条代码路径** (都能起、都能测), 不需要 systemd;
  * 老部署「面板内升级」完就能用, 不依赖 install.sh / upgrade.sh 再跑一遍;
  * 面板进程 (systemd, Restart=always) 在启动时与每次落地后各 sync 一次, 还有
    看门线程兜底 —— 子进程被一起收走也能自动拉回来。

拓扑 (以入口端视角)
------------------
  客户端 ──VLESS/Reality──▶ 入口 Xray ──routing──▶ socks 出站
                                                     │
                                     127.0.0.1:<hy_socks_port>
                                                     ▼
                                            hysteria client (本地)
                                                     │ QUIC/UDP
                                                     ▼
                                            hysteria server (落地端) ──▶ 外网

落地端那一侧只需要跑 server; 入口端那一侧只需要跑 client。两端都不跑时不留进程。.
.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from . import config, services
from .config import paths

#: 落地端 QUIC 内层的默认 UDP 端口 (8447 是 Reality 内层的 TCP 端口)
DEFAULT_PORT = 8448
#: 入口端本地 SOCKS5 端口的起始值 (面板自动往后找空闲的)
SOCKS_PORT_BASE = 8470

#: 看门线程的巡检间隔: 子进程意外退出后最多这么久被拉回来
SUPERVISE_INTERVAL = 20.0

_LOCK = threading.Lock()
#: 我们拉起来的进程: key -> (Popen, 配置指纹)
_PROCS: dict[str, tuple[subprocess.Popen, str]] = {}

#: 一个 YAML 双引号标量的安全转义 (密码里可能有引号/反斜杠)
_YAML_UNSAFE = str.maketrans({"\\": "\\\\", '"': '\\"'})


def binary() -> str | None:
    """Hysteria 二进制路径 (没有就说明这台机器上还没装, 所有功能静默降级)。."""
    return services.bin_path("hysteria2")


def work_dir() -> str:
    """work_dir。."""
    return paths()["chain_quic_dir"]


def _yq(value: str) -> str:
    return '"' + str(value).translate(_YAML_UNSAFE) + '"'


def _log(message: str) -> None:
    """把面板侧的关键事件写进 `data/chain-quic/panel.log`。.

    证书重签 / 指纹读取失败这类事既不在子进程日志里, 也没有稳定可写的系统审计
    出口 (sync 可能由 apply 的独立进程或看门线程调用), 所以单独落一份 —— 出了
    "链路突然连不上"时, 这是排查的第一手线索。.
    .
    """
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        with open(os.path.join(_ensure_dir(), "panel.log"), "a", encoding="utf-8") as fh:  # noqa: PTH118, PTH123
            fh.write(line)
    except OSError:
        pass


# ---------------------------------------------------------------- 落地端 (server)  # noqa: ERA001

def exit_sni(state: dict) -> str:
    """QUIC 内层使用的 SNI。.

    hysteria 服务端会按 SNI 选证书, SNI 与证书 SAN 对不上会直接 TLS 告警
    (真机实测: 留空 / 用 IP 字面量都会失败), 所以证书是我们自己按这个值自签的,
    入口端拿配对码里的同一个值来连 —— 两端由构造保证一致。

    有域名就用域名 (看起来就是普通 TLS); 只有 IP 的部署退回本机 Reality 的伪装
    SNI, 反正证书在我们手上。.
    .
    """
    domain = str(state.get("domain") or "")
    if services.is_domain(domain):
        return domain
    fallback = str((state.get("reality") or {}).get("server_name") or "")
    return fallback or "www.microsoft.com"


def ensure_exit_cert(state: dict) -> tuple[bool, str]:
    """确保 QUIC 内层的自签证书存在, 且 SAN 与当前 SNI 一致。.

    重签 = 证书 DER 指纹变了 = 所有既有入口条目里的 `hy_cert_sha256` 当场过期
    (客户端会报 `no certificate matches the pinned hash`)。这件事以前只在
    hysteria 日志里可见 (P2-7), 现在重签时写 `panel.log`, 并在返回说明里带出来 ——
    `sync()` 会把说明挂到「重载服务」那一步, 用户当场能看到"需要重新配对"。.
    .
    """
    sni = exit_sni(state)
    cert, key = _cert_paths()
    if os.path.exists(cert) and os.path.exists(key) and _cert_sans(cert) == {sni}:  # noqa: PTH110
        return True, ""
    # key 还在而 cert 被删掉, 同样意味着"以前配过一对": 新指纹一样会让旧 pin 失效
    had_cert = os.path.exists(cert) or os.path.exists(key)  # noqa: PTH110
    ok, detail = services.generate_self_signed(sni, cert, key)
    if not ok:
        _log(f"落地端 QUIC 证书生成失败 (SAN={sni}): {detail}")
        return ok, detail
    if had_cert:
        reason = f"落地端 QUIC 证书已按 SNI {sni} 重签; 既有入口条目的证书指纹已失效, 需重新配对"
        _log(reason)
        return True, reason
    _log(f"落地端 QUIC 证书已生成 (SAN={sni})")
    return True, ""


def cert_pin() -> tuple[str, str]:
    """落地端自签证书 DER 的 SHA-256 指纹 → (pin, 读取失败原因)。.

    * 证书文件不存在: 这台机器还没配 QUIC 内层, 返回 `("", "")` —— 不是错误;
    * 文件存在但读不出来 (损坏 / 权限 / 缺 cryptography): 返回 `("", 原因)` 并
      写 `panel.log`。旧实现把两种情况都压成空串, 调用方分不清"没开 QUIC"和
      "读取失败", `chain.exit_code` 于是静默退回 v1 (P3-2)。.
    .
    """
    path = paths()["chain_quic_cert"]
    if not os.path.exists(path):  # noqa: PTH110
        return "", ""
    try:
        from cryptography import x509  # noqa: PLC0415
        from cryptography.hazmat.primitives.serialization import Encoding  # noqa: PLC0415

        with open(path, "rb") as fh:  # noqa: PTH123
            cert = x509.load_pem_x509_certificate(fh.read())
        return hashlib.sha256(cert.public_bytes(encoding=Encoding.DER)).hexdigest(), ""
    except Exception as exc:  # noqa: BLE001
        reason = f"落地端 QUIC 证书指纹读取失败: {exc.__class__.__name__}: {exc}"
        _log(reason)
        return "", reason


def cert_sha256() -> str:
    """(兼容旧调用方) 落地端证书指纹; 读不出来返回空串, 原因见 `cert_pin` / panel.log。."""
    return cert_pin()[0]


def _cert_paths() -> tuple[str, str]:
    base = work_dir()
    return os.path.join(base, "cert.pem"), os.path.join(base, "key.pem")  # noqa: PTH118


def _cert_sans(cert_file: str) -> set[str]:
    """读证书里现有的 SAN (只用于判断"要不要重签")。."""
    try:
        from cryptography import x509  # noqa: PLC0415

        with open(cert_file, "rb") as fh:  # noqa: PTH123
            cert = x509.load_pem_x509_certificate(fh.read())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        return {str(name.value) for name in san}
    except Exception:  # noqa: BLE001 - 读不出来就当作"需要重签"
        return set()


_EXIT_AUTH_SCRIPT = """#!{python}
import hmac
import json
import os
import sys

auth = sys.argv[2] if len(sys.argv) > 2 else ""
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exit-auth.json")
try:
    with open(path, encoding="utf-8") as fh:
        entries = json.load(fh)
except Exception:
    sys.exit(1)
for entry in entries:
    secret = str(entry.get("password") or "")
    if secret and hmac.compare_digest(auth, secret):
        sys.stdout.write(str(entry.get("id") or "exit"))
        sys.exit(0)
sys.exit(1)
"""


def exit_credentials(state: dict) -> list[dict[str, str]]:
    """落地端 QUIC 生效凭据清单 (主凭据 + 各入口独立授权 grants)。."""
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    creds: list[dict[str, str]] = []
    primary = str(exit_cfg.get("hy_password") or "")
    if primary:
        creds.append({"id": "primary", "password": primary})
    for grant in exit_cfg.get("grants") or []:
        if not isinstance(grant, dict):
            continue
        pw = str(grant.get("hy_password") or "")
        gid = str(grant.get("id") or "")
        if pw and gid:
            creds.append({"id": f"grant-{gid}", "password": pw})
    return creds


def write_exit_auth(state: dict) -> str:
    """多凭据落地端写入 exit-auth.json / exit-auth.py, 返回命令脚本路径。."""
    base = _ensure_dir()
    auth_json = os.path.join(base, "exit-auth.json")  # noqa: PTH118
    auth_script = os.path.join(base, "exit-auth.py")  # noqa: PTH118
    creds = exit_credentials(state)
    config.atomic_write_json(auth_json, creds, mode=0o600)
    config.atomic_write_text(
        auth_script,
        _EXIT_AUTH_SCRIPT.format(python=sys.executable or "/usr/bin/python3"),
        mode=0o700,
    )
    return auth_script


def server_config(state: dict) -> str:
    """落地端的 QUIC 监听配置 (独立端口 + 独立密码/多入口授权 + 同样的伪装站点)。."""
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    masq = (state.get("hysteria_masquerade") or {}).get("url") or ""
    masqr = (
        "masquerade:\n"
        "  type: proxy\n"
        "  proxy:\n"
        f"    url: {_yq(masq)}\n"
        "    rewriteHost: true\n"
        if masq
        else ""
    )
    creds = exit_credentials(state)
    if len(creds) > 1:
        auth_cmd = os.path.join(work_dir(), "exit-auth.py")  # noqa: PTH118
        auth_block = (
            "auth:\n"
            "  type: command\n"
            f"  command: {_yq(auth_cmd)}\n"
            f"# auth-hash: {hashlib.sha256(json.dumps(creds, sort_keys=True).encode()).hexdigest()[:16]}\n"
        )
    else:
        auth_block = (
            "auth:\n"
            "  type: password\n"
            f"  password: {_yq(exit_cfg.get('hy_password') or '')}\n"
        )
    return (
        "# 由 ZeroProxy 面板自动生成 — 链式代理的内层 QUIC 监听 (Hysteria 2)\n"
        "# 只给「入口端」用: 独立端口 + 独立密码, 与主 Hysteria 2 节点互不影响\n"
        f"listen: :{int(exit_cfg.get('hy_port') or DEFAULT_PORT)}\n"
        "tls:\n"
        f"  cert: {paths()['chain_quic_cert']}\n"
        f"  key: {paths()['chain_quic_key']}\n"
        f"{auth_block}"
        f"{masqr}"
        "bandwidth:\n"
        "  down: 1 gbps\n"
        "  up: 500 mbps\n"
        "quic:\n"
        "  initStreamReceiveWindow: 8388608\n"
        "  maxStreamReceiveWindow: 26843545\n"
        "  initConnReceiveWindow: 20971520\n"
        "  maxConnReceiveWindow: 67108864\n"
        "  maxIdleTimeout: 30s\n"
        "  udpIdleTimeout: 60s\n"
        "  disablePathMTUDiscovery: false\n"
    )


# ---------------------------------------------------------------- 入口端 (client)  # noqa: ERA001

def client_config(entry: dict, state: dict | None = None) -> str:  # noqa: ARG001
    """入口端的本地 hysteria 客户端 (SOCKS5 只监听 127.0.0.1, 给 Xray 当出站用)。.

    Hysteria 2 用 `insecure: true` + `pinSHA256` 固定对端证书。`state` 保留在签名里
    兼容旧调用方, 证书身份必须来自配对码并保存在 entry 上, 不能读入口端自己的证书。.
    .
    """
    lines: list[str] = [
        "# 由 ZeroProxy 面板自动生成 — 链式代理的内层 QUIC 客户端",
        "# 只监听回环: 出口是 Xray 的 socks 出站, 不对局域网暴露",
        f"server: {entry['host']}:{int(entry.get('hy_port') or DEFAULT_PORT)}",
        f"auth: {_yq(entry.get('hy_pw') or '')}",
        "tls:",
        f"  sni: {entry.get('hy_sni') or ''}",
    ]
    lines.append("  insecure: true")
    # 新版配对码携带落地端证书指纹。`insecure: true` 跳过 CA 校验, 但 hysteria 在
    # 同时给了 `pinSHA256` 时仍会挂 VerifyPeerCertificate 做 DER 哈希比对, 对端
    # 身份校验是生效的。旧 v2 条目没有指纹 —— 那种配置等于完全不校验, 所以
    # `desired()` 不会再托管这样的客户端 (由 apply / 诊断要求重新配对, P1-1)。
    pin = str(entry.get("hy_cert_sha256") or "")
    if pin:
        lines.append(f'  pinSHA256: "{pin}"')
    lines.extend([
        "fastOpen: true",
        "quic:",
        "  initStreamReceiveWindow: 8388608",
        "  maxStreamReceiveWindow: 26843545",
        "  initConnReceiveWindow: 20971520",
        "  maxConnReceiveWindow: 67108864",
        "  keepAlivePeriod: 15s",
        "  disablePathMTUDiscovery: false",
        "socks5:",
        f"  listen: 127.0.0.1:{int(entry.get('hy_socks_port') or 0)}",
    ])
    bw = int(entry.get("hy_bw") or 0)
    if bw > 0:
        lines += [
            "bandwidth:",
            f"  up: {bw} mbps",
            f"  down: {bw} mbps",
        ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 进程管理

def _log_path(key: str) -> str:
    return os.path.join(work_dir(), f"{key}.log")  # noqa: PTH118


def _pid_path(key: str) -> str:
    return os.path.join(work_dir(), f"{key}.pid")  # noqa: PTH118


def _read_pid(key: str) -> tuple[int, str]:
    """读 pid 文件 → (pid, 配置指纹)。.

    格式是 `<pid> <指纹>`; 老版本写的只有 pid, 那种情况指纹返回空串 —— 于是对不上,
    走正常重启路径, 不会因为认不出指纹就误判"已经在跑"。.
    .
    """
    try:
        with open(_pid_path(key), encoding="utf-8") as fh:  # noqa: PTH123
            parts = fh.read().split()
    except OSError:
        return 0, ""
    if not parts:
        return 0, ""
    try:
        return int(parts[0]), (parts[1] if len(parts) > 1 else "")
    except ValueError:
        return 0, ""


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _log_hint(key: str) -> str:
    """子进程刚退出时, 把它日志的最后一行带出来。.

    否则面板上只有一句"启动失败 (见 .../exit.log)", 用户还得 SSH 上去才知道原因 ——
    最常见的两条 (端口被占 / 证书对不上) 都写在日志里。.
    .
    """
    for line in reversed(client_log_tail(key, lines=8).splitlines()):
        line = line.strip()  # noqa: PLW2901
        if line:
            return f": {line[:160]}"
    return ""


def _already_running_elsewhere(key: str, fingerprint: str) -> bool:
    """这个 key 的进程, 是不是**另一个进程**(通常是面板)已经在跑完全同一份配置。.

    apply 被 upgrade.sh 拉起时是独立进程, 看不到面板内存里的 `_PROCS`; 而落地端那个
    UDP 端口此刻正被面板起的 hysteria 占着 —— 只有 pid 活着、命令行确实指向我们的
    `{key}.yaml`、**且配置指纹完全一致**时才认领复用。
    指纹已变（轮换密码 / 更新配对码 / 改带宽）时绝不认领旧进程，由 `_stop_external`
    先收掉旧进程再按新配置重启，杜绝“界面说旧密码作废但旧进程还在听”的安全漏洞。.
    .
    """
    pid, recorded = _read_pid(key)
    if pid <= 1:
        return False
    cmdline = _cmdline(pid)
    base = work_dir()
    is_our_proc = bool(cmdline) and base in cmdline and f"{key}.yaml" in cmdline
    if not is_our_proc:
        return False
    return bool(recorded) and recorded == fingerprint


def _stop_external(key: str) -> None:
    """停掉由其它进程（如上次 apply 或旧面板实例）拉起、但仍在跑旧配置的托管 hysteria。."""
    pid, _ = _read_pid(key)
    if pid > 1:
        cmdline = _cmdline(pid)
        base = work_dir()
        if cmdline and base in cmdline and f"{key}.yaml" in cmdline:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if not _cmdline(pid):
                        break
                    time.sleep(0.1)
                if _cmdline(pid):
                    os.kill(pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        os.remove(_pid_path(key))  # noqa: PTH107


def _port_in_use(key: str) -> bool:  # noqa: C901
    """检查 key 对应的 hysteria 端口是否正在监听 (用于 F12 跨进程认领)。."""
    base = work_dir()
    cfg_path = os.path.join(base, f"{key}.yaml")  # noqa: PTH118
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
            cfg = fh.read()
    except OSError:
        return False
    # server 模式: listen :PORT (UDP)
    for line in cfg.splitlines():
        if line.strip().startswith("listen:"):
            port_str = line.strip().split(":")[-1].strip()
            if port_str and port_str.isdigit():
                return services.udp_port_listening(int(port_str)) or False
    # client 模式: socks5 listen: 127.0.0.1:PORT (TCP 本地 SOCKS 监听)
    in_socks5 = False
    for line in cfg.splitlines():
        trimmed = line.strip()
        if trimmed == "socks5:":
            in_socks5 = True
            continue
        if in_socks5:
            if trimmed.startswith("listen:"):
                port_str = trimmed.split(":")[-1].strip()
                if port_str and port_str.isdigit():
                    ok, _, _ = services.tcp_connect_ms("127.0.0.1", int(port_str), timeout=0.3)
                    return ok
            elif not line.startswith(" ") and not line.startswith("\t"):
                in_socks5 = False
    return False


def _terminate(proc: subprocess.Popen, timeout: float = 4.0) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()          # hysteria 收到 SIGTERM 会自己收尾
    except OSError:
        return
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
        with contextlib.suppress(OSError):
            proc.kill()


def _cmdline(pid: int) -> str:
    """读一个 pid 的命令行 (用来确认"这个进程确实是我们起的")。."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:  # noqa: PTH123
            return fh.read().decode("utf-8", "replace").replace("\0", " ")
    except OSError:
        pass
    try:
        out = subprocess.run(  # noqa: S603
            ["ps", "-o", "command=", "-p", str(pid)],  # noqa: S607
            capture_output=True, text=True, timeout=5, check=False,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _ppid(pid: int) -> int:
    """读一个 pid 的父进程 ID (读不到返回 0 = "不知道", 调用方据此放过)。.

    `/proc/<pid>/status` 只有 Linux 有; macOS / BSD 上要退回 `ps`。以前没有这条
    回退, 非 Linux 环境的 `_ppid` 恒为 0, 于是 `_reap_stale` 永远认不出孤儿进程
    —— 面板崩溃后残留的 hysteria 会一直占着 UDP 端口, 新的起不来。.
    .
    """
    try:
        with open(f"/proc/{pid}/status", "r") as fh:  # noqa: PTH123, UP015
            for line in fh:
                if line.startswith("PPid:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    try:
        out = subprocess.run(  # noqa: S603
            ["ps", "-o", "ppid=", "-p", str(pid)],  # noqa: S607
            capture_output=True, text=True, timeout=5, check=False,
        )
        return int(out.stdout.strip() or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


def _reap_stale() -> None:
    """清掉上一次面板留下的孤儿进程。.

    systemd 重启面板时会连带收走子进程, 但面板自身崩溃 / 手工 kill 时不会 —-
    孤儿还占着 UDP 端口, 新的起不来。这里按 pid 文件把它们收掉, 判据是命令行
    里确实包含我们的配置路径 **且** PPID 是面板自身进程 (绝不误杀别的 hysteria)
    。

    PPID 校验的必要性: 若用户手动启动了一个同样的 `hysteria server -c
    /opt/zeroproxy/data/chain-quic/exit.yaml`, 仅凭 cmdline 会误杀。加了 PPID 后
    只有面板的子孙进程才会被回收 — 用户手动起的进程 PPID ≠ 面板进程, 安全放过
    (面板退出时由 stop_all() 统一回收, 用户手动起的由自己管)。.
    .
    """
    base = work_dir()
    if not os.path.isdir(base):  # noqa: PTH112
        return
    panel_pid = os.getpid()
    with _LOCK:
        ours = {proc.pid for proc, _ in _PROCS.values()}
    for name in os.listdir(base):  # noqa: PTH208
        if not name.endswith(".pid"):
            continue
        pid, _recorded = _read_pid(name[: -len(".pid")])
        if pid <= 1 or pid in ours:
            continue
        cmdline = _cmdline(pid)
        if not cmdline or base not in cmdline:
            continue
        ppid = _ppid(pid)
        if ppid != panel_pid and ppid != 1:  # 1 = systemd 直接托管的进程  # noqa: PLR1714
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.4)
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _write_config(key: str, text: str) -> str:
    base = _ensure_dir()
    path = os.path.join(base, f"{key}.yaml")  # noqa: PTH118
    with open(path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write(text)
    with contextlib.suppress(OSError):
            os.chmod(path, 0o600)   # 里面有密码  # noqa: PTH101
    return path


def _spawn(key: str, mode: str, cfg_path: str, fingerprint: str) -> subprocess.Popen:
    """起一个 hysteria 子进程, 并把**配置指纹和 pid 一起写进 pid 文件**。.

    指纹是为了跨进程认领: apply 由 upgrade.sh 拉起时是独立进程, 只能靠这个文件判断
    "那个端口上跑的到底是不是我们自己那份配置" (见 _already_running_elsewhere)。.
    .
    """
    binary_path = binary()
    # Popen 会自己复制一份 fd, 所以 with 块结束就把句柄关掉 (子进程照写不误)。
    with open(_log_path(key), "a", encoding="utf-8") as log:  # noqa: PTH123
        proc = subprocess.Popen(  # noqa: S603
            [binary_path or "", mode, "-c", cfg_path, "--disable-update-check"],
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    # P1-09: 先登记 _PROCS 再落 .pid 文件, 杜绝并发 _reap_stale() 误杀刚拉起的健康进程
    with _LOCK:
        _PROCS[key] = (proc, fingerprint)
    try:
        with open(_pid_path(key), "w", encoding="utf-8") as fh:  # noqa: PTH123
            fh.write(f"{proc.pid} {fingerprint}")
    except OSError:
        pass
    return proc


def _stop(key: str) -> None:
    with _LOCK:
        item = _PROCS.pop(key, None)
    if item:
        _terminate(item[0])
    for path in (_pid_path(key),):
        with contextlib.suppress(OSError):
            os.remove(path)  # noqa: PTH107


def running(key: str) -> bool:
    """这个 key 的进程现在是不是活着 (面板据此显示状态)。.

    面板内存里没有它, 不代表它没在跑: apply 由 upgrade.sh 拉起时是**另一个进程**,
    由它起的内层 QUIC 只会留下 pid 文件 (见 _already_running_elsewhere)。以前这里
    只看 `_PROCS`, 于是升级完的那一刻「一键诊断」会把一条其实健康的链报成
    "未运行", 用户点了「一键修复」又去抢同一个 UDP 端口。这里补上 pid 文件的认领。.
    .
    """
    with _LOCK:
        item = _PROCS.get(key)
    if item is not None:
        return item[0].poll() is None
    pid, fingerprint = _read_pid(key)
    if pid <= 1:
        return False
    return _already_running_elsewhere(key, fingerprint)


def desired(state: dict) -> list[dict]:
    """按当前配置推导"应该跑哪些 hysteria 进程"。."""
    out: list[dict] = []
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if exit_cfg.get("enabled") and exit_cfg.get("hy_enabled"):
        out.append(
            {"key": "exit", "mode": "server", "yaml": server_config(state), "label": "落地端 QUIC"},
        )
    for entry in (state.get("chain") or {}).get("entries") or []:
        if not entry.get("enabled", True) or entry.get("transport") != "hysteria2":
            continue
        if not entry.get("hy_port"):
            continue
        if not str(entry.get("hy_cert_sha256") or "").strip():
            # 旧 v2 配对码没有证书指纹 —— 这样的客户端不校验对端身份 (P1-1)。
            # 宁可不托管这条链路, 也不静默跑一条"谁都能冒充落地端"的连接;
            # apply / 「一键诊断」会明确要求重新配对。
            continue
        out.append(
            {
                "key": f"entry-{entry.get('id')}",
                "mode": "client",
                "yaml": client_config(entry, state),
                "label": f"内层 QUIC · {entry.get('label') or entry.get('host')}",
            },
        )
    return out


#: P1-09: 串行化 sync() 与 stop_all(), 防止 20s 监控线程与 apply.reapply() 并发踩踏
_SYNC_LOCK = threading.RLock()


def sync(state: dict, restart_changed: bool = True) -> tuple[bool, str]:  # noqa: FBT001, FBT002
    """让实际进程与配置对齐: 缺的起、变的重启、多的停掉。.

    返回 (是否顺利, 给面板看的一句话)。**不说话** 代表"这台机器根本没用 QUIC
    内层" —— 那种情况下不该往步骤里塞一句废话。.
    .
    """
    with _SYNC_LOCK:
        return _sync_locked(state, restart_changed=restart_changed)


def _sync_locked(state: dict, restart_changed: bool = True) -> tuple[bool, str]:  # noqa: C901, FBT001, FBT002, PLR0912, PLR0915
    if not binary():
        specs = desired(state)
        if specs:
            return False, "内层 QUIC 需要 hysteria 二进制, 本机没装 —— 这条链会不通"
        return True, ""

    _reap_stale()
    specs = desired(state)
    wanted = {spec["key"] for spec in specs}
    # 先停掉不该跑的 (链路被删掉 / 落地端关了 / 切回了 Reality)
    # 同时扫内存 _PROCS 与磁盘 .pid, 防止跨进程启动的旧 hysteria 在停用后残留监听。
    with _LOCK:
        alive = set(_PROCS)
    base_dir = work_dir()
    disk_keys: set[str] = set()
    if os.path.isdir(base_dir):  # noqa: PTH112
        for name in os.listdir(base_dir):  # noqa: PTH208
            if name.endswith(".pid"):
                disk_keys.add(name[: -len(".pid")])
    for key in alive - wanted:
        _stop(key)
    for key in disk_keys - wanted - alive:
        _stop_external(key)
    for key in (alive | disk_keys) - wanted:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(base_dir, f"{key}.yaml"))  # noqa: PTH107, PTH118

    failed: list[str] = []
    notes: list[str] = []
    for spec in specs:
        key = spec["key"]
        if spec["mode"] == "server":
            # 证书按 SNI 现签 (换域名 / 从备份恢复 / 文件被删掉都要能自愈)。
            # hysteria 服务端在 SNI 与证书 SAN 对不上时会直接 TLS 告警, 客户端
            # 看到的只有一句 "tls: internal error", 所以这里失败必须说出来。
            cert_ok, cert_detail = ensure_exit_cert(state)
            if not cert_ok:
                failed.append(f"{spec['label']} 证书不可用: {cert_detail}")
                continue
            if cert_detail:
                # 重签说明 (P2-7): 既有入口条目的 pin 已失效, 得让用户当场看见
                notes.append(cert_detail)
            if len(exit_credentials(state)) > 1:
                write_exit_auth(state)
        cfg_path = _write_config(key, spec["yaml"])
        fingerprint = _fingerprint(spec["yaml"])
        with _LOCK:
            item = _PROCS.get(key)
        if item and item[0].poll() is None:
            if item[1] == fingerprint or not restart_changed:
                continue
            _stop(key)
        elif item is None and _already_running_elsewhere(key, fingerprint):
            # 别的进程 (面板 / 上一次 apply) 已经在跑完全同一份配置: 复用不重复 bind
            continue
        elif item is None:
            # 配置指纹已变 (轮换密码 / 更新配对码 / 改带宽) 但旧进程还在听端口: 先清掉旧进程
            _stop_external(key)
        proc = _spawn(key, spec["mode"], cfg_path, fingerprint)
        time.sleep(0.35)   # 端口是真占上了还是立刻退出, 让它先跑起来再说
        if proc.poll() is not None:
            failed.append(f"{spec['label']} 启动失败 (见 {_log_path(key)}){_log_hint(key)}")

    if failed:
        return False, "; ".join(failed)
    if not specs:
        return True, ""
    clients = sum(1 for s in specs if s["mode"] == "client")
    servers = len(specs) - clients
    parts = []
    if servers:
        parts.append(f"{servers} 个落地 UDP 监听")
    if clients:
        parts.append(f"{clients} 个入口 QUIC 客户端")
    detail = "内层 QUIC 已就绪 (" + " / ".join(parts) + ")"
    if notes:
        detail += "; " + "; ".join(notes)
    return True, detail


def stop_all() -> None:
    """面板退出时收尾 (开发环境 / 手工调试用)。.

    幂等: 可以安全地重复调用 —— 第二次进来 `_PROCS` 已空, 只剩几个
    `os.remove` 的 FileNotFoundError 被就地吞掉, 不抛异常。.
    .
    """
    with _SYNC_LOCK:
        with _LOCK:
            keys = list(_PROCS)
        for key in keys:
            _stop(key)


def supervisor_loop(stop: threading.Event) -> None:
    """看门线程: 定期确认"该跑的还在跑"。.

    子进程被 OOM / 崩溃带走时, 面板不会立刻知道 —— 这条链会一直不通用到用户
    下次点"重新应用"。每 20 秒对一次账, 代价可以忽略。

    整轮同步包在 try/except 里: 看门线程**绝不能**因一次异常 (锁超时、state 被
    外部改坏、fork 失败) 退出 —— 它挂了就再没人把掉线的子进程拉回来 (P3 panic 边界)。.
    .
    """
    from . import config as _config  # noqa: PLC0415

    while not stop.is_set():
        try:
            with _config.locked():
                state = _config.load_state()
            sync(state)
        except Exception as exc:  # noqa: BLE001 - 单轮异常只跳过本轮, 下一轮继续
            _log(f"看门线程本轮同步异常 (已跳过, 下一轮继续): {exc.__class__.__name__}: {exc}")
        if stop.wait(SUPERVISE_INTERVAL):
            return


def status(state: dict) -> dict:
    """面板显示用的状态: 每个应由我们托管的进程现在活没活。."""
    return {
        spec["key"]: running(spec["key"])
        for spec in desired(state)
    }


def pick_socks_port(state: dict, preferred: int | None = None, reserved: set[int] | None = None) -> int:
    """给入口端的本地 hysteria 客户端挑一个回环端口。."""
    from . import chain  # noqa: PLC0415

    used = chain.used_ports(state) | (reserved or set())
    if preferred is not None:
        port = int(preferred)
        if not 1 <= port <= 65535:  # noqa: PLR2004
            msg = "端口需在 1-65535 之间"
            raise ValueError(msg)
        if port in used or not services.port_available(port, "tcp"):
            msg = f"端口 {port} 已被占用, 换一个"
            raise ValueError(msg)
        return port
    for port in range(SOCKS_PORT_BASE, 65535):
        if port in used:
            continue
        if services.port_available(port, "tcp"):
            return port
    msg = "找不到空闲端口"
    raise ValueError(msg)


def temp_client_config(entry: dict, socks_port: int, state: dict | None = None) -> str:
    """测速用的临时客户端配置 (与正式那份同源, 只换 socks 端口)。.

    F04 修复: 透传 state 以计算证书 SHA256。.
    .
    """
    return client_config({**entry, "hy_socks_port": socks_port}, state)


def wait_socks(port: int, timeout: float = 6.0, proc: subprocess.Popen | None = None) -> str:
    """等本地 SOCKS5 端口起来; 返回空串表示成功。."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if services.tcp_connect_ms("127.0.0.1", port, 0.3)[0]:
            return ""
        if proc is not None and proc.poll() is not None:
            return "内层 QUIC 客户端启动失败 (缺少 hysteria 二进制? 端口被占?)"
        time.sleep(0.15)
    return "内层 QUIC 客户端的 SOCKS 端口没就绪"


def start_temp_client(entry: dict, socks_port: int, state: dict | None = None) -> tuple[subprocess.Popen | None, str, str]:
    """起一个临时 hysteria 客户端 (测速 / 添加条目时的真实握手)。.

    F04 修复: 透传 state 以计算证书 SHA256。.
    .
    """
    if not binary():
        return None, "", "本机没有 hysteria 二进制, 无法测试 QUIC 内层"
    # 每次探测一个独立目录: 两次测速撞在一起时不会互相覆盖配置  # noqa: ERA001
    base = tempfile.mkdtemp(prefix="probe-", dir=_ensure_dir())
    cfg_path = os.path.join(base, "probe.yaml")  # noqa: PTH118
    with open(cfg_path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write(temp_client_config(entry, socks_port, state))
    with contextlib.suppress(OSError):
        os.chmod(cfg_path, 0o600)  # noqa: PTH101
    with open(os.path.join(base, "probe.log"), "a", encoding="utf-8") as probe_log:  # noqa: PTH118, PTH123
        proc = subprocess.Popen(  # noqa: S603
            [str(binary() or ""), "client", "-c", cfg_path, "--disable-update-check"],
            stdout=probe_log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    return proc, base, ""


def _ensure_dir() -> str:
    base = work_dir()
    os.makedirs(base, exist_ok=True)  # noqa: PTH103
    return base


def cleanup_temp(proc: subprocess.Popen | None, base: str) -> None:
    """cleanup_temp。."""
    if proc is not None:
        _terminate(proc, timeout=2.0)
    if base and os.path.isdir(base):  # noqa: PTH112
        shutil.rmtree(base, ignore_errors=True)


_HY_PEER_RE = re.compile(r'"addr"\s*:\s*"(?:\[([0-9a-fA-F:]+)\]|([^":\s]+)):\d+"')
_HY_ID_RE = re.compile(r'"id"\s*:\s*"([^"]+)"')


def exit_quic_peers(state: dict) -> list[dict]:
    """从落地端 QUIC 日志中提取当前活跃的入口端地址 (补齐 TCP ss 对 UDP/QUIC 的盲区)。."""
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if not (exit_cfg.get("enabled") and exit_cfg.get("hy_enabled")):
        return []
    hy_port = int(exit_cfg.get("hy_port") or DEFAULT_PORT)
    active: dict[str, dict] = {}
    tail = client_log_tail("exit", lines=200)
    for line in tail.splitlines():
        if "client connected" not in line and "client disconnected" not in line:
            continue
        m = _HY_PEER_RE.search(line)
        if not m:
            continue
        host = (m.group(1) or m.group(2) or "").strip().lower()
        if not host or host in {"0.0.0.0", "127.0.0.1", "::", "::1", "localhost"}:  # noqa: S104
            continue
        if "client disconnected" in line:
            active.pop(host, None)
        else:
            id_m = _HY_ID_RE.search(line)
            active[host] = {
                "host": host,
                "port": hy_port,
                "transport": "hysteria2",
                "grant": id_m.group(1) if id_m else "",
            }
    return list(active.values())


def client_log_tail(key: str, lines: int = 12) -> str:
    """client_log_tail。."""
    path = _log_path(key)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:  # noqa: PTH123
            return "".join(fh.readlines()[-lines:])
    except OSError:
        return ""
