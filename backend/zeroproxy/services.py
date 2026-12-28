"""系统服务适配层: systemctl / certbot / 自签证书 / 服务器信息。. # noqa: CPY001, EXE002.

非 Linux 环境 (如 macOS 本地开发) 自动降级为 dry-run:
配置照常生成, 服务操作记录为 "跳过 (无 systemctl)", 保证面板全流程可本地验证。.
.
"""
from __future__ import annotations

import contextlib
import http.client  # HTTPException: 截断响应的 IncompleteRead 等不是 OSError 子类, 必须显式捕
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .config import NODE_BY_ID, paths

# 服务名 → 二进制 (用于版本探测)
SERVICES = {
    "xray": "xray",
    "hysteria2": "hysteria",
    "nginx": "nginx",
}

#: 需要统计流量的 Xray 入站 tag (api 入站本身不计入用户流量)
TRAFFIC_TAGS = ("vless-reality", "vless-xhttp", "vless-ws", "trojan")


def chain_entries(state: dict) -> list[dict]:
    """链式条目 (中转端配置; 落地端凭据不在这个列表里)。."""
    return list((state.get("chain") or {}).get("entries") or [])


def chain_entry(state: dict, node_id: str) -> dict | None:
    """按节点 id (`chain-<短id>`) 找链式条目。."""
    if not node_id.startswith("chain-"):
        return None
    short = node_id[len("chain-"):]
    for entry in chain_entries(state):
        if entry.get("id") == short:
            return entry
    return None


def traffic_tags(state: dict) -> tuple[str, ...]:
    """参与流量统计的 Xray 入站 tag: 4 个主力节点 + 启用中的链式入口节点 + 落地端入站。."""
    extra = [
        f"chain-{e['id']}" for e in chain_entries(state) if e.get("id") and e.get("enabled", True)
    ]
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if exit_cfg.get("enabled") and exit_cfg.get("uuid"):
        extra.append("chain-exit")
    return TRAFFIC_TAGS + tuple(extra)


def bin_path(name: str) -> str | None:
    """二进制路径。.

    默认取 PATH 中的命令; 可用 ZP_XRAY_BIN / ZP_HYSTERIA2_BIN / ZP_NGINX_BIN
    指定绝对路径 (自定义安装位置, 或在 macOS 上做真实二进制验证)。.
    .
    """
    override = os.environ.get(f"ZP_{name.upper()}_BIN", "").strip()
    if override:
        return override if os.path.exists(override) else None  # noqa: PTH110
    return shutil.which(SERVICES.get(name, name))


def is_prod() -> bool:
    """是否在具备 systemd 的 Linux 生产环境。.

    ZP_FORCE_DEV=1 时恒为 False: CI 的 Linux runner 同样有 systemd, 不强制的话
    测试会去写 /etc/nginx 并调 systemctl (非 root 必然失败); 强制后走非生产路径
    (nginx 配置落 $ZP_HOME), 与 macOS 开发机的既有一致行为对齐。.
    .
    """
    if os.environ.get("ZP_FORCE_DEV") == "1":
        return False
    return sys.platform.startswith("linux") and shutil.which("systemctl") is not None


def probe_public_panel(domain: str, port: int = 443, timeout: float = 10.0) -> tuple[bool, str]:  # noqa: PLR0911
    """按"浏览器的方式"访问一次标准 443 `/panel/api/info`。.

    用于判断"初始化完成后能不能把用户直接送到域名面板": DNS 是否解析、nginx 是否
    已经在用真实证书、端口是否通 —— 一次请求全验证。证书链按系统 CA 校验, 所以
    自签证书会直接判失败 (那正是我们要避免让用户看到的东西)。.
    .
    """
    url = (
        f"https://{domain}/panel/api/info"
        if int(port) in (80, 443)
        else f"https://{domain}:{port}/api/info"
    )
    class _NoRedirect(urllib.request.HTTPRedirectHandler):  # P3-3 禁跟随重定向防 SSRF
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN202, PLR0913, PLR0917, ARG002
            return None
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(url, timeout=timeout) as resp:
            if resp.geturl() != url or resp.status != 200:  # noqa: PLR2004
                return False, f"{url} 未直接返回面板信息 (HTTP {resp.status})"
            try:
                info = json.loads(resp.read(4096))
            except (ValueError, UnicodeError):
                return False, f"{url} 未返回 ZeroProxy 面板信息"
            if not isinstance(info, dict) or info.get("name") != "ZeroProxy":
                return False, f"{url} 未返回 ZeroProxy 面板信息"
        return True, f"{url} 可达且证书受信任"  # noqa: TRY300
    except urllib.error.HTTPError as exc:
        return False, f"{url} 未返回面板信息 (HTTP {exc.code})"
    except urllib.error.URLError as exc:
        return False, f"{url} 不可达: {getattr(exc, 'reason', exc)}"
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return False, f"{url} 不可达: {exc}"


def run(cmd: list[str], timeout: int = 120, env: dict | None = None) -> tuple[bool, str]:
    """执行外部命令。env 为额外环境变量 (叠加在 os.environ 之上)。."""
    child_env = None
    if env:
        child_env = {**os.environ, **env}
    try:
        # certbot / nginx 等命令可能再派生子进程。只杀父进程时, 孙子进程仍可能
        # 握着 stdout/stderr 管道, 让 communicate() 超时后再次无限等待。独立进程组
        # + 整组 SIGKILL 才能真正兑现 timeout。
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_env,
            start_new_session=True,
        )
    except FileNotFoundError:
        return False, f"命令不存在: {cmd[0]}"
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            proc.kill()
        stdout, stderr = proc.communicate()
        return False, f"超时 ({timeout}s): {' '.join(cmd[:3])} ..."
    output = (stdout or "") + (stderr or "")
    return proc.returncode == 0, output.strip()


def service_state(name: str) -> str:
    """Active / failed / inactive / unavailable / dry-run。."""
    if not is_prod():
        return "dry-run"
    if bin_path(name) is None:
        return "not-installed"
    ok, out = run(["systemctl", "is-active", name], timeout=15)  # noqa: RUF059
    state = out.strip().splitlines()[0] if out.strip() else "unknown"
    return state if state else "inactive"  # noqa: FURB110


def restart_service(name: str, timeout: int = 90) -> tuple[bool, str]:
    """restart_service。."""
    if not is_prod():
        return False, "跳过 (非生产环境, 无 systemctl)"
    ok, out = run(["systemctl", "restart", name], timeout=timeout)
    if ok:
        return True, "已重启"
    return False, f"重启失败: {out[:200]}"


def reload_service(name: str, timeout: int = 60) -> tuple[bool, str]:
    """reload_service。."""
    if not is_prod():
        return False, "跳过 (非生产环境, 无 systemctl)"
    ok, out = run(["systemctl", "reload", name], timeout=timeout)
    if not ok:
        ok, out = run(["systemctl", "restart", name], timeout=timeout)  # nginx 某些版本无 reload
    return (ok, "已重载") if ok else (False, f"重载失败: {out[:200]}")


#: 终端颜色等控制序列
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
#: 块字符 / 制表字符 (U+2500-U+259F): Hysteria 2 的 `version` 会先打一段这种 banner
_ART_RE = re.compile(r"[\u2500-\u259f]")
#: `Version:\tv2.12.3` 这种明确带标签的行最可信, 优先取它
_VERSION_LABEL_RE = re.compile(r"^version\s*[:=]\s*(\S+)", re.IGNORECASE)
#: 退而求其次: 行里能找到一个 x.y[.z] 形式的版本号
_VERSION_TOKEN_RE = re.compile(r"v?\d+(?:\.\d+)+[\w.+-]*")


def version_from_output(out: str) -> str:
    """从 `xxx version` 的输出里挑出版本行。.

    坑 (真机踩到过): Hysteria 2 的 `hysteria version` 先打一段块字符 banner
    (`░█░█░█░█░█▀▀░▀█▀░█▀▀…`), 旧实现直接取第一行 → 面板的「Hysteria 2 运行中 ·」
    后面挂了一串花屏方块。这里先剥掉控制序列和 banner, 再优先认 `Version: x.y.z`。.
    .
    """
    lines = []
    for raw in _ANSI_RE.sub("", out).splitlines():
        line = " ".join(raw.replace("\t", " ").split())
        if line:
            lines.append(line)
    for line in lines:
        match = _VERSION_LABEL_RE.match(line)
        if match:
            return match.group(1)[:80]
    for line in lines:
        if _ART_RE.search(line):
            continue
        if _VERSION_TOKEN_RE.search(line):
            return line[:80]
    # 没有可信的版本行就不要硬凑: 宁可让面板只显示"运行中", 也不把 banner 当版本号
    return lines[0][:80] if lines and not _ART_RE.search(lines[0]) else ""


#: 版本采样缓存: dashboard 每 20 秒轮询, 而 xray/hysteria 的 `version` 各要起一个
#: 子进程 —— 并发请求/多标签页时同一份版本被反复采样, 纯浪费 (P2-2)。5 秒 TTL 与
#: 流量统计缓存同一量级, 不会让升级后的版本迟迟不更新。
_VERSION_CACHE: dict[tuple[str, str], tuple[float, str]] = {}
_VERSION_TTL = 5


def service_version(name: str) -> str:
    """service_version。."""
    path = bin_path(name)
    if path is None:
        return ""
    key = (name, path)
    now = time.time()
    cached = _VERSION_CACHE.get(key)
    if cached is not None and now - cached[0] < _VERSION_TTL:
        return cached[1]
    ok, out = run([path, "version"], timeout=15)
    version = version_from_output(out) if ok else ""
    _VERSION_CACHE[key] = (now, version)
    return version


def server_info() -> dict:  # noqa: C901
    """server_info。."""
    info = {
        "os": f"{platform.system()} {platform.release()}",
        "arch": _machine(),
        "uptime_s": _uptime(),
        "panel_version": __import__("zeroproxy").__version__,
    }
    # 本机公网 IP: 面板顶部"出口 IP"卡片要显示"客户端连过来时看到的那个 IP"
    # (链式代理下它和落地出口 IP 是两个不同的地址, 用户两个都要看)
    snapshot = public_ip()
    info["public_ip"] = snapshot["ip"]
    info["public_ip_at"] = snapshot["at"]
    # 面板目录: 「面板设置」卡片要用它写出"z 敲不动时用哪一条命令"的兜底路径
    info["panel_home"] = paths()["home"]
    if sys.platform.startswith("linux") and os.path.exists("/etc/os-release"):  # noqa: PTH110
        try:
            with open("/etc/os-release", encoding="utf-8") as fh:  # noqa: PTH123
                for line in fh:
                    if line.startswith("PRETTY_NAME="):
                        info["os"] = line.split("=", 1)[1].strip().strip('"')
                        break
        except OSError:
            pass
    if sys.platform.startswith("linux"):
        def _sysctl(proc_path: str) -> str:
            try:
                with open(proc_path, encoding="utf-8") as fh:  # noqa: PTH123
                    return fh.read().strip()
            except OSError:
                return ""

        cc = _sysctl("/proc/sys/net/ipv4/tcp_congestion_control")
        ssai = _sysctl("/proc/sys/net/ipv4/tcp_slow_start_after_idle")
        lowat = _sysctl("/proc/sys/net/ipv4/tcp_notsent_lowat")
        if cc:
            info["tcp_cc"] = cc
        if ssai:
            info["tcp_slow_start_after_idle"] = ssai == "1"
        if lowat.isdigit():
            info["tcp_notsent_lowat"] = int(lowat)
    return info


