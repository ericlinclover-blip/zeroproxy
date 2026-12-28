"""Hysteria 2 配置生成器 (技术文档 §4 / 附录 C)。. # noqa: CPY001, EXE002.

- 证书: 自签名 (客户端通过 sni + insecure 校验), 首次部署生成, 无需公网 CA。
- 端口跳跃 (附录 C 方案 B): 启用时 listen 为逗号分隔的多端口字符串
  (`0.0.0.0:30001,31001,32001`), 仅 Linux 支持多端口监听 (目标部署系统)。
- 伪装 (masquerade): 非代理流量反代到一个真实网站 (upstream 字段
  `masquerade.proxy.url` / `rewriteHost`, 见 hysteria `app/cmd/server.go`),
  这样探测者用浏览器直接访问 UDP 端口看到的是正常站点。
- 节点关闭时监听收敛到 127.0.0.1, 安全且可平滑重启。.
.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets

import yaml

from . import config, device_credentials
from .config import paths

#: `listen` 的合法形态: `[地址]:端口[,端口...]` (端口跳跃是逗号分隔的多端口)。
_LISTEN_RE = re.compile(r"^(?:\[[0-9a-fA-F:.]+\]|[0-9A-Za-z.\-]*):(\d{1,5}(?:,\d{1,5})*)$")

BBR_PROFILES = ("standard", "conservative", "aggressive")
CONGESTION_MODES = ("negotiated", *BBR_PROFILES)

#: Hysteria 2 QUIC 流控窗口 (官方建议单流:连接窗口接近 2:5, 兼顾跨洋高 BDP 满速与防内存膨胀)
QUIC_DEFAULTS = {
    "initStreamReceiveWindow": 8388608,     # 8 MB
    "maxStreamReceiveWindow": 26843545,     # ~25.6 MB
    "initConnReceiveWindow": 20971520,      # 20 MB
    "maxConnReceiveWindow": 67108864,       # 64 MB
    "maxIdleTimeout": "30s",
    "udpIdleTimeout": "60s",
    "maxIncomingStreams": 1024,
    "disablePathMTUDiscovery": False,
}


def uses_panel_cert(state: dict) -> bool:
    """当面板已具备真实 Let's Encrypt 证书且文件就位时, Hysteria 2 优先复用真证书 (客户端零 MITM)。."""
    cert = state.get("cert") or {}
    if cert.get("type") != "letsencrypt":
        return False
    cert_file = str(cert.get("cert_file") or "")
    key_file = str(cert.get("key_file") or "")
    return bool(cert_file and key_file and os.path.exists(cert_file) and os.path.exists(key_file))  # noqa: PTH110


def cert_paths(state: dict) -> tuple[str, str]:
    """返回 Hysteria 2 实际使用的 (cert_path, key_path)。."""
    if uses_panel_cert(state):
        cert = state["cert"]
        return str(cert["cert_file"]), str(cert["key_file"])
    p = paths()
    return p["hysteria_cert"], p["hysteria_key"]


def self_signed_cert_pin(state: dict) -> str:
    """使用自签证书时返回其 DER SHA-256 指纹 (供客户端 pinSHA256 固定防 MITM); 使用 LE 证书或读不到返回空串。."""
    if uses_panel_cert(state):
        return ""
    cert_file, _ = cert_paths(state)
    if not os.path.exists(cert_file):  # noqa: PTH110
        return ""
    try:
        from cryptography import x509  # noqa: PLC0415
        from cryptography.hazmat.primitives.serialization import Encoding  # noqa: PLC0415

        with open(cert_file, "rb") as fh:  # noqa: PTH123
            parsed = x509.load_pem_x509_certificate(fh.read())
        return hashlib.sha256(parsed.public_bytes(encoding=Encoding.DER)).hexdigest()
    except Exception:  # noqa: BLE001
        return ""


def obfs_config(state: dict) -> dict | None:
    """开启 Salamander 混淆时返回标准 obfs 配置, 否则返回 None。."""
    obfs = state.get("hysteria_obfs")
    if not isinstance(obfs, dict) or not obfs.get("enabled"):
        return None
    password = str(obfs.get("password") or "").strip()
    if not password:
        return None
    return {"type": "salamander", "salamander": {"password": password}}


def congestion_error(mode: str, version: str | None = None) -> str:
    """congestion_error。."""
    if mode not in CONGESTION_MODES:
        return "不支持的 Hysteria 2 拥塞控制模式"
    if mode == "negotiated" or version is None:
        return ""
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:$|[+\s])", version)
    if not match or tuple(map(int, match.groups())) < (2, 8, 0):
        return "BBR 档位要求 Hysteria 2.8.0 或更新的稳定内核，请先在程序更新中升级内核"  # noqa: RUF001
    return ""


_TEMPLATE = """\
# 由 ZeroProxy 面板自动生成 — 修改请通过面板
# Hysteria 2 (QUIC/UDP)
# 端口跳跃: listen 为逗号分隔端口集合 (当前 hysteria 版本要求字符串)
listen: @LISTEN@
tls:
  cert: @CERT@
  key: @KEY@
auth:
  type: password
  password: "@PASSWORD@"
@MASQUERADE@bandwidth:
  down: 1 gbps
  up: 500 mbps
"""