# ---------------------------------------------------------------- 本机公网 IP
#
# 为什么不能从网卡上读: 云主机的公网 IP 是 NAT / 弹性 IP, 不在任何 interface 上
# (读到的只有 10.x / 172.x 的内网地址)。所以只能直连一个回显服务问一次 ——
# 读回来的就是"外面看到的那个 IP", 也正是用户要填进客户端的那个。
#
# 面板每 20 秒重画一次顶部卡片, 所以这里只返回缓存; 真正出网在后台线程里做,
# 读不到就如实留空 (卡片显示"—"), 绝不编一个地址出来。

#: 缓存有效期 (换 IP 很少见; 一小时足够了)
PUBLIC_IP_TTL = 3600
#: 失败后的重试间隔 —— 部署那一刻网络可能还没就绪, 不能把"读不到"缓存一小时
PUBLIC_IP_RETRY = 300
#: 回显服务 (直连, 不走任何代理)。三个都拿不到就认输。
IP_ECHO_DIRECT = ("https://api.ipify.org", "https://ifconfig.me/ip", "http://ip.3322.net")  # A1-6 HTTPS 优先

_PUBLIC_IP: dict = {"ip": "", "at": 0.0, "detail": "", "busy": False}
_PUBLIC_IP_LOCK = threading.Lock()
_IPV4_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_IPV6_RE = re.compile(r"\b(?:[0-9a-f]{1,4}:){2,7}[0-9a-f]{1,4}\b", re.IGNORECASE)


def public_ip_enabled() -> bool:
    """ZP_PUBLIC_IP=0 时彻底关掉 (测试必须离线可跑, 不能被一个回显请求拖出网)。."""
    return os.environ.get("ZP_PUBLIC_IP", "1") != "0"


def refresh_public_ip(timeout: float = 5.0) -> dict:
    """直连回显服务读一次本机公网 IP。只写缓存, 从不抛异常。."""
    if not public_ip_enabled():
        return {"ip": "", "ok": False}
    for url in IP_ECHO_DIRECT:
        try:
            request = urllib.request.Request(  # noqa: S310
                url, headers={"User-Agent": "ZeroProxy/2.0 (public-ip)"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - 固定回显地址
                body = resp.read(256).decode("utf-8", "replace")
        except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException):
            continue
        found = _IPV4_RE.search(body) or _IPV6_RE.search(body) or re.search(r"[0-9a-f:]*::[0-9a-f:]*", body, re.IGNORECASE)
        if found:
            try:
                ip = str(ipaddress.ip_address(found.group(0)))  # A1-6 校验+规范化 (含压缩 IPv6)
            except ValueError:
                continue
            with _PUBLIC_IP_LOCK:
                _PUBLIC_IP.update({"ip": ip, "at": time.time(), "detail": "OK"})
            return {"ip": ip, "ok": True}
    with _PUBLIC_IP_LOCK:
        # 把时间戳推到"再等 PUBLIC_IP_RETRY 秒才算过期", 而不是记成刚成功过
        _PUBLIC_IP.update(
            {"at": time.time() - PUBLIC_IP_TTL + PUBLIC_IP_RETRY, "detail": "回显服务不可达"},
        )
    return {"ip": "", "ok": False}


def _spawn_public_ip_refresh() -> None:
    with _PUBLIC_IP_LOCK:
        if _PUBLIC_IP["busy"]:
            return
        _PUBLIC_IP["busy"] = True

    def _run() -> None:
        try:
            refresh_public_ip()
        finally:
            with _PUBLIC_IP_LOCK:
                _PUBLIC_IP["busy"] = False

    threading.Thread(target=_run, name="zp-public-ip", daemon=True).start()


def public_ip() -> dict:
    """本机公网 IP 的快照 (不做出网 I/O); 缓存过期时顺手在后台刷一次。."""
    with _PUBLIC_IP_LOCK:
        ip = str(_PUBLIC_IP["ip"] or "")
        at = float(_PUBLIC_IP["at"] or 0)
        busy = bool(_PUBLIC_IP["busy"])
    if public_ip_enabled() and not busy and (time.time() - at) > PUBLIC_IP_TTL:
        _spawn_public_ip_refresh()
    return {"ip": ip, "at": int(at)}


def _machine() -> str:
    machine = platform.machine().lower()
    return {"x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, machine)


def _uptime() -> int:
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:  # noqa: PTH123
            return int(float(fh.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return 0


def is_domain(host: str) -> bool:
    """is_domain。."""
    try:
        ipaddress.ip_address(host)
        return False  # noqa: TRY300
    except ValueError:
        return True


def resolve_host(host: str) -> set[str]:
    """把主机名解析成地址集合 (解析失败返回空集, 不抛)。."""
    try:
        return {str(info[4][0]) for info in socket.getaddrinfo(host, None)}
    except OSError:
        return set()


def local_addresses() -> set[str]:
    """本机网卡上的地址 (含回环)。.

    注意云主机的**公网 IP 通常不在这里** (NAT / 弹性 IP), 那条路要靠 public_ip()
    去回显服务问 —— 换域名前的"这域名指向本机吗"判断两者都要看。.
    .
    """
    addrs = {"127.0.0.1", "::1"}
    with contextlib.suppress(OSError):
        addrs |= {str(info[4][0]) for info in socket.getaddrinfo(socket.gethostname(), None)}
    return addrs


def generate_self_signed(
    host: str, cert_path: str, key_path: str, days: int = 398,
) -> tuple[bool, str]:
    """生成自签名证书 (域名或 IP)。certbot 不可用时的兜底方案。.

    398 天不是随便选的: Apple 自 2020 年起把 TLS 证书最长有效期压到 398 天,
    浏览器/系统对超长有效期证书的信任逐年下降。以前是 3650 天 (十年) ——
    配合 _cert_once 的自动轮换 (v5.4.0 起 selfsigned 也纳入) 才能活下来。.
    """
    try:
        # 使用现代 ECDSA P-256 替代 RSA-2048: 握手更快、证书链体积减半、符合现代 TLS 1.3 / QUIC 特征
        key = ec.generate_private_key(ec.SECP256R1())
        if is_domain(host):
            name_attr = x509.NameAttribute(NameOID.COMMON_NAME, host)
            san: list = [x509.DNSName(host)]
        else:
            name_attr = x509.NameAttribute(NameOID.COMMON_NAME, host)
            san = [x509.IPAddress(ipaddress.ip_address(host))]
        name = x509.Name([name_attr])
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(key, hashes.SHA256())
        )
        os.makedirs(os.path.dirname(cert_path), exist_ok=True)  # noqa: PTH103, PTH120
        # A1-5: 同目录临时文件原子替换; 私钥以 0600 创建, 无 0644 窗口。
        def _atomic_write(path: str, data: bytes, mode: int) -> None:
            tmp = f"{path}.tmp{os.getpid()}"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)  # noqa: PTH105
        _atomic_write(cert_path, cert.public_bytes(serialization.Encoding.PEM), 0o644)
        _atomic_write(key_path, key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ), 0o600)
        return True, f"自签名证书 {host} ({days} 天)"  # noqa: TRY300
    except Exception as exc:  # noqa: BLE001
        return False, f"自签证书生成失败: {exc}"


#: certbot 续期成功后要跑的 deploy hook。续期只改磁盘上的证书文件: 不 reload 的话
#: nginx 会一直用旧证书握手、Xray 的 Trojan 入站也仍旧读旧证书 —— 90 天后客户端
#: 直接报证书过期, 而面板从文件算出来的"剩余天数"看起来还是正常的 (P2-1)。
RENEW_HOOK_NAME = "zeroproxy-reload.sh"
# 内容与 install.sh / upgrade.sh 落盘的那一份**逐字一致** (三处都会写同一个文件,
# 不能让面板和安装脚本各写一个版本 —— 那正是"漂移"最容易发生的地方)。
RENEW_HOOK_BODY = """#!/bin/sh
# ZeroProxy: Let's Encrypt 续期成功后让 nginx / Xray / Hysteria 2 用上新证书。
# 由 install.sh / upgrade.sh / 面板 services.install_cert 落盘, 内容保持一致。
# (--webroot 签发不会自动 reload, 没有这个钩子就要等到下一次手动续期/apply)
set -u
systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
systemctl restart xray 2>/dev/null || true
systemctl restart hysteria2 2>/dev/null || true
"""


def renew_hook_dir() -> str:
    """Deploy hook 目录: 生产是 certbot 的续期钩子目录, 非生产只写 $ZP_HOME 下。.

    ``ZP_LETSENCRYPT_DIR`` 与 install.sh / upgrade.sh 同一套覆盖变量 (演练环境不碰
    真实 /etc/letsencrypt)。.
    .
    """
    if is_prod():
        base = os.environ.get("ZP_LETSENCRYPT_DIR", "/etc/letsencrypt").rstrip("/")
        return f"{base}/renewal-hooks/deploy"
    return os.path.join(paths()["home"], "data", "renewal-hooks", "deploy")  # noqa: PTH118


def ensure_renew_hook() -> tuple[bool, str, str]:
    """写 certbot deploy hook (reload nginx + restart xray), 返回 (ok, 路径, 说明)。.

    非生产环境写到 ``$ZP_HOME/data/renewal-hooks/deploy/`` 下并返回说明 —— 本机
    没有 certbot, 写 /etc 只会污染开发机; 生产写失败时同样退回 $ZP_HOME 并如实说明
    (用户至少能看到"续期钩子没装进 certbot", 而不是以为已经装好了)。.
    .
    """
    target_dir = renew_hook_dir()
    try:
        os.makedirs(target_dir, exist_ok=True)  # noqa: PTH103
        path = os.path.join(target_dir, RENEW_HOOK_NAME)  # noqa: PTH118
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:  # noqa: PTH123
            fh.write(RENEW_HOOK_BODY)
        os.chmod(tmp, 0o755)  # noqa: PTH101, S103
        os.replace(tmp, path)  # noqa: PTH105
    except OSError as exc:
        return False, "", f"续期钩子写入失败: {exc}"
    if is_prod():
        return True, path, f"已写入 certbot deploy hook: {path}"
    return True, path, (
        f"非生产环境: 续期钩子只写到 {path} (本机没有 certbot, 不会注册到续期流程)"
    )


def install_cert(host: str, timeout: int = 300) -> tuple[bool, str, dict]:
    """申请 TLS 证书: 优先 Let's Encrypt (webroot), 失败回退自签。.

    返回 (成功, 说明, cert_state)。.
    .
    """
    p = paths()
    webroot = p["www"]
    os.makedirs(webroot, exist_ok=True)  # noqa: PTH103
    detail = ""

    if host and is_domain(host) and is_prod() and shutil.which("certbot"):
        # 先落 deploy hook: 否则 certbot 续期成功后没有任何服务 reload (P2-1)
        hook_ok, hook_path, hook_detail = ensure_renew_hook()
        cmd = [
            "certbot", "certonly",
            "--webroot", "-w", webroot,
            "-d", host,
            "--non-interactive",
            "--agree-tos",
            "--register-unsafely-without-email",
            # 重复执行 /api/apply 时: 已有证书且未临近过期则复用, 需要时自动扩展域名
            "--keep-until-expiring",
            "--expand",
        ]
        if hook_ok:
            cmd += ["--deploy-hook", hook_path]
        ok, out = run(cmd, timeout=timeout)
        if ok:
            live = f"/etc/letsencrypt/live/{host}"
            if all(os.path.isfile(f"{live}/{name}") for name in ("fullchain.pem", "privkey.pem")):  # noqa: PTH113
                run(["systemctl", "enable", "certbot.timer"], timeout=60)  # 自动续期
                not_after = _cert_not_after(f"{live}/fullchain.pem")
                hook_note = "" if hook_ok else f" (续期钩子未就绪: {hook_detail})"
                return True, f"Let's Encrypt 证书已签发 (90 天, 自动续期){hook_note}", {
                    "type": "letsencrypt",
                    "issuer": "Let's Encrypt",
                    "cert_file": f"{live}/fullchain.pem",
                    "key_file": f"{live}/privkey.pem",
                    "not_after": not_after,
                }
            out = f"Certbot 完成，但找不到 {live} 下完整的证书和私钥"  # noqa: RUF001
        reason = " ".join(out.split())[:700] or "Certbot 未返回错误详情"
        detail = f"Let's Encrypt 申请失败：{reason}。日志：/var/log/letsencrypt/letsencrypt.log"  # noqa: RUF001
    elif host and is_domain(host) and is_prod():
        detail = "Let's Encrypt 申请失败：Certbot 未安装，请安装 certbot 后重试"  # noqa: RUF001

    ok, detail2 = generate_self_signed(host, p["cert_file"], p["cert_key"])
    if ok:
        return True, f"{detail} → 已回退自签证书", {
            "type": "selfsigned",
            "issuer": "ZeroProxy 自签",
            "cert_file": p["cert_file"],
            "key_file": p["cert_key"],
            "not_after": int(time.time()) + 398 * 86400,
        }
    return False, f"{detail}; {detail2}", {
        "type": "none", "issuer": "", "cert_file": "", "key_file": "", "not_after": 0,
    }


def generate_hysteria_cert(host: str) -> tuple[bool, str]:
    """Hysteria 2 自签证书 (客户端 sni + insecure 校验, 无需 CA)。."""
    p = paths()
    return generate_self_signed(host, p["hysteria_cert"], p["hysteria_key"])


#: 证书剩余 ≤ 此天数时面板预警 (仪表盘红条 + 诊断项判失败)。
CERT_WARN_DAYS = 7
#: 证书剩余 ≤ 此天数时后台自动强制续期 (main._cert_loop; certbot.timer 兜底)。
CERT_AUTO_RENEW_DAYS = 14


def cert_not_after(cert_file: str) -> int:
    """从磁盘证书读取真实过期 Unix 时间戳 (读不到返回 0)。."""
    return _cert_not_after(cert_file)


def _xray_nodes_enabled(state: dict) -> bool:
    nodes = state.get("nodes") or {}
    return bool(nodes.get("xray")) or any(
        bool(nodes.get(nid)) for nid in ("vless-reality", "vless-xhttp", "vless-ws", "trojan")
    )


def cert_days_left(state: dict) -> int:
    """证书剩余天数, 磁盘文件是权威来源 (certbot.timer / 自签轮换直接改磁盘)。."""
    cert = state.get("cert") or {}
    not_after = int(cert.get("not_after") or 0)
    cert_file = cert.get("cert_file") or ""
    if cert.get("type") in ("letsencrypt", "selfsigned") and cert_file and os.path.isfile(cert_file):  # noqa: PTH113
        disk = _cert_not_after(cert_file)
        if disk:
            not_after = disk
    return max(0, int((not_after - time.time()) // 86400)) if not_after else 0


def _renew_letsencrypt(state: dict) -> tuple[bool, str]:
    """Certbot 续期现有 LE 证书并把服务带上 (P2-1)。.
    .
    """
    hook_ok, hook_path, hook_detail = ensure_renew_hook()
    # 必须 --force-renewal: 裸 `certbot renew` 只续剩余 <30 天的证书,
    # 用户点「续期」时若实际剩余 >30 天, certbot 静默退出 0、什么都不做,
    # 面板却报「已续期」—— 表现为点了没反应。--cert-name 只续本域名的证书,
    # 避免误续机器上其它站点。
    cmd = ["certbot", "renew", "--non-interactive", "--quiet", "--force-renewal"]
    domain = (state.get("domain") or "").strip()
    if is_domain(domain):
        cmd += ["--cert-name", domain]
    if hook_ok:
        cmd += ["--deploy-hook", hook_path]
    ok, out = run(cmd, timeout=300)
    if not ok:
        return False, f"续期失败: {out[:200]}"
    # 关键: certbot 只改磁盘文件, state["cert"]["not_after"] 若不回读,
    # 仪表盘永远显示旧到期日 —— 续期成功了也像没续过 (certbot.timer
    # 自动续期同理, 故 _cert_view 也直接读盘, 见 routes.py)。
    refresh_cert_expiry(state)
    nginx_ok, nginx_detail = reload_service("nginx")
    xray_ok, xray_detail = restart_service("xray")
    parts = [
        "证书已续期",
        f"nginx: {nginx_detail}",
        f"xray: {xray_detail}",
    ]
    if not hook_ok:
        parts.append(f"续期钩子未就绪: {hook_detail}")
    return bool(nginx_ok and xray_ok), " · ".join(parts)


def _reload_cert_consumers(state: dict) -> tuple[bool, list[str]]:
    """证书重签/续期后统一重载 nginx、Xray (按 XRAY_NODE_IDS) 与 Hysteria 2 并汇总成败。."""
    parts: list[str] = []
    all_ok = True
    nginx_ok, nginx_detail = reload_service("nginx")
    parts.append(f"nginx: {nginx_detail}")
    all_ok = all_ok and bool(nginx_ok)
    if _xray_nodes_enabled(state):
        xray_ok, xray_detail = restart_service("xray")
        parts.append(f"xray: {xray_detail}")
        all_ok = all_ok and bool(xray_ok)
    if (state.get("nodes") or {}).get("hysteria2"):
        hy_ok, hy_detail = restart_service("hysteria2")
        parts.append(f"hysteria2: {hy_detail}")
        all_ok = all_ok and bool(hy_ok)
    return all_ok, parts


def _reload_after_selfsigned_reissue(state: dict, le_detail: str) -> tuple[bool, str]:
    """LE 没发下来但已回退新的 398 天自签证书: 重载/重启使用它的服务。.
    .
    否则 nginx 与 Xray 继续用内存里的旧证书; 报「已重签」而不是裸失败
    (v5.4.0: 纯 IP 部署装了 certbot 时, LE 失败不再表现为「续期失败」)。
    .
    """
    all_ok, parts = _reload_cert_consumers(state)
    return all_ok, f"自签证书已重签 (398 天): {le_detail}; " + " · ".join(parts)


def renew_cert(state: dict) -> tuple[bool, str]:  # noqa: PLR0911
    """续期已有证书; 当前还是自签证书时, 补签一次 Let's Encrypt。.

    「部署时申请失败 → 回退自签 → 之后再也没有机会拿到正式证书」是个死角:
    过去这里只要证书不是 letsencrypt 就直接拒绝, 而 /api/setup 又只能跑一次。.
    .
    """
    if not is_prod():
        return False, "跳过 (非生产环境, 无 systemd)"
    if not shutil.which("certbot"):
        # 纯 IP 部署没有 certbot 可跑 —— 但自签证书不能因此十年不换。
        # 重签 398 天的新证书并重载服务 (v5.4.0 证书轮换闸门的自签分支)。
        if (state.get("cert") or {}).get("type") == "selfsigned":
            return rotate_selfsigned(state)
        return False, "certbot 未安装 (apt-get install -y certbot 后重试)"
    if (state.get("cert") or {}).get("type") == "letsencrypt":
        # 手动续期也要把服务带上: certbot 只改了磁盘文件, nginx 与 Xray 的 Trojan
        # 入站不 reload/restart 就继续用旧证书 (P2-1)。
        return _renew_letsencrypt(state)
    ok, detail, cert_state = install_cert(state["domain"])
    state["cert"] = cert_state
    if cert_state.get("type") == "letsencrypt":
        return True, detail
    if cert_state.get("type") == "selfsigned" and ok:
        return _reload_after_selfsigned_reissue(state, detail)
    return False, detail or "Let's Encrypt 申请失败 (域名未解析? 80 端口未开放?)"


def rotate_selfsigned(state: dict) -> tuple[bool, str]:
    """重签自签证书 (398 天) 并重载使用它的服务。.

    纯 IP 部署没有 certbot, 但自签证书不能像以前那样 3650 天一次不换。
    Hysteria 的证书是独立一份 (客户端 sni + insecure 校验), 一起换掉;
    换完必须 reload/restart, 否则 nginx 与 Xray 继续用内存里的旧证书。.
    """
    cert = state.get("cert") or {}
    host = (state.get("domain") or "").strip() or "127.0.0.1"
    p = paths()
    cert_path = str(cert.get("cert_file") or p["cert_file"])
    key_path = str(cert.get("key_file") or p["cert_key"])
    ok, detail = generate_self_signed(host, cert_path, key_path)
    if not ok:
        return False, f"自签证书重签失败: {detail}"
    with contextlib.suppress(Exception):
        generate_hysteria_cert(host)
    refresh_cert_expiry(state)
    all_ok, parts = _reload_cert_consumers(state)
    summary = " · ".join(parts)
    if not all_ok:
        return False, f"自签证书已重签 (398 天), 但部分服务重载失败 ({summary})"
    return True, f"自签证书已重签 (398 天) 并重载服务 ({summary})"


def refresh_cert_expiry(state: dict) -> bool:
    """从磁盘上的证书文件回读 not_after 到 state["cert"]。.

    certbot 续期 (手动或 certbot.timer) 只写磁盘、不写 state; 不回读的话
    面板「剩余有效期」会永远停在旧值。返回是否更新了。.
    .
    """
    cert = state.get("cert") or {}
    cert_file = cert.get("cert_file") or ""
    if not cert_file or not os.path.isfile(cert_file):  # noqa: PTH113
        return False
    not_after = _cert_not_after(cert_file)
    if not_after and not_after != int(cert.get("not_after") or 0):
        cert["not_after"] = not_after
        state["cert"] = cert
        return True
    return False


def _cert_not_after(cert_file: str) -> int:
    try:
        from cryptography import x509 as _x509  # noqa: PLC0415

        with open(cert_file, "rb") as fh:  # noqa: PTH123
            cert = _x509.load_pem_x509_certificate(fh.read())
        return int(cert.not_valid_after_utc.timestamp())
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- 流量统计

#: 同一时刻并发展开多个仪表盘请求时, 用几秒缓存合并重复读取。
#: 不能跨过前端 20 秒采样窗口: 累计值不前进会让速率曲线先平后尖。
_stats_cache: dict = {}
_STATS_TTL = 5
_stats_read_lock = threading.Lock()


def xray_stats(state: dict, *, background: bool = False) -> Optional[dict]:  # noqa: UP045
    """Read cumulative inbound counters. Subscriptions refresh stale samples off the response path."""
    binary = bin_path("xray")
    api_port = int(state["ports"].get("api", 10085))
    tags = tuple(sorted(traffic_tags(state)))
    # Hysteria 2 的流量不经过 Xray API: 用它自带的流量统计 API (2.9+) 补上。
    # 没有 xray 二进制但有 hysteria 统计时也要出数 —— 纯 hysteria 部署
    # 同样需要流量可见 (v5.4.0 闭合「Hysteria 不计流量」缺口)。
    hy = state.get("hysteria_stats") or {}
    hy_port = int(hy.get("port") or 0)
    hy_secret = str(hy.get("secret") or "")
    if binary is None and not hy_port:
        return None
    cache_key = (paths()["home"], binary, api_port, tags, hy_port)
    now = int(time.time())

    # Cache entries are replaced atomically, so a subscription can use the last
    # successful sample while a single worker refreshes it.
    cached = _stats_cache.get(cache_key)
    if cached and (now - cached["ts"]) < _STATS_TTL:
        return cached["data"]
    if not _stats_read_lock.acquire(blocking=False):
        return cached["data"] if background and cached else None
    cached = _stats_cache.get(cache_key)
    if cached and (now - cached["ts"]) < _STATS_TTL:
        _stats_read_lock.release()
        return cached["data"]

    def read() -> Any:  # noqa: ANN401
        """read。."""
        try:
            xray_part = _read_xray_stats(binary, api_port, tags) if binary else None
            hy_part = _read_hysteria_stats(hy_port, hy_secret)
            result = _merge_stats(xray_part, hy_part)
            # Cache failures too, so requests cannot repeatedly spawn probes.
            _stats_cache.clear()
            _stats_cache[cache_key] = {"data": result, "ts": now}
            return result
        finally:
            _stats_read_lock.release()

    if background:
        try:
            threading.Thread(target=read, name="zp-xray-stats", daemon=True).start()
        except RuntimeError:
            _stats_read_lock.release()
        return cached["data"] if cached else None
    return read()


def _read_xray_stats(binary: str, api_port: int, tags: tuple[str, ...]) -> Optional[dict]:  # noqa: UP045

    # 先做一次 0.4s 的 TCP 预检: 端口没开时 `xray api` 自己要等 2-3 秒才报错,
    # 而仪表盘每次渲染都会调这里 (20s 轮询), 不预检会白白拖慢整个面板。
    if not _tcp_reachable("127.0.0.1", api_port, timeout=0.4):
        return None
    addr = f"127.0.0.1:{api_port}"
    ok, out = run(
        [binary, "api", "statsquery", f"--server={addr}", "-pattern", "inbound>>>"],
        timeout=3,
        env=xray_env(),
    )
    if not ok:
        return None
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None

    by_node: dict[str, dict] = {tag: {"uplink": 0, "downlink": 0} for tag in tags}
    uplink = downlink = 0
    for item in data.get("stat", []):
        name = item.get("name", "")
        parts = name.split(">>>")
        # 形如 inbound>>>vless-reality>>>traffic>>>uplink
        if len(parts) != 4 or parts[0] != "inbound":  # noqa: PLR2004
            continue
        tag, direction = parts[1], parts[3]
        if tag not in by_node or direction not in ("uplink", "downlink"):
            continue
        value = int(item.get("value", 0) or 0)
        by_node[tag][direction] += value
        if direction == "uplink":
            uplink += value
        else:
            downlink += value
    return {
        "uplink": uplink,
        "downlink": downlink,
        "total": uplink + downlink,
        "by_node": by_node,
        "available": True,
    }


# ---------------------------------------------------------------- 自检 / 诊断

def _read_hysteria_stats(port: int, secret: str) -> Optional[dict]:  # noqa: UP045
    """轮询 Hysteria 2.9+ 自带的流量统计 API (回环 + secret)。.

    方向语义经上游集成测试核实 (core/internal/integration_tests/
    trafficlogger_test.go): tx = 客户端→服务器 (上行), rx = 服务器→客户端
    (下行)。任何失败都安静返回 None, 与 Xray 统计同口径合并 —— hysteria
    节点的流量以前在仪表盘上永远是 0 B, 这就是缺口本身。.
    """
    if not port or not secret:
        return None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/traffic",
        headers={"Authorization": secret, "User-Agent": "ZeroProxy"},
    )
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    uplink = downlink = 0
    for entry in data.values():
        if not isinstance(entry, dict):
            continue
        uplink += int(entry.get("tx") or 0)
        downlink += int(entry.get("rx") or 0)
    return {
        "uplink": uplink,
        "downlink": downlink,
        "total": uplink + downlink,
        "by_node": {"hysteria2": {"uplink": uplink, "downlink": downlink}},
        "available": True,
    }


def _merge_stats(xray_part: Optional[dict], hy_part: Optional[dict]) -> Optional[dict]:  # noqa: UP045
    """把 Xray 入站计数与 Hysteria 统计合并成面板的单一口径。."""
    if xray_part is None and hy_part is None:
        return None
    if xray_part is None:
        return hy_part
    if hy_part is None:
        return xray_part
    by_node = dict(xray_part["by_node"])
    for tag, counters in hy_part["by_node"].items():
        entry = dict(by_node.get(tag) or {"uplink": 0, "downlink": 0})
        entry["uplink"] += counters["uplink"]
        entry["downlink"] += counters["downlink"]
        by_node[tag] = entry
    uplink = xray_part["uplink"] + hy_part["uplink"]
    downlink = xray_part["downlink"] + hy_part["downlink"]
    return {
        "uplink": uplink,
        "downlink": downlink,
        "total": uplink + downlink,
        "by_node": by_node,
        "available": True,
    }


def port_available(port: int, proto: str = "tcp") -> bool:
    """端口是否空闲 (用绑定探测, 不依赖 lsof/ss)。."""
    family = socket.AF_INET
    sock_type = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
    with socket.socket(family, sock_type) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", int(port)))
        except OSError:
            return False
    return True


#: "端口属于本机核心"的进程名 (ss / lsof 报出来的名字), 诊断据此区分"自己"和"别人"
OUR_PROCESSES = ("xray", "hysteria", "hysteria2", "nginx", "zeroproxy")


def port_owner(port: int, proto: str = "tcp") -> str:  # noqa: C901
    """占用该端口的进程名; 读不到 (工具缺失 / 没权限) 返回空串。.

    为什么需要它: 用"能不能 bind"判断端口占用时, 本机核心自己的监听也会被判成
    占用 —— Linux 上绑在 INADDR_ANY 的监听 socket 会挡住任何本地地址的 bind
    (`socket(7)`: "When the listening socket is bound to INADDR_ANY with a
    specific port then it is not possible to bind to this port for any local
    address")。因此「一键诊断」在健康的生产机上一定会把 4 个节点端口全报成冲突。
    要区分"被别的进程抢了"和"本来就是我们在监听", 只能去看占用者是谁。.
    .
    """
    port = int(port)
    if proto == "udp":
        ss_cmd, lsof_cmd = ["ss", "-Hlnpu"], ["lsof", "-nP", f"-iUDP:{port}"]
    else:
        ss_cmd, lsof_cmd = ["ss", "-Hlnpt"], ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"]
    if shutil.which("ss"):
        ok, out = run(ss_cmd, timeout=10)
        if ok:
            matched = False
            for line in out.splitlines():
                fields = line.split()
                # LISTEN 0 4096 0.0.0.0:8443 0.0.0.0:* users:(("xray",pid=1,fd=7))
                if len(fields) < 4 or fields[3].rsplit(":", 1)[-1] != str(port):  # noqa: PLR2004
                    continue
                matched = True
                found = re.search(r'users:\(\("([^"]+)"', line)
                if found:
                    return found.group(1)
            if matched:
                return "未知进程"
    if shutil.which("lsof"):
        ok, out = run(lsof_cmd, timeout=10)
        if ok:
            rows = [row for row in out.splitlines()[1:] if row.strip()]
            if rows:
                return rows[0].split()[0]
    return ""


def open_firewall_port(port: int, proto: str = "tcp") -> str:
    """尽力放行一个新端口 (仅 ufw; 云安全组管不到), 返回给用户看的说明。.

    链式代理要用到主力节点之外的新端口 (落地端入站 / 中转端入站), install.sh 里
    那 5 条放行规则覆盖不到, 所以这里在端口启用时顺手补一条 —— 否则用户会看到
    "面板说配好了, 客户端却连不上"。.
    .
    """
    target = f"{int(port)}/{proto}"
    ufw = shutil.which("ufw")
    if not ufw:
        return f"本机没有 ufw; 请确认云安全组已放行 {target}"
    ok, status = run([ufw, "status"], timeout=10)
    if not ok or "Status: active" not in status:
        return f"ufw 未启用; 请确认云安全组已放行 {target}"
    ok, out = run([ufw, "allow", target], timeout=15)
    if ok:
        return f"ufw 已放行 {target}"
    return f"ufw 放行 {target} 失败: {' '.join(out.split())[:80]}"


def open_firewall_ports(ports: list[int], proto: str = "tcp") -> str:
    """尽力放行一组端口 (仅 ufw), 返回给用户看的说明。.

    用于端口跳跃: 它是 3 个互不相邻的 UDP 端口, 放行连续区间会顺带把中间
    2000 个端口一起打开, 所以逐个放行。ufw 不可用时同样只是"请自己放行",
    不让这一步变成失败 (云端安全组本来就不受面板控制)。.
    .
    """
    targets = [f"{int(p)}/{proto}" for p in sorted({int(p) for p in ports})]
    if not targets:
        return "没有需要放行的端口"
    listed = " / ".join(targets)
    ufw = shutil.which("ufw")
    if not ufw:
        return f"本机没有 ufw; 请确认云安全组已放行 {listed}"
    ok, status = run([ufw, "status"], timeout=10)
    if not ok or "Status: active" not in status:
        return f"ufw 未启用; 请确认云安全组已放行 {listed}"
    # PERF-3: 解析现有 ufw status 放行列表, 仅对尚未放行的差集端口调 ufw allow
    already_allowed: set[str] = set()
    for line in status.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].upper() == "ALLOW":  # noqa: PLR2004
            already_allowed.add(parts[0].lower())
    missing = [t for t in targets if t.lower() not in already_allowed]
    if not missing:
        return f"ufw 已放行 {listed}"
    failed = []
    for target in missing:
        ok, out = run([ufw, "allow", target], timeout=15)
        if not ok:
            failed.append(f"{target} ({' '.join(out.split())[:60]})")
    if failed:
        return "放行失败: " + "; ".join(failed)
    return f"ufw 已放行 {listed}"


def journal_tail(name: str, lines: int = 40) -> str:
    """服务日志尾部 (仅 Linux/systemd)。."""
    if not is_prod() or shutil.which("journalctl") is None:
        return "非生产环境, 无 journalctl"
    ok, out = run(["journalctl", "-u", name, "-n", str(int(lines)), "--no-pager"], timeout=20)
    return out if ok else f"读取失败: {out[:200]}"


def xray_config_test() -> tuple[bool, str]:
    """生产环境下用 `xray -test` 校验现网配置。."""
    binary = bin_path("xray")
    if binary is None:
        return True, "跳过 (未安装 xray)"
    ok, out = run(
        [binary, "-test", "-c", paths()["xray_config"]], timeout=60, env=xray_env(),
    )
    summary = " ".join(out.split())
    if not ok:
        # Nested Xray errors put the useful cause last; callers may truncate the result.
        summary = summary.rsplit(" > ", 1)[-1].split("Failed to start:", 1)[-1].strip()
    return ok, summary[:200] if ok else summary[-600:]


# ---------------------------------------------------------------- 连通性探测

def _tcp_reachable(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False

def xray_env() -> dict:
    """Xray 进程需要的额外环境变量。.

    Xray 只从「可执行文件所在目录」或 `XRAY_LOCATION_ASSET` 找 geoip.dat /
    geosite.dat —— 不设这个变量, 面板生成的 geo 分流规则会让 Xray 直接启动
    失败 (见 geodata.py 顶部说明)。因此所有 xray 调用都统一带上它。.
    .
    """
    from .config import paths as _paths  # noqa: PLC0415

    geo = _paths()["geo_dir"]
    if os.path.isdir(geo):  # noqa: PTH112
        return {"XRAY_LOCATION_ASSET": geo}
    return {}


def tcp_connect_ms(host: str, port: int, timeout: float = 3.0) -> tuple[bool, float, str]:
    """TCP 握手耗时 (毫秒)。返回 (可达, ms, 说明)。."""
    start = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, (time.perf_counter() - start) * 1000, "TCP 握手成功"
    except OSError as exc:
        return False, -1.0, f"{type(exc).__name__}: {exc}"


def tls_handshake_ms(
    host: str, port: int, sni: str = "", timeout: float = 5.0,
) -> tuple[bool, float, str]:
    """TLS 握手耗时 (毫秒)。.

    这是本面板最有价值的节点体检: 对 Reality 入站做一次真实 TLS 握手 — 若
    dest / serverName / 密钥不匹配, 握手会失败; 对 Trojan / WS 则同时验证了
    证书链与 nginx 反代是否通。证书校验关闭 (自签 / Reality 会转发目标站点
    证书, 本机无从建立信任链)。.
    .
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.set_alpn_protocols(["http/1.1"])
    start = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as raw:  # noqa: SIM117
            with ctx.wrap_socket(raw, server_hostname=sni or host) as tls:
                tls.version()
        return True, (time.perf_counter() - start) * 1000, "TLS 握手成功"
    except (OSError, ssl.SSLError) as exc:
        return False, -1.0, f"{type(exc).__name__}: {exc}"


def udp_port_listening(port: int) -> bool | None:
    """UDP 端口是否有进程在监听 (Hysteria 2 无法用 TCP 探测)。.

    Linux 读 /proc/net/udp*, 其他平台退回 lsof; 都不可用时返回 None (未知)。.
    .
    """
    hexed = f"{int(port):04X}"
    scanned = False
    for proc_file in ("/proc/net/udp", "/proc/net/udp6"):
        if not os.path.exists(proc_file):  # noqa: PTH110
            continue
        scanned = True
        try:
            with open(proc_file, "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
                next(fh, None)  # 跳过表头
                for line in fh:
                    parts = line.split()
                    if len(parts) > 1 and parts[1].rsplit(":", 1)[-1].upper() == hexed:
                        return True
        except OSError:
            continue
        # 注意: 这里**不能** return False —— 看完 /proc/net/udp 还要看 udp6。
        # 以前一读完第一张表就下结论, 于是只监听 IPv6 的进程会被判成"没在监听"。
    # PERF-3: Linux 已扫描 /proc/net/udp* 且未命中时直接返回 False, 不再每 0.15s 回退全系统扫描的 lsof
    if scanned:
        return False
    if shutil.which("lsof"):
        ok, out = run(["lsof", "-nP", f"-iUDP:{int(port)}"], timeout=10)
        if ok and out.strip():  # noqa: SIM103
            return True
        return False
    return None


def _probe_target(state: dict, node_id: str) -> tuple[str, str, int, str]:
    """(host, 探测方式, 端口, SNI) — 探测方式 ∈ tcp / tls / udp。."""
    ports = state.get("ports", {})
    entry = chain_entry(state, node_id)
    if entry is not None:
        # 链式入口节点: 本机新入站 (Reality), 与主力节点同一套密钥/SNI
        return "127.0.0.1", "tls", int(entry.get("local_port") or 0), state["reality"]["server_name"]
    if node_id == "vless-ws":
        # WS 入站是明文回环端口, TLS 由 nginx 终结 —— 这里只验证入站存活
        return "127.0.0.1", "tcp", int(ports.get("ws_internal", 6000)), ""
    if node_id == "hysteria2":
        return "127.0.0.1", "udp", int(ports.get("hysteria", 30001)), ""
    key = NODE_BY_ID[node_id]["port_key"]
    sni = state["reality"]["server_name"] if key in ("reality", "xhttp") else state.get("domain", "")
    return "127.0.0.1", "tls", int(ports.get(key, 0)), sni


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    """读满 n 字节 (或对端关闭/超时)。."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def _socks5_open(sock: socket.socket, host: str, port: int) -> tuple[bool, str]:  # noqa: PLR0911
    """在已连上的 socket 上完成 SOCKS5 协商 + CONNECT, 返回 (是否成功, 说明)。.

    坑 (真机踩到过): 必须把**整个回复**读完 —— Xray 的 SOCKS 入站回的是 10 字节
    (`05 00 00 01` + BND.ADDR `0.0.0.0` + BND.PORT `0`), 只读 4 字节会把剩下的 6 字节
    留在接收缓冲区里, 紧接着的 TLS 记录头就被读成 `000000000000` → 客户端报
    `WRONG_VERSION_NUMBER`, 面板上表现为"节点全部握手失败", 而这 4 个节点其实完全正常。.
    .
    """
    sock.sendall(b"\x05\x01\x00")
    greeting = _recv_exact(sock, 2)
    if len(greeting) < 2 or greeting[0] != 5 or greeting[1] != 0:  # noqa: PLR2004
        return False, "SOCKS5 协商失败"
    addr = host.encode()
    if len(addr) > 255:  # noqa: PLR2004
        return False, "SOCKS5 目标域名过长"
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(addr)]) + addr + int(port).to_bytes(2, "big"))
    head = _recv_exact(sock, 4)
    if len(head) < 4 or head[0] != 5:  # noqa: PLR2004
        return False, "SOCKS5 回复不完整"
    if head[1] != 0:
        return False, f"SOCKS5 连接被拒 (code={head[1]})"
    atyp = head[3]
    if atyp == 1:      # IPv4
        tail = 4 + 2
    elif atyp == 4:    # IPv6  # noqa: PLR2004
        tail = 16 + 2
    else:              # 域名: 1 字节长度 + 域名 + 端口
        n = _recv_exact(sock, 1)
        if not n:
            return False, "SOCKS5 回复不完整"
        tail = n[0] + 2
    if len(_recv_exact(sock, tail)) < tail:
        return False, "SOCKS5 回复不完整"
    return True, "已建立隧道"