_MASQUERADE = """\
masquerade:
  type: proxy
  proxy:
    url: @URL@
    rewriteHost: true
"""


def _yaml_str(value: str) -> str:
    """把值渲染成安全的双引号 YAML 标量。."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


#: Hysteria 流量统计 API 的默认端口起点 (只绑回环, 面板本机轮询用)。
HYSTERIA_STATS_PORT_BASE = 39900


def ensure_hysteria_stats(state: dict) -> tuple[int, str]:
    """返回 Hysteria 流量统计 API 的固定端口与 secret, 首次调用时生成并写入 state。.

    面板轮询与服务端必须用同一组值: 生成后随 state.json 落盘 (见
    write_hysteria_config), 之后每次生成都复用 —— 不能每次随机, 否则
    面板按旧端口轮询、hysteria 听新端口, 永远查不到数。
    """
    stats = state.get("hysteria_stats")
    if isinstance(stats, dict):
        port = int(stats.get("port") or 0)
        secret = str(stats.get("secret") or "")
        if port and secret:
            return port, secret
    from . import services  # noqa: PLC0415

    port = HYSTERIA_STATS_PORT_BASE
    while port < HYSTERIA_STATS_PORT_BASE + 100 and not services.port_available(port, "tcp"):
        port += 1
    secret = secrets.token_urlsafe(24)
    state["hysteria_stats"] = {"port": port, "secret": secret}
    return port, secret


def build_hysteria_config(state: dict) -> str:
    """build_hysteria_config。."""
    enabled = state.get("nodes", {}).get("hysteria2", True)
    hopping = state.get("hysteria_hopping", False)

    if enabled and hopping:
        ports = state.get("hysteria_ports") or [state["ports"]["hysteria"]]
    else:
        ports = [state["ports"]["hysteria"]]

    host = "0.0.0.0" if enabled else "127.0.0.1"  # noqa: S104
    listen = f"{host}:{','.join(str(port) for port in ports)}"

    masq = state.get("hysteria_masquerade") or {}
    masq_url = (masq.get("url") or "").strip()
    masquerade = ""
    if enabled and masq.get("enabled", True) and masq_url:
        masquerade = _MASQUERADE.replace("@URL@", _yaml_str(masq_url))

    cert_file, key_file = cert_paths(state)
    conf = _TEMPLATE
    for key, value in {
        "LISTEN": _yaml_str(listen),
        "CERT": cert_file,
        "KEY": key_file,
        "PASSWORD": state["hysteria_password"].replace("\\", "\\\\").replace('"', '\\"'),
        "MASQUERADE": masquerade,
    }.items():
        conf = conf.replace(f"@{key}@", value)
    if device_credentials.active(state):
        auth = yaml.safe_dump({"auth": {"type": "command", "command": os.path.join(paths()["hysteria_dir"], "auth.py")}}, sort_keys=False)  # noqa: PTH118
        conf = conf.replace('auth:\n  type: password\n  password: "' + state["hysteria_password"].replace("\\", "\\\\").replace('"', '\\"') + '"\n', auth)
    mode = state.get("hysteria_congestion") or "negotiated"
    if mode in BBR_PROFILES:
        conf += yaml.safe_dump({
            "ignoreClientBandwidth": True,
            "congestion": {"type": "bbr", "bbrProfile": mode},
        }, sort_keys=False)
    obfs = obfs_config(state)
    if obfs:
        conf += yaml.safe_dump({"obfs": obfs}, sort_keys=False)
    conf += yaml.safe_dump({"quic": QUIC_DEFAULTS}, sort_keys=False)
    # 默认出口打开时, Hy2 不能再本机直出: 官方客户端常优选到这条节点,
    # 若不改道, 面板上的「默认出口」对自动优选用户等于没开。
    from . import xray_config  # noqa: PLC0415

    if xray_config.default_chain_entry(state) is not None:
        conf += yaml.safe_dump(
            {
                "outbounds": [
                    {
                        "name": "chain-exit",
                        "type": "socks5",
                        "socks5": {"addr": f"127.0.0.1:{xray_config.CHAIN_HY_BRIDGE_PORT}"},
                    },
                ],
            },
            sort_keys=False,
        )
    stats_port, stats_secret = ensure_hysteria_stats(state)
    conf += yaml.safe_dump(
        {"trafficStats": {"listen": f"127.0.0.1:{stats_port}", "secret": stats_secret}},
        sort_keys=False,
    )
    return conf


def validate(config_text: str) -> list[str]:  # noqa: C901, PLR0912, PLR0915
    """校验一份 Hysteria 2 配置, 返回问题列表 (空列表 = 通过)。.

    为什么需要它 (P2-12): 以前 apply 只检查证书文件在不在, 坏 YAML / 缺段会
    顺利写盘 —— systemd 重启后 hysteria2 永远起不来 (Restart 循环), 面板却显示
    "已生成"。这里用 `yaml.safe_load` 真解析一遍, 再逐项核对监听 / 认证 / TLS /
    伪装, 让 apply 在重启前就能判红。对照 Xray 的 `xray -test`、nginx 的 `nginx -t`。

    只做"能不能按结构跑起来"的检查, 不校验业务语义 (伪装站点是否可达等)。.
    .
    """
    try:
        data = yaml.safe_load(config_text)
    except yaml.YAMLError as exc:
        detail = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
        return [f"YAML 解析失败: {detail[:160]}"]
    if not isinstance(data, dict):
        return ["配置不是 YAML 映射 (顶层必须是键值对)"]

    problems: list[str] = []

    listen = data.get("listen")
    if not isinstance(listen, str) or not listen.strip():
        problems.append("缺少 listen (监听地址)")
    else:
        match = _LISTEN_RE.match(listen.strip())
        if not match:
            problems.append(f"listen 格式不合法: {listen}")
        else:
            for port in match.group(1).split(","):
                if not 1 <= int(port) <= 65535:  # noqa: PLR2004
                    problems.append(f"listen 里的端口超出范围: {port}")
                    break

    stats = data.get("trafficStats")
    if stats is not None and (
        not isinstance(stats, dict)
        or not str(stats.get("listen") or "").strip()
        or not str(stats.get("secret") or "").strip()
    ):
        # 「有就必须完整」: listen / secret 缺一个, 面板轮询就永远查不到数。
        problems.append("trafficStats 段不完整 (listen / secret 必填)")

    auth = data.get("auth")
    if not isinstance(auth, dict):
        problems.append("缺少 auth 段")
    else:
        kind = str(auth.get("type") or "")
        if kind == "password":
            if not str(auth.get("password") or "").strip():
                problems.append("auth.password 为空")
        elif kind == "command":
            expected = os.path.join(paths()["hysteria_dir"], "auth.py")  # noqa: PTH118
            if auth.get("command") != expected:
                problems.append("auth.command 必须指向本机设备认证程序")
        else:
            problems.append("auth.type 必须是 password 或 command")

    tls = data.get("tls")
    if not isinstance(tls, dict):
        problems.append("缺少 tls 段")
    else:
        for key in ("cert", "key"):
            if not str(tls.get(key) or "").strip():
                problems.append(f"tls.{key} 为空")  # noqa: PERF401

    # masquerade 是可选功能 (节点停用 / 没配伪装站点时不生成该段), 有就必须完整
    masq = data.get("masquerade")
    if masq is not None:
        if not isinstance(masq, dict):
            problems.append("masquerade 必须是键值对")
        else:
            proxy = masq.get("proxy")
            if not isinstance(proxy, dict):
                problems.append("masquerade.proxy 缺失")
            elif not str(proxy.get("url") or "").strip():
                problems.append("masquerade.proxy.url 为空")
    congestion = data.get("congestion")
    if congestion is not None and (
        not isinstance(congestion, dict) or congestion.get("type") != "bbr"
        or congestion.get("bbrProfile") not in BBR_PROFILES
        or data.get("ignoreClientBandwidth") is not True
    ):
        problems.append("Hysteria 2 BBR 档位配置不完整")
    obfs = data.get("obfs")
    if obfs is not None:  # noqa: SIM102
        if (
            not isinstance(obfs, dict)
            or obfs.get("type") != "salamander"
            or not isinstance(obfs.get("salamander"), dict)
            or not str(obfs["salamander"].get("password") or "").strip()
        ):
            problems.append("Hysteria 2 Salamander 混淆配置不完整")
    quic = data.get("quic")
    if quic is not None and not isinstance(quic, dict):
        problems.append("quic 段必须是键值对")
    outbounds = data.get("outbounds")
    if outbounds is not None:
        if not isinstance(outbounds, list) or not outbounds:
            problems.append("outbounds 必须是非空列表")
        else:
            first = outbounds[0] if isinstance(outbounds[0], dict) else {}
            raw_socks = first.get("socks5")
            socks = raw_socks if isinstance(raw_socks, dict) else {}
            if first.get("type") != "socks5" or not str(socks.get("addr") or "").startswith("127.0.0.1:"):
                problems.append("默认出口改道要求第一条 outbound 为本机 SOCKS5")
    return problems


def write_hysteria_config(state: dict) -> None:
    """原子落盘 Hysteria 2 配置 (写一半的 YAML 会让 hysteria2 起不来)。."""
    p = paths()
    os.makedirs(p["hysteria_dir"], exist_ok=True)  # noqa: PTH103
    device_credentials.write_hysteria_auth(state)
    config.atomic_write_text(p["hysteria_config"], build_hysteria_config(state), mode=0o600)
    # build 可能刚生成了 trafficStats 端口/secret —— 必须与配置文件同落盘,
    # 否则面板重启后 state 里没有它, 轮询端口对不上配置里的监听端口。
    config.save_state(state)