def _socks5_tls_probe(proxy_port: int, host: str, port: int, timeout: float = 8.0) -> tuple[bool, float, str]:
    """经本地 SOCKS5 隧道对目标做一次真实 TLS 握手 —— 节点深度体检的判据。.

    只做 SOCKS5 CONNECT 是不够的: Xray 的 SOCKS 入站会**先回成功**再尝试dial,
    节点不通时失败发生在之后 (连接被关掉)。因此必须真的跑一次往返 —— 这里让
    TLS 握手穿过隧道直达伪装目标: 通了就说明"客户端→节点→服务器出站→目标"
    整条链路都在工作。.
    .
    """
    start = time.perf_counter()
    sock = None
    try:
        sock = socket.create_connection(("127.0.0.1", proxy_port), timeout=timeout)
        sock.settimeout(timeout)
        ok, detail = _socks5_open(sock, host, port)
        if not ok:
            return False, -1.0, detail
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            tls.version()
        sock = None
        return True, (time.perf_counter() - start) * 1000, f"隧道 + 到 {host} 的 TLS 往返成功"
    except (OSError, ssl.SSLError) as exc:
        return False, -1.0, f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            with contextlib.suppress(OSError):
                    sock.close()


def _dechunk(raw: bytes) -> bytes:
    """把 HTTP/1.1 chunked 正文还原 (有的回显服务用分块传输)。."""
    out = bytearray()
    while raw:
        line, sep, rest = raw.partition(b"\r\n")
        if not sep and not rest:
            break
        try:
            size = int(line.split(b";", 1)[0].strip(), 16)
        except ValueError:
            return bytes(out) if out else raw          # 不是分块正文, 原样返回
        if size == 0:
            break
        out += rest[:size]
        raw = rest[size + 2:] if len(rest) >= size + 2 else b""
    return bytes(out)


def socks5_http_get(  # noqa: C901, PLR0912, PLR0915
    proxy_port: int, host: str, port: int = 80, path: str = "/", timeout: float = 8.0,
) -> tuple[str, str]:
    """经本地 SOCKS5 隧道发一次 HTTP/1.1 GET, 返回 (正文, 说明)。.

    链式代理"落地出口 IP"就是靠这个读回来的 —— 走的是真实数据面, 因此顺带
    把整条链 (客户端 → 本机入站 → 落地端 → 目标站) 都验证了一遍。

    正文必须读完整: 回显服务的 IP 可能被拆成多个 TCP 分段, 也可能走 chunked 传输 ——
    只凭"正文非空"就收工会把 IP 截断 (真机踩到过: 落地服务器的 IPv6 出口地址被读成
    `2401:1fe0:6` 这样的半截, 面板显示的出口 IP 就是错的)。.
    .
    """
    sock = None
    try:
        sock = socket.create_connection(("127.0.0.1", int(proxy_port)), timeout=timeout)
        sock.settimeout(timeout)
        ok, detail = _socks5_open(sock, host, int(port))
        if not ok:
            return "", detail
        request = (
            f"GET {path or '/'} HTTP/1.1\r\nHost: {host}\r\n"
            "User-Agent: curl/8\r\nAccept: */*\r\nConnection: close\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        chunks: list[bytes] = []
        total = 0
        head_end = -1
        while total < 8192:  # noqa: PLR2004
            try:
                chunk = sock.recv(4096)
            except (socket.timeout, OSError):  # noqa: UP041
                break
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            raw = b"".join(chunks)
            if head_end < 0:
                idx = raw.find(b"\r\n\r\n")
                if idx >= 0:
                    head_end = idx + 4
            if head_end < 0:
                continue
            head, body = raw[:head_end], raw[head_end:]
            if re.search(rb"transfer-encoding:\s*chunked", head, re.I):  # noqa: FURB167
                if body.endswith(b"0\r\n\r\n") or body.endswith(b"0\r\n"):  # noqa: PIE810
                    break
            else:
                # 有 Content-Length 就必须读满
                size = re.search(rb"content-length:\s*(\d+)", head, re.I)  # noqa: FURB167
                if size is not None:
                    if len(body) >= int(size.group(1)):
                        break
                elif body.strip():
                    break
        raw = b"".join(chunks)
        if not raw:
            return "", "隧道已建立, 但对端没有返回数据"
        head, _, body = raw.partition(b"\r\n\r\n")
        if b"200" not in head.split(b"\r\n", 1)[0]:
            # 状态行先解析出来再拼 —— **不能把带反斜杠的表达式写进 f-string 里**:
            # 那是 Python 3.12 (PEP 701) 才允许的写法, 而面板要装在 Debian 12
            # (Python 3.11) 上, 在那里整个模块 import 就 SyntaxError (见 README 8.94)。
            status_line = head.split(b"\r\n", 1)[0].decode("latin1")
            return "", f"目标站返回异常: {status_line}"
        if re.search(rb"transfer-encoding:\s*chunked", head, re.I):  # noqa: FURB167
            body = _dechunk(body)
        return body.decode("utf-8", "replace").strip(), "HTTP 往返成功"
    except OSError as exc:
        return "", f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            with contextlib.suppress(OSError):
                    sock.close()


def _cert_sha256_hex(cert_file: str) -> str:
    """叶子证书 DER 的 SHA256 (十六进制) —— Xray 26 的 `pinnedPeerCertSha256` 格式。."""
    try:
        with open(cert_file, "rb") as fh:  # noqa: PTH123
            data = fh.read()
        leaf = x509.load_pem_x509_certificate(data)   # fullchain 的第一张就是叶子
        digest = hashes.Hash(hashes.SHA256())
        digest.update(leaf.public_bytes(serialization.Encoding.DER))
        return digest.finalize().hex()
    except (OSError, ValueError):
        return ""


def client_tls_settings(state: dict) -> dict:
    """Xray 26 客户端可用的 TLS 设置。.

    坑: Xray 25 起 `allowInsecure` 已被移除 (26.3 上直接拒绝加载配置, 报
    "The feature allowInsecure has been removed and migrated to pinnedPeerCertSha256"),
    自签证书场景必须改成固定对端证书指纹; 真实 CA 证书 (Let's Encrypt) 正常校验即可。.
    .
    """
    domain = state.get("domain", "")
    cert = state.get("cert", {})
    cert_file = cert.get("cert_file") or ""
    settings: dict = {"serverName": domain}
    if cert.get("type") != "letsencrypt" and cert_file:
        pin = _cert_sha256_hex(cert_file)
        if pin:
            settings["pinnedPeerCertSha256"] = pin
    return settings


def _flat_vless_settings(address: str, port: int, uuid: str, flow: str) -> dict:
    """扁平形式的 VLESS 出站 settings。.

    Xray 26.12 起移除了嵌套的 `settings.vnext[]` 写法 (上游 PR #7505/#7599,
    旧写法直接报 "feature removed" 错误); 扁平键位 (`address`/`port`/`id`/
    `flow`/`encryption` 直接放在 settings 下) 在 ZeroProxy 支持的全部版本
    (25.12+ 实测) 上都被接受。
    """
    return {"address": address, "port": port, "id": uuid, "encryption": "none", "flow": flow}


def client_config(state: dict, node_id: str, socks_port: int) -> dict | None:
    """把一个节点渲染成最小可用的 Xray 客户端配置 (含本地 SOCKS 入站)。.

    这是面板"深度体检"用的: 客户端 → 节点 → 出站 走完整链路, Reality 的
    密钥 / SNI / 伪装目标 / 传输层任何一处不对都会连不通。Hysteria 2 需要
    hysteria 客户端, 这里不支持 (返回 None)。.

    出站一律使用扁平 settings 形式 —— 深度体检的临时客户端用的就是服务器
    当前安装的 xray 二进制, 26.12.22 起嵌套 vnext/servers 写法直接报错。
    .
    """
    reality = state["reality"]
    ports = state.get("ports", {})
    domain = state.get("domain", "")
    uuid = state.get("uuid", "")
    common = {"serverName": reality["server_name"], "fingerprint": "chrome"}
    outbound: dict | None = None

    chain = chain_entry(state, node_id)
    if chain is not None:
        # 链式入口节点: 客户端连本机新入站 (Reality), 本机再把流量交给落地端。
        # 深度体检走的就是这条完整链路 —— 落地端不通 / 参数不对会在这里暴露。
        outbound = {
            "protocol": "vless",
            "settings": _flat_vless_settings("127.0.0.1", int(chain.get("local_port") or 0), uuid, ""),
            "streamSettings": {
                "network": "tcp",
                "security": "reality",
                "tcpSettings": {"header": {"type": "none"}},
                "realitySettings": {
                    **common,
                    "publicKey": reality["public_key"],
                    "shortId": reality["short_id"],
                    "spiderX": "/",
                },
            },
        }
    elif node_id == "vless-reality":
        outbound = {
            "protocol": "vless",
            "settings": _flat_vless_settings("127.0.0.1", int(ports["reality"]), uuid, "xtls-rprx-vision"),
            "streamSettings": {"network": "tcp", "security": "reality", "realitySettings": {
                **common, "publicKey": reality["public_key"], "shortId": reality["short_id"], "spiderX": "/"}},
        }
    elif node_id == "vless-xhttp":
        xhttp = state.get("xhttp", {})
        outbound = {
            "protocol": "vless",
            "settings": _flat_vless_settings("127.0.0.1", int(ports["xhttp"]), uuid, ""),
            "streamSettings": {"network": "xhttp", "security": "reality",
                               "xhttpSettings": {"host": xhttp.get("host") or reality["server_name"],
                                                 "path": xhttp.get("path") or "/",
                                                 "mode": xhttp.get("mode") or "auto"},
                               "realitySettings": {
                                   **common, "publicKey": reality["public_key"],
                                   "shortId": reality["short_id"], "spiderX": "/"}},
        }
    elif node_id == "vless-ws":
        from .config import WS_PATH  # noqa: PLC0415

        outbound = {
            "protocol": "vless",
            "settings": _flat_vless_settings(domain, 443, uuid, ""),
            "streamSettings": {"network": "ws", "security": "tls",
                               "wsSettings": {"path": WS_PATH, "headers": {"Host": domain}},
                               "tlsSettings": client_tls_settings(state)},
        }
    elif node_id == "trojan":
        outbound = {
            "protocol": "trojan",
            # 同上: 26.12 移除嵌套 servers 形式, 扁平 address/port/password 全版本可用。
            "settings": {"address": domain, "port": int(ports["trojan"]),
                         "password": state.get("trojan_password", "")},
            "streamSettings": {"network": "tcp", "security": "tls",
                               "tlsSettings": client_tls_settings(state)},
        }

    if outbound is None:
        return None
    outbound["tag"] = "node"
    return {
        "log": {"loglevel": "error"},
        "inbounds": [{"listen": "127.0.0.1", "port": socks_port, "protocol": "socks",
                      "settings": {"udp": False}}],
        "outbounds": [outbound],
    }


#: `hysteria ping` 的 connected 行输出 Go duration 人类可读字符串
#: ("354.292µs" / "95.759791ms" / 复合形如 "1m3.5s"), 解析成毫秒。
_HY_DURATION_RE = re.compile(
    r"^(?:(?P<h>\d+(?:\.\d+)?)h)?"
    r"(?:(?P<m>\d+(?:\.\d+)?)m)?"
    r"(?:(?P<s>\d+(?:\.\d+)?)s)?"
    r"(?:(?P<ms>\d+(?:\.\d+)?)ms)?"
    r"(?:(?P<us>\d+(?:\.\d+)?)\u00b5s)?"
    r"(?:(?P<ns>\d+(?:\.\d+)?)ns)?$",
)


def _hy_duration_ms(text: str) -> float | None:
    """把 Go duration 字符串解析成毫秒; 无法解析返回 None。."""
    match = _HY_DURATION_RE.fullmatch(text.strip())
    if match is None or not any(match.groupdict().values()):
        return None
    total = 0.0
    for unit, factor in (("h", 3_600_000.0), ("m", 60_000.0), ("s", 1_000.0),
                         ("ms", 1.0), ("us", 0.001), ("ns", 0.000_001)):
        value = match.group(unit)
        if value:
            total += float(value) * factor
    return total


def _hysteria_ping_probe(state: dict, timeout: float = 9.0) -> dict | None:
    """Hysteria 2 深度体检: `hysteria ping` 完整走一次节点并做代理内 TCP 往返。.

    判据与 Xray 深度体检 (_socks5_tls_probe) 对齐: 通了说明"面板 → QUIC
    握手 → 服务器出站 → 伪装目标"整条链路在工作 —— 口令 / SNI / obfs /
    传输层任何一处不匹配都过不去。返回 None 表示 hysteria 二进制不可用,
    由调用方退回浅探测 (与 probe_all 的既有兜底口径一致)。
    .
    """
    import tempfile  # noqa: PLC0415

    from . import hysteria_config  # noqa: PLC0415

    binary = bin_path("hysteria2")
    if not binary:
        return None

    dest = str((state.get("reality") or {}).get("dest") or "")
    port = int((state.get("ports") or {}).get("hysteria") or 0)
    if not dest or not port:
        return {"node": "hysteria2", "ok": None, "kind": "deep", "ms": None,
                "detail": "Hysteria 2 深度体检条件不足 (伪装目标或端口未配置)"}

    # 面板与 hysteria 同机, 直连回环避开公网 DNS / 发夹 NAT;
    # sni + insecure 与订阅分发口径一致 (自签证书, 见 share_links 的 sni/insecure 参数)。
    conf: dict[str, Any] = {
        "server": f"127.0.0.1:{port}",
        "auth": str(state.get("hysteria_password") or ""),
        "tls": {"sni": str(state.get("domain") or "127.0.0.1"), "insecure": True},
    }
    obfs = hysteria_config.obfs_config(state)
    if obfs:
        conf["obfs"] = obfs

    workdir = tempfile.mkdtemp(prefix="zp-hyprobe-")
    cfg_path = os.path.join(workdir, "client.yaml")  # noqa: PTH118
    try:
        with open(cfg_path, "w", encoding="utf-8") as fh:  # noqa: PTH123
            yaml.safe_dump(conf, fh, allow_unicode=True)
        try:
            proc = subprocess.run(  # noqa: S603
                [binary, "ping", dest, "-c", cfg_path,
                 "--log-format", "json", "--disable-update-check"],
                capture_output=True, text=True, timeout=timeout + 3, check=False,
            )
        except subprocess.TimeoutExpired:
            return {"node": "hysteria2", "ok": False, "kind": "deep", "ms": None,
                    "detail": f"深度体检超时 ({timeout + 3:.0f}s, QUIC 握手未完成)"}
        return _hysteria_ping_result(proc, dest)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _hysteria_ping_json_entries(proc: subprocess.CompletedProcess) -> list[dict]:
    """提取 `hysteria ping` 输出里的 JSON 日志条目 (日志走 stderr)。."""
    entries: list[dict] = []
    for raw in f"{proc.stderr or ''}\n{proc.stdout or ''}".splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def _hysteria_ping_latency(proc: subprocess.CompletedProcess) -> float | None:
    """从 connected 行取整条链路耗时 (毫秒); 没有则 None。."""
    for entry in _hysteria_ping_json_entries(proc):
        value = entry.get("time")
        if entry.get("msg") == "connected" and isinstance(value, str):
            # connected 行有两个 "time" 键 (时间戳 + 时长), json.loads 取后者。
            parsed = _hy_duration_ms(value)
            if parsed is not None:
                return parsed
    return None


def _hysteria_ping_error(proc: subprocess.CompletedProcess) -> str:
    """取 fatal 行的错误文本。."""
    for entry in _hysteria_ping_json_entries(proc):
        if entry.get("level") == "fatal":
            error = str(entry.get("error") or "")
            if error:
                return error
    return ""


def _hysteria_ping_result(proc: subprocess.CompletedProcess, dest: str) -> dict:
    """把解析结果合成深度体检的统一结果格式。."""
    duration_ms = _hysteria_ping_latency(proc)
    if duration_ms is not None and proc.returncode == 0:
        return {"node": "hysteria2", "ok": True, "kind": "deep", "ms": round(duration_ms, 1),
                "detail": f"深度握手 + 真实出口往返 ({dest}) 通过"}
    error = _hysteria_ping_error(proc)
    if duration_ms is None:
        return {"node": "hysteria2", "ok": False, "kind": "deep", "ms": None,
                "detail": f"深度握手失败: {error or '未知错误'} (口令/SNI/obfs 或传输层不匹配?)"}
    return {"node": "hysteria2", "ok": False, "kind": "deep", "ms": None,
            "detail": f"深度握手未完成 (exit {proc.returncode}): {error or '未知错误'}"}


def deep_probe_node(state: dict, node_id: str, timeout: float = 9.0) -> dict:  # noqa: C901, PLR0911, PLR0912
    """节点深度体检: 起一个临时客户端, 真的从节点穿到外网。.

    为什么需要它: 只做 TLS 握手的浅探测无法发现 Reality 认证失败 —— 认证失败时
    服务端会**回落到真实伪装站点**, 裸 TLS 握手照样成功 (这正是"面板全绿但节点
    不通"的来源)。这里用真实 Xray 客户端 + 真实数据面, 任何一处不匹配都过不去。
    Hysteria 2 走 `hysteria ping` (完整 QUIC 握手 + 代理内 TCP 往返), 无二进制时
    退回浅探测。
    .
    """
    import tempfile  # noqa: PLC0415

    from .config import NODE_BY_ID  # noqa: PLC0415

    chain = chain_entry(state, node_id)
    if chain is not None:
        if not chain.get("enabled", True):
            return {"node": node_id, "ok": None, "kind": "off", "ms": None, "detail": "链式节点已停用"}
    elif not state.get("nodes", {}).get(node_id, True):
        return {"node": node_id, "ok": None, "kind": "deep", "ms": None, "detail": "节点已关闭"}

    if node_id == "hysteria2":
        result = _hysteria_ping_probe(state, timeout)
        if result is not None:
            return result
        # 无 hysteria 二进制: 退回浅探测 (UDP 监听检查), 与 probe_all 的兜底口径一致。
        return probe_node(state, node_id, timeout)

    if node_id == "trojan" and not os.path.exists(state["cert"].get("cert_file") or ""):  # noqa: PTH110
        return {"node": node_id, "ok": False, "kind": "deep", "ms": None,
                "detail": "证书未就绪, 入站未生效"}

    binary = bin_path("xray")
    if not binary:
        return {"node": node_id, "ok": None, "kind": "deep", "ms": None,
                "detail": "xray 二进制不可用, 无法深度体检"}
    socks_port = _free_port()
    config = client_config(state, node_id, socks_port)
    if config is None:
        return {"node": node_id, "ok": None, "kind": "deep", "ms": None,
                "detail": "该节点不支持深度体检"}

    host, port = state["reality"]["dest"].rsplit(":", 1)
    workdir = tempfile.mkdtemp(prefix="zp-probe-")
    cfg_path = os.path.join(workdir, "client.json")  # noqa: PTH118
    with open(cfg_path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(config, fh)
    proc = subprocess.Popen(  # noqa: S603
        [binary, "run", "-c", cfg_path],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, **xray_env()},
    )
    try:
        deadline = time.time() + 4
        while time.time() < deadline and not _tcp_reachable("127.0.0.1", socks_port, 0.3):
            if proc.poll() is not None:
                return {"node": node_id, "ok": False, "kind": "deep", "ms": None,
                        "detail": "临时客户端启动失败 (xray 退出, 详见 journalctl -u xray)"}
            time.sleep(0.15)
        if not _tcp_reachable("127.0.0.1", socks_port, 0.3):
            return {"node": node_id, "ok": False, "kind": "deep", "ms": None,
                    "detail": "临时客户端 SOCKS 端口未就绪"}
        ok, ms, detail = _socks5_tls_probe(socks_port, host, int(port or 443), timeout=timeout)
        if chain is not None:
            shown = chain.get("local_port", "")
            via = f" · 经落地 {chain.get('host')}:{chain.get('port')}"
        else:
            port_label = NODE_BY_ID[node_id]["port_key"]
            shown = 443 if node_id in ("vless-ws",) else state["ports"].get(port_label, "")  # noqa: FURB171
            via = ""
        if ok:
            return {"node": node_id, "ok": True, "kind": "deep", "ms": round(ms, 1),
                    "detail": f"{shown}{via} · 深度握手 + 真实出口往返 ({state['reality']['dest']}) 通过"}
        return {"node": node_id, "ok": False, "kind": "deep", "ms": None,
                "detail": f"{shown}{via} · {detail}" + (" (落地端不可达 / 凭据失效?)"
                                                       if chain is not None
                                                       else " (Reality 密钥/SNI/伪装目标 或传输层不匹配)")}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
            proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)


def probe_node(state: dict, node_id: str, timeout: float = 4.0) -> dict:  # noqa: PLR0911, RUF100
    """单节点体检: 握手耗时 + 结论。."""
    chain = chain_entry(state, node_id)
    if chain is not None:
        if not chain.get("enabled", True):
            return {"node": node_id, "ok": None, "kind": "off", "ms": None, "detail": "链式节点已停用"}
    elif not state.get("nodes", {}).get(node_id, True):
        return {"node": node_id, "ok": None, "kind": "off", "ms": None, "detail": "节点已关闭"}

    if node_id == "trojan" and not os.path.exists(state["cert"].get("cert_file") or ""):  # noqa: PTH110
        return {
            "node": node_id,
            "ok": False,
            "kind": "tls",
            "ms": None,
            "detail": "证书未就绪, 入站未生效",
        }

    host, kind, port, sni = _probe_target(state, node_id)
    if not port:
        return {"node": node_id, "ok": False, "kind": kind, "ms": None, "detail": "端口未配置"}

    if kind == "tcp":
        ok, ms, detail = tcp_connect_ms(host, port, timeout)
    elif kind == "tls":
        ok, ms, detail = tls_handshake_ms(host, port, sni, timeout)
    else:
        listening = udp_port_listening(port)
        if listening is None:
            return {
                "node": node_id,
                "ok": None,
                "kind": "udp",
                "ms": None,
                "detail": f"UDP {port} 无法主动探测 (环境不支持)",
            }
        return {
            "node": node_id,
            "ok": listening,
            "kind": "udp",
            "ms": None,
            "detail": f"UDP {port} {'监听中' if listening else '未监听'}",
        }
    return {
        "node": node_id,
        "ok": bool(ok),
        "kind": kind,
        "ms": round(ms, 1) if ok else None,
        "detail": f"{port} · {detail}",
    }


def deep_probe_all(state: dict, timeout: float = 9.0) -> list[dict]:  # noqa: PERF203, RUF100
    """对 4 个 TCP 节点逐个做深度体检 (串行: 单核小内存 VPS 上别同时起 4 个内核)。."""
    results = []
    targets = ("vless-reality", "vless-xhttp", "vless-ws", "trojan") + tuple(  # noqa: RUF005
        f"chain-{e['id']}" for e in chain_entries(state) if e.get("id") and e.get("enabled", True)
    )
    for nid in targets:
        try:
            results.append(deep_probe_node(state, nid, timeout))
        except Exception as exc:  # noqa: BLE001, PERF203 — 体检异常不能让接口 500
            results.append({"node": nid, "ok": False, "kind": "deep", "ms": None,
                            "detail": f"深度体检异常: {exc}"})
    return results


def probe_all(state: dict, timeout: float = 4.0, deep: bool = False) -> dict:  # noqa: FBT001, FBT002
    """全部节点 + 服务器出网 RTT。每个节点独立线程, 最慢一项决定总耗时。.

    deep=True 时对 4 个 TCP 节点改用"真实客户端穿一次"的深度体检, Hysteria 2
    改用 `hysteria ping` (见 deep_probe_node); 本地开发 / 无对应二进制时自动
    退回浅探测。.
    .
    """
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    from .config import NODE_IDS  # noqa: PLC0415

    nodes = list(NODE_IDS) + [
        f"chain-{e['id']}" for e in chain_entries(state) if e.get("id")
    ]
    dest_host, dest_port = state["reality"]["dest"].rsplit(":", 1)
    if deep and is_prod() and bin_path("xray") is not None:
        results = deep_probe_all(state, max(timeout, 9.0))
        # 与 deep_probe_all 逐节点兜底同款: hysteria ping 二进制存在但不可执行 /
        # 架构不符时 subprocess 会抛 PermissionError/OSError, 不能让它 500 整个接口。
        try:
            results.append(deep_probe_node(state, "hysteria2", max(timeout, 9.0)))
        except Exception as exc:  # noqa: BLE001 — 体检异常不能让接口 500
            results.append({"node": "hysteria2", "ok": False, "kind": "deep", "ms": None,
                            "detail": f"深度体检异常: {exc}"})
        dest_ok, dest_ms, dest_detail = tcp_connect_ms(dest_host, int(dest_port or 443), max(timeout, 5.0))
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(nodes) + 1)) as pool:
            futures = {nid: pool.submit(probe_node, state, nid, timeout) for nid in nodes}
            dest = pool.submit(tcp_connect_ms, dest_host, int(dest_port or 443), max(timeout, 5.0))
            results = []
            for nid in nodes:
                try:
                    results.append(futures[nid].result())
                except Exception as exc:  # noqa: BLE001, PERF203
                    results.append(
                        {"node": nid, "ok": False, "kind": "?", "ms": None, "detail": f"探测异常: {exc}"},
                    )
            dest_ok, dest_ms, dest_detail = dest.result()

    from . import chain  # noqa: PLC0415

    ok_count = sum(1 for r in results if r["ok"])
    label = "深度握手" if deep and is_prod() and bin_path("xray") is not None else "握手"
    return {
        "checked_at": int(time.time()),
        "chain_revision": chain.routing_fingerprint(state),
        "nodes": results,
        "deep": bool(deep),
        "summary": f"{ok_count}/{len(results)} 个节点{label}成功",
        "dest": {
            "address": state["reality"]["dest"],
            "ok": dest_ok,
            "ms": round(dest_ms, 1) if dest_ok else None,
            "detail": dest_detail,
        },
    }


# ---------------------------------------------------------------- Reality 伪装目标自愈与优选

REALITY_DEST_POOL: tuple[dict[str, str], ...] = (
    {"server_name": "gateway.icloud.com", "dest": "gateway.icloud.com:443", "tag": "Apple iCloud (极紧凑证书)"},
    {"server_name": "swdist.apple.com", "dest": "swdist.apple.com:443", "tag": "Apple CDN"},
    {"server_name": "itunes.apple.com", "dest": "itunes.apple.com:443", "tag": "Apple iTunes"},
    {"server_name": "www.yahoo.com", "dest": "www.yahoo.com:443", "tag": "Yahoo (国际骨干)"},
    {"server_name": "cdn.cloudflare.net", "dest": "cdn.cloudflare.net:443", "tag": "Cloudflare Anycast"},
    {"server_name": "dl.google.com", "dest": "dl.google.com:443", "tag": "Google CDN"},
)


def probe_reality_target(server_name: str, dest: str, timeout: float = 3.5) -> dict:
    """探测单个 Reality 伪装目标: 连通性、RTT 以及证书链体积 (REALITY 要求 <= 8192 字节)。."""
    if not dest:
        return {
            "server_name": server_name,
            "dest": dest,
            "ok": False,
            "ms": None,
            "cert_bytes": 0,
            "cert_safe": False,
            "detail": "目标为空",
        }

    parts = dest.rsplit(":", 1)
    host = parts[0]
    port = int(parts[1]) if len(parts) > 1 else 443
    sni = server_name or host

    start = time.perf_counter()
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with ctx.wrap_socket(sock, server_hostname=sni) as ssock:
            der = ssock.getpeercert(binary_form=True) or b""
            rtt_ms = round((time.perf_counter() - start) * 1000, 1)
            cert_len = len(der)
            cert_safe = cert_len <= 8192  # noqa: PLR2004
            status_desc = "正常" if cert_safe else "溢出 (>8KB)"
            return {
                "server_name": sni,
                "dest": f"{host}:{port}",
                "ok": True,
                "ms": rtt_ms,
                "cert_bytes": cert_len,
                "cert_safe": cert_safe,
                "detail": f"RTT {rtt_ms}ms · 证书 {cert_len}B ({status_desc})",
            }
    except Exception as exc:  # noqa: BLE001
        return {
            "server_name": sni,
            "dest": f"{host}:{port}",
            "ok": False,
            "ms": None,
            "cert_bytes": 0,
            "cert_safe": False,
            "detail": f"连接失败: {exc}",
        }
    finally:
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()


def candidate_reality_targets(timeout: float = 3.5) -> list[dict]:
    """探测候选池中全部 Reality 伪装目标并排序 (证书安全 > 可用性 > RTT)。."""
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(len(REALITY_DEST_POOL), 6)) as pool:
        futures = [
            pool.submit(probe_reality_target, c["server_name"], c["dest"], timeout)
            for c in REALITY_DEST_POOL
        ]
        for item, fut in zip(REALITY_DEST_POOL, futures):  # noqa: B905
            try:
                res = fut.result()
                res["tag"] = item.get("tag", "")
                results.append(res)
            except Exception as exc:  # noqa: BLE001, PERF203
                results.append(
                    {
                        "server_name": item["server_name"],
                        "dest": item["dest"],
                        "tag": item.get("tag", ""),
                        "ok": False,
                        "ms": None,
                        "cert_bytes": 0,
                        "cert_safe": False,
                        "detail": f"探测异常: {exc}",
                    },
                )

    def _rank(r: dict) -> tuple[int, int, float]:
        safe_score = 0 if r.get("cert_safe") else 1
        ok_score = 0 if r.get("ok") else 1
        ms = float(r.get("ms") or 99999.0)
        return (safe_score, ok_score, ms)

    results.sort(key=_rank)
    return results


# ---------------------------------------------------------------- AI / 流媒体解锁与出口纯净度探针

_UNLOCK_CACHE: dict = {"data": None, "at": 0.0}
_UNLOCK_LOCK = threading.Lock()


SERVICE_ENDPOINTS = (
    ("OpenAI API", "ai", "https://api.openai.com/v1/models"),
    ("Claude API", "ai", "https://api.anthropic.com"),
    ("Google Gemini API", "ai", "https://generativelanguage.googleapis.com"),
    ("Netflix", "media", "https://www.netflix.com/title/70143836"),
    ("YouTube Premium", "media", "https://www.youtube.com/premium"),
    ("Google 服务", "web", "https://www.google.com/ncr"),
)


def _endpoint_evidence(name: str, category: str, target: str, timeout: float) -> dict:
    result = {"name": name, "category": category, "target": target,
              "location": "server-direct", "status": "unknown", "ok": None,
              "http_status": None, "checked_at": int(time.time())}
    try:
        req = urllib.request.Request(target, headers={"User-Agent": "ZeroProxy-Probe/2.0"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
            code = response.getcode()
            result["final_url"] = response.geturl()
    except urllib.error.HTTPError as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001
        result["detail"] = f"未取得 HTTP 响应 ({exc.__class__.__name__})；请检查 DNS、TLS 或网络连接"  # noqa: RUF001
        return result
    result["http_status"] = code
    if 200 <= code < 400:  # noqa: PLR2004
        result.update(status="reachable", ok=True, detail=f"HTTP {code}：端点可达；不证明账号可用、播放权限或完整服务解锁")  # noqa: RUF001
    elif code == 401:  # noqa: PLR2004
        result.update(status="auth_required", ok=None, detail="HTTP 401：端点要求身份验证；未验证实际服务使用")  # noqa: RUF001
    elif code == 403:  # noqa: PLR2004
        result.update(status="restricted", ok=False, detail="HTTP 403：访问被拒绝，可能涉及地区、权限或站点防护；不能单凭状态码确定原因")  # noqa: RUF001
    elif code == 429:  # noqa: PLR2004
        result.update(status="rate_limited", ok=None, detail="HTTP 429：请求受到限流，稍后重试")  # noqa: RUF001
    elif code >= 500:  # noqa: PLR2004
        result.update(status="error", ok=None, detail=f"HTTP {code}：目标服务错误，稍后重试")  # noqa: RUF001
    else:
        result.update(status="unknown", ok=None, detail=f"HTTP {code}：已收到响应，但不足以判断服务可用性")  # noqa: RUF001
    return result


def unlock_probe(timeout: float = 4.0, force: bool = False) -> dict:  # noqa: FBT001, FBT002
    """Direct server HTTP evidence; never a claim about a device's selected route."""
    now = time.time()
    simulated = not public_ip_enabled()
    with _UNLOCK_LOCK:
        cached = _UNLOCK_CACHE["data"]
        if not force and cached and cached.get("simulated") == simulated and now - _UNLOCK_CACHE["at"] < 60:  # noqa: PLR2004
            return dict(cached)
    if simulated:
        items = [{"name": name, "category": category, "target": target,
                  "location": "server-direct", "status": "unknown", "ok": None,
                  "http_status": None, "checked_at": int(now),
                  "detail": "本地离线模式未执行网络检查"}
                 for name, category, target in SERVICE_ENDPOINTS]
    else:
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
        with ThreadPoolExecutor(max_workers=6) as pool:
            items = list(pool.map(lambda entry: _endpoint_evidence(entry[0], entry[1], entry[2], timeout), SERVICE_ENDPOINTS))
    count = sum(item["status"] == "reachable" for item in items)
    res = {"checked_at": int(now), "ip": "未知" if simulated else public_ip().get("ip") or "未知",
           "items": items, "location": "server-direct", "simulated": simulated,
           "summary": "本地离线模式：未执行网络检查" if simulated else f"{count}/{len(items)} 个端点可达；仅服务器直连证据，不代表客户端路线或服务解锁"}  # noqa: RUF001
    with _UNLOCK_LOCK:
        _UNLOCK_CACHE.update(data=res, at=time.time())
    return res
