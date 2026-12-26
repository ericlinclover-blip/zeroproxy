"""WireGuard 入站 — 原生 UDP 节点，给官方 WireGuard 客户端直接连接。. # noqa: CPY001, RUF002.

WireGuard 不是能挂到 Xray 入站上的代理协议，而是 UDP + 内核接口；官方客户端要的是
标准 `.conf` / 二维码，不是 vless:// 链接。因此这里走「每台设备一份配置」的原生路径，
与 wg-easy / wg-ui 这类成熟面板一致。

设计要点:
  * 服务端密钥只生成一次并持久化；每个 peer 独立密钥 + 独立 PSK；
  * 地址确定性分配，删除后回收；
  * 配置变更用 `wg syncconf` 增量同步，不 down/up 整条隧道；
  * 防火墙规则独立成脚本，iptables 优先（与 ufw 共存），没有 iptables 时退 nftables；
  * 客户端配置、二维码、一次性链接、过期时间、握手/流量都从同一份 state 派生。.
.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import hmac
import ipaddress
import os
import re
import secrets
import shutil
import threading
import time
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from . import config, services
from .config import paths

INTERFACE = "wg0"
SERVICE = "zeroproxy-wg"
SERVICE_USERSPACE = "zeroproxy-wg-userspace"

DEFAULT_PORT = 51820
DEFAULT_SUBNET = "10.66.66.0/24"
DEFAULT_IPV6_SUBNET = "fd66:66:66::/64"
DEFAULT_MTU = 1420
DEFAULT_DNS = "1.1.1.1, 8.8.8.8"
DEFAULT_KEEPALIVE = 25
DEFAULT_ALLOWED_IPS = "0.0.0.0/0"

MAX_PEERS = 128
ONE_TIME_TTL = 10 * 60
MAX_ONE_TIME = 32

_NAME_RE = re.compile(r"[\x00-\x1f\x7f]")
#: WireGuard 32 字节 Base64 密钥正则 (44 字符标准编码, 无空白与控制字符)
_WG_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")
_CONF_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def validate_wg_key(value: Any, label: str = "WireGuard 密钥") -> str:  # noqa: ANN401
    """严格校验 32 字节标准 Base64 WireGuard 密钥 (拒绝空白/换行/控制字符)。."""
    if not isinstance(value, str):
        msg = f"{label}不是字符串"
        raise ValueError(msg)  # noqa: TRY004
    if _CONF_CTRL_RE.search(value) or value != value.strip() or not _WG_KEY_RE.fullmatch(value):
        msg = f"{label}格式非法 (须为标准 32 字节 Base64 密钥且不含换行或空白)"
        raise ValueError(msg)
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (ValueError, TypeError) as exc:
        msg = f"{label} Base64 校验失败"
        raise ValueError(msg) from exc
    if len(raw) != 32:  # noqa: PLR2004
        msg = f"{label}解码长度须为 32 字节"
        raise ValueError(msg)
    return value


def _sanitize_conf_comment(text: Any) -> str:  # noqa: ANN401
    """清理 wg0.conf 注释行文本, 彻底剔除换行与所有控制字符防 INI 段落注入。."""
    cleaned = _CONF_CTRL_RE.sub(" ", str(text or ""))
    return " ".join(cleaned.split())[:64] or "peer"


def _validate_conf_line_value(label: str, value: str) -> str:
    """确保写入 wg0.conf 的任意字段值严格单行且无控制字符。."""
    if not isinstance(value, str) or _CONF_CTRL_RE.search(value):
        msg = f"WireGuard 配置项 {label} 含非法控制字符或换行"
        raise ValueError(msg)
    return value


def validate_state(state: dict) -> str:  # noqa: C901, PLR0911, PLR0912, PLR0915
    """校验 state['wireguard'] 全量字段 (供备份恢复等外部输入入口调用)。返回错误说明或空串。."""
    wg = state.get("wireguard")
    if wg is None:
        return ""
    if not isinstance(wg, dict):
        return "备份里的 wireguard 不合法 (应为对象)"
    try:
        port = int(wg.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        return "备份里的 wireguard.port 不是整数"
    if not 1 <= port <= 65535:  # noqa: PLR2004
        return f"备份里的 wireguard.port={port} 超出范围 (1-65535)"
    try:
        mtu = int(wg.get("mtu") or DEFAULT_MTU)
    except (TypeError, ValueError):
        return "备份里的 wireguard.mtu 不是整数"
    if not 576 <= mtu <= 65535:  # noqa: PLR2004
        return f"备份里的 wireguard.mtu={mtu} 超出范围 (576-65535)"
    for field_name, v6 in (("subnet", False), ("ipv6_subnet", True)):
        raw_net = wg.get(field_name)
        if not raw_net:
            continue
        if not isinstance(raw_net, str) or _CONF_CTRL_RE.search(raw_net):
            return f"备份里的 wireguard.{field_name} 含非法字符"
        try:
            net = ipaddress.ip_network(raw_net.strip(), strict=False)
        except ValueError:
            return f"备份里的 wireguard.{field_name} 不是合法网段"
        if (net.version == 6) != v6:  # noqa: PLR2004
            return f"备份里的 wireguard.{field_name} 地址族不匹配"
    dns = wg.get("dns")
    if dns is not None and dns != "":
        if not isinstance(dns, str) or _CONF_CTRL_RE.search(dns):
            return "备份里的 wireguard.dns 含非法字符"
        for item in (part.strip() for part in dns.split(",") if part.strip()):
            try:
                ipaddress.ip_address(item)
            except ValueError:  # noqa: PERF203
                return f"备份里的 wireguard.dns 含非法地址: {item[:40]!r}"
    for key_field in ("server_private_key", "server_public_key"):
        val = wg.get(key_field)
        if val or wg.get("enabled"):
            if not val:
                return f"备份里启用了 wireguard 但缺少 {key_field}"
            try:
                validate_wg_key(val, f"wireguard.{key_field}")
            except ValueError as exc:
                return f"备份里的 {exc}"
    peer_list = wg.get("peers")
    if peer_list is not None:
        if not isinstance(peer_list, list):
            return "备份里的 wireguard.peers 应为列表"
        for idx, peer in enumerate(peer_list):
            if not isinstance(peer, dict):
                return f"备份里的 wireguard.peers[{idx}] 应为对象"
            for text_key in ("id", "name"):
                raw_text = peer.get(text_key)
                if raw_text is not None and (not isinstance(raw_text, str) or _CONF_CTRL_RE.search(raw_text)):
                    return f"备份里的 wireguard.peers[{idx}].{text_key} 含换行或控制字符"
            pub = peer.get("public_key")
            if pub or peer.get("enabled", True):
                try:
                    validate_wg_key(pub, f"wireguard.peers[{idx}].public_key")
                except ValueError as exc:
                    return f"备份里的 {exc}"
            psk = peer.get("preshared_key")
            if psk:
                try:
                    validate_wg_key(psk, f"wireguard.peers[{idx}].preshared_key")
                except ValueError as exc:
                    return f"备份里的 {exc}"
            addr4 = peer.get("address")
            if addr4:
                if not isinstance(addr4, str) or _CONF_CTRL_RE.search(addr4):
                    return f"备份里的 wireguard.peers[{idx}].address 含非法字符"
                try:
                    ipaddress.IPv4Address(addr4.split("/", 1)[0].strip())
                except ValueError:
                    return f"备份里的 wireguard.peers[{idx}].address 非法"
            addr6 = peer.get("address6")
            if addr6:
                if not isinstance(addr6, str) or _CONF_CTRL_RE.search(addr6):
                    return f"备份里的 wireguard.peers[{idx}].address6 含非法字符"
                try:
                    ipaddress.IPv6Address(addr6.split("/", 1)[0].strip())
                except ValueError:
                    return f"备份里的 wireguard.peers[{idx}].address6 非法"
            allowed = peer.get("allowed_ips")
            if allowed:
                if not isinstance(allowed, str) or _CONF_CTRL_RE.search(allowed):
                    return f"备份里的 wireguard.peers[{idx}].allowed_ips 含非法字符"
                for cidr in (c.strip() for c in allowed.split(",") if c.strip()):
                    try:
                        ipaddress.ip_network(cidr, strict=False)
                    except ValueError:  # noqa: PERF203
                        return f"备份里的 wireguard.peers[{idx}].allowed_ips 含非法网段"
    return ""

_OPERATION_LOCK = threading.RLock()
_OPERATION_DEPTH = threading.local()


class OperationBusy(RuntimeError):  # noqa: N818
    """另一个线程或进程正在改变 WireGuard 配置。."""


@contextlib.contextmanager
def operation() -> Any:  # noqa: ANN401
    """串行化完整的读改写/同步事务，不占用全局状态锁。.

    非阻塞获取，允许已持 config 锁的 CLI/apply 安全失败，避免反向锁序死锁。
    flock 覆盖面板外的 apply 进程；同线程嵌套复用外层描述符。 # noqa: RUF002.
    .
    """
    if not _OPERATION_LOCK.acquire(blocking=False):
        msg = "WireGuard 配置正在应用，请稍后重试"  # noqa: RUF001
        raise OperationBusy(msg)
    fd = None
    depth = getattr(_OPERATION_DEPTH, "value", 0)
    try:
        if not depth:
            os.makedirs(paths()["data_dir"], exist_ok=True)  # noqa: PTH103
            fd = os.open(os.path.join(paths()["data_dir"], "wireguard.lock"),  # noqa: PTH118
                         os.O_CREAT | os.O_RDWR, 0o600)
            if config.fcntl is not None:
                try:
                    config.fcntl.flock(fd, config.fcntl.LOCK_EX | config.fcntl.LOCK_NB)
                except BlockingIOError:
                    msg = "WireGuard 配置正在应用，请稍后重试"  # noqa: RUF001
                    raise OperationBusy(msg) from None
        _OPERATION_DEPTH.value = depth + 1
        yield
    finally:
        _OPERATION_DEPTH.value = depth
        if fd is not None:
            os.close(fd)
        _OPERATION_LOCK.release()


def _now() -> int:
    return int(time.time())


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _raw_key(value: str, length: int = 32) -> bytes:
    if not isinstance(value, str):
        msg = "密钥不是字符串"
        raise ValueError(msg)  # noqa: TRY004
    text = value.strip()
    if not text:
        msg = "密钥为空"
        raise ValueError(msg)
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except (ValueError, TypeError) as exc:
        msg = "密钥不是合法 base64"
        raise ValueError(msg) from exc
    if len(raw) != length:
        msg = f"密钥长度应为 {length} 字节"
        raise ValueError(msg)
    return raw


def _clamp(raw: bytes) -> bytes:
    key = bytearray(raw[:32])
    key[0] &= 248
    key[31] &= 127
    key[31] |= 64
    return bytes(key)


def new_private_key() -> str:
    """new_private_key。."""
    return _b64(_clamp(os.urandom(32)))


def public_key(private_key: str) -> str:
    """public_key。."""
    raw = _raw_key(private_key)
    pub = X25519PrivateKey.from_private_bytes(raw).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    return _b64(pub)


def new_keypair() -> tuple[str, str]:
    """new_keypair。."""
    private = new_private_key()
    return private, public_key(private)


def new_preshared_key() -> str:
    """new_preshared_key。."""
    return _b64(os.urandom(32))


def key_valid(value: str) -> bool:
    """key_valid。."""
    try:
        _raw_key(value)
        return True  # noqa: TRY300
    except ValueError:
        return False


def clean_name(value: str, fallback: str = "设备") -> str:  # noqa: D301, RUF100
    r"""设备名净化: 去掉控制字符 (含换行) 并限长。.

    设备名会原样写进 `wg0.conf` 的注释行 (`# <名字>`)。名字里带 `\n` 时, 后面那串
    内容就成了**配置文件的一行** —— 落在 `[Interface]` 段里就是 `PostUp = …`, 而
    `wg-quick up` 以 root 执行 PostUp。所以这条净化不是"好看", 是注入边界:
    新增 peer 时已经走了它, 但**改名**那条路以前漏了 (routes.wireguard_peer_update)。.
    .
    """
    name = _NAME_RE.sub("", str(value or "")).strip()
    return (name or fallback)[:40]


_clean_name = clean_name   # 内部旧名, 保持向后兼容


def _new_id() -> str:
    return secrets.token_hex(5)


# ---------------------------------------------------------------- 状态 / 参数

def bucket(state: dict) -> dict:
    """bucket。."""
    wg = state.get("wireguard")
    if not isinstance(wg, dict):
        wg = {}
        state["wireguard"] = wg
    for key, value in config.DEFAULTS["wireguard"].items():
        if key not in wg:
            wg[key] = copy.deepcopy(value)
    if not isinstance(wg.get("peers"), list):
        wg["peers"] = []
    if not isinstance(wg.get("one_time_links"), list):
        wg["one_time_links"] = []
    return wg


def peers(state: dict) -> list[dict]:
    """peers。."""
    return [p for p in bucket(state)["peers"] if isinstance(p, dict)]


def find_peer(state: dict, peer_id: str) -> dict | None:
    """find_peer。."""
    for peer in peers(state):
        if peer.get("id") == peer_id:
            return peer
    return None


def enabled(state: dict) -> bool:  # noqa: D401, RUF100
    """enabled。."""  # noqa: D401
    return bool(bucket(state).get("enabled"))


def validate_port(value: int) -> int:
    """validate_port。."""
    port = int(value)
    if not 1 <= port <= 65535:  # noqa: PLR2004
        msg = "端口必须在 1-65535 之间"
        raise ValueError(msg)
    return port


def validate_subnet(value: str) -> ipaddress.IPv4Network:
    """validate_subnet。."""
    try:
        net = ipaddress.ip_network(str(value).strip(), strict=False)
    except ValueError as exc:
        msg = "网段格式无效 (示例: 10.66.66.0/24)"
        raise ValueError(msg) from exc
    if net.version != 4:  # noqa: PLR2004
        msg = "WireGuard 隧道网段目前只支持 IPv4"
        raise ValueError(msg)
    if not 16 <= net.prefixlen <= 29:  # noqa: PLR2004
        msg = "网段前缀需在 /16 - /29 之间"
        raise ValueError(msg)
    return net


def validate_ipv6_subnet(value: str) -> ipaddress.IPv6Network:
    """validate_ipv6_subnet。."""
    try:
        net = ipaddress.ip_network(str(value).strip(), strict=False)
    except ValueError as exc:
        msg = "IPv6 网段格式无效 (示例: fd66:66:66::/64)"
        raise ValueError(msg) from exc
    if net.version != 6:  # noqa: PLR2004
        msg = "这里需要 IPv6 网段"
        raise ValueError(msg)
    if not 64 <= net.prefixlen <= 120:  # noqa: PLR2004
        msg = "IPv6 网段前缀需在 /64 - /120 之间"
        raise ValueError(msg)
    return net


def validate_mtu(value: int) -> int:
    """validate_mtu。."""
    mtu = int(value)
    if not 1280 <= mtu <= 1500:  # noqa: PLR2004
        msg = "MTU 需在 1280-1500 之间 (WireGuard 默认 1420)"
        raise ValueError(msg)
    return mtu


def validate_keepalive(value: int) -> int:
    """validate_keepalive。."""
    keepalive = int(value)
    if not 0 <= keepalive <= 65535:  # noqa: PLR2004
        msg = "Keepalive 需在 0-65535 秒之间"
        raise ValueError(msg)
    return keepalive


def validate_mode(value: str) -> str:
    """validate_mode。."""
    mode = str(value or "auto").strip().lower()
    if mode not in ("auto", "kernel", "userspace"):
        msg = "运行方式只能是 auto / kernel / userspace"
        raise ValueError(msg)
    return mode


def validate_awg_int(value: Any, name: str, min_val: int, max_val: int) -> int:  # noqa: ANN401
    """validate_awg_int。."""
    try:
        val = int(value)
    except (TypeError, ValueError):
        msg = f"{name} 必须是整数"
        raise ValueError(msg) from None
    if not (min_val <= val <= max_val):
        msg = f"{name} 取值必须在 {min_val} ~ {max_val} 之间"
        raise ValueError(msg)
    return val


def generate_awg_params() -> dict:
    """生成 AmneziaWG 混淆参数 (H1~H4, S1~S2, Jc, Jmin, Jmax)。.

    H1~H4 为互不重复的 32 位正整数 (取值在 100,000 ~ 2,000,000,000);
    S1 为发起包随机填充 (20~80 字节); S2 为响应包随机填充 (40~100 字节);
    Jc 为前置垃圾包数量 (3~6 包); Jmin/Jmax 限制垃圾包尺寸 (40~70 字节)。.
    .
    """
    headers: set[int] = set()
    while len(headers) < 4:  # noqa: PLR2004
        headers.add(secrets.randbelow(2_000_000_000 - 100_000) + 100_000)
    h_list = list(headers)
    return {
        "awg_enabled": True,
        "awg_jc": secrets.randbelow(4) + 3,
        "awg_jmin": 40,
        "awg_jmax": 70,
        "awg_s1": secrets.randbelow(61) + 20,
        "awg_s2": secrets.randbelow(61) + 40,
        "awg_h1": h_list[0],
        "awg_h2": h_list[1],
        "awg_h3": h_list[2],
        "awg_h4": h_list[3],
    }


def ensure_awg_params(state: dict) -> None:
    """确保开启 AmneziaWG 混淆时参数已就绪且合法。."""
    wg = bucket(state)
    if not wg.get("awg_h1") or not wg.get("awg_h2") or not wg.get("awg_h3") or not wg.get("awg_h4"):
        params = generate_awg_params()
        for k, v in params.items():
            if not wg.get(k):
                wg[k] = v
    else:
        wg["awg_jc"] = int(wg.get("awg_jc", 4))
        wg["awg_jmin"] = int(wg.get("awg_jmin", 40))
        wg["awg_jmax"] = int(wg.get("awg_jmax", 70))
        wg["awg_s1"] = int(wg.get("awg_s1", 56))
        wg["awg_s2"] = int(wg.get("awg_s2", 84))
        wg["awg_h1"] = int(wg["awg_h1"])
        wg["awg_h2"] = int(wg["awg_h2"])
        wg["awg_h3"] = int(wg["awg_h3"])
        wg["awg_h4"] = int(wg["awg_h4"])


def normalize_dns(value: str) -> str:
    """normalize_dns。."""
    items = [item.strip() for item in str(value or "").replace(";", ",").split(",")]
    out: list[str] = []
    for item in items:
        if not item:
            continue
        try:
            out.append(str(ipaddress.ip_address(item)))
        except ValueError as exc:
            msg = f"DNS 不是合法 IP: {item}"
            raise ValueError(msg) from exc
    return ", ".join(dict.fromkeys(out))


def normalize_allowed_ips(value: str, ipv6: bool = False) -> str:  # noqa: FBT001, FBT002
    """normalize_allowed_ips。."""
    text = str(value or "").strip()
    if not text:
        text = "0.0.0.0/0, ::/0" if ipv6 else DEFAULT_ALLOWED_IPS
    out: list[str] = []
    for item in text.split(","):
        item = item.strip()  # noqa: PLW2901
        if not item:
            continue
        try:
            out.append(str(ipaddress.ip_network(item, strict=False)))
        except ValueError as exc:
            msg = f"AllowedIPs 不是合法网段: {item}"
            raise ValueError(msg) from exc
    if not out:
        msg = "AllowedIPs 不能为空"
        raise ValueError(msg)
    return ", ".join(dict.fromkeys(out))


def server_addresses(state: dict) -> tuple[str, str]:
    """server_addresses。."""
    wg = bucket(state)
    net = validate_subnet(wg.get("subnet") or DEFAULT_SUBNET)
    v4 = f"{net.network_address + 1}/{net.prefixlen}"
    v6 = ""
    if wg.get("ipv6"):
        net6 = validate_ipv6_subnet(wg.get("ipv6_subnet") or DEFAULT_IPV6_SUBNET)
        v6 = f"{net6.network_address + 1}/{net6.prefixlen}"
    return v4, v6


def endpoint(state: dict) -> tuple[str, int]:
    """endpoint。."""
    wg = bucket(state)
    host = str(wg.get("endpoint") or "").strip()
    if not host:
        host = str(state.get("domain") or "").strip()
    if not host:
        host = str(services.public_ip().get("ip") or "")
    return host.strip("[]"), int(wg.get("port") or DEFAULT_PORT)


def endpoint_text(state: dict) -> str:
    """endpoint_text。."""
    host, port = endpoint(state)
    if not host:
        return ""
    try:
        if ipaddress.ip_address(host).version == 6:  # noqa: PLR2004
            return f"[{host}]:{port}"
    except ValueError:
        pass
    return f"{host}:{port}"


# ---------------------------------------------------------------- 地址池

def _host_iter(net: ipaddress.IPv4Network) -> Any:  # noqa: ANN401
    for offset in range(2, net.num_addresses - 1):
        yield net.network_address + offset


def _host_iter6(net: ipaddress.IPv6Network) -> Any:  # noqa: ANN401
    for offset in range(2, min(net.num_addresses - 1, 4096)):
        yield net.network_address + offset


def allocate_address(state: dict, net: ipaddress.IPv4Network | None = None) -> str:
    """allocate_address。."""
    net = net or validate_subnet(bucket(state).get("subnet") or DEFAULT_SUBNET)
    used = {str(p.get("address") or "") for p in peers(state)}
    for ip in _host_iter(net):
        if str(ip) not in used:
            return str(ip)
    msg = "隧道地址池已满，请换一个更大的网段"  # noqa: RUF001
    raise ValueError(msg)


def allocate_address6(state: dict, net: ipaddress.IPv6Network | None = None) -> str:
    """allocate_address6。."""
    net = net or validate_ipv6_subnet(bucket(state).get("ipv6_subnet") or DEFAULT_IPV6_SUBNET)
    used = {str(p.get("address6") or "") for p in peers(state)}
    for ip in _host_iter6(net):
        if str(ip) not in used:
            return str(ip)
    msg = "IPv6 隧道地址池已满"
    raise ValueError(msg)


def ensure_peer_addresses(state: dict) -> None:
    """ensure_peer_addresses。."""
    wg = bucket(state)
    net = validate_subnet(wg.get("subnet") or DEFAULT_SUBNET)
    net6 = validate_ipv6_subnet(wg.get("ipv6_subnet") or DEFAULT_IPV6_SUBNET)
    in_v4 = {str(ip) for ip in _host_iter(net)}
    in_v6 = {str(ip) for ip in _host_iter6(net6)}
    seen_v4: set[str] = set()
    seen_v6: set[str] = set()
    for peer in peers(state):
        addr = str(peer.get("address") or "")
        if addr not in in_v4 or addr in seen_v4:
            peer["address"] = allocate_address(state, net)
        seen_v4.add(str(peer["address"]))
        if wg.get("ipv6"):
            addr6 = str(peer.get("address6") or "")
            if addr6 not in in_v6 or addr6 in seen_v6:
                peer["address6"] = allocate_address6(state, net6)
            seen_v6.add(str(peer["address6"]))
        else:
            peer["address6"] = ""


# ---------------------------------------------------------------- peer 生命周期

def add_peer(
    state: dict,
    name: str = "",
    allowed_ips: str = "",
    expires_days: int = 0,
    compat: bool = False,  # noqa: FBT001, FBT002
) -> dict:
    """add_peer。."""
    wg = bucket(state)
    if len(peers(state)) >= MAX_PEERS:
        msg = f"客户端数量已达上限 ({MAX_PEERS})"
        raise ValueError(msg)
    private, public = new_keypair()
    net = validate_subnet(wg.get("subnet") or DEFAULT_SUBNET)
    now = _now()
    peer = {
        "id": _new_id(),
        "name": _clean_name(name, f"设备 {len(peers(state)) + 1}"),
        "private_key": private,
        "public_key": public,
        "preshared_key": new_preshared_key(),
        "address": allocate_address(state, net),
        "address6": "",
        "allowed_ips": normalize_allowed_ips(allowed_ips, bool(wg.get("ipv6"))),
        "enabled": True,
        # GL.iNet 等路由器固件对 PresharedKey / MTU / 多 DNS 的解析有已知问题。
        # 兼容模式会同时在服务端和客户端省略 PSK, 并生成最保守的字段顺序。
        "compat": bool(compat),
        "created_at": now,
        "expires_at": now + int(expires_days) * 86400 if int(expires_days or 0) > 0 else 0,
        "expired_at": 0,
    }
    if wg.get("ipv6"):
        peer["address6"] = allocate_address6(
            state, validate_ipv6_subnet(wg.get("ipv6_subnet") or DEFAULT_IPV6_SUBNET),
        )
    wg["peers"].append(peer)
    return peer


def remove_peer(state: dict, peer_id: str) -> dict | None:
    """remove_peer。."""
    wg = bucket(state)
    for index, peer in enumerate(list(wg["peers"])):
        if isinstance(peer, dict) and peer.get("id") == peer_id:
            wg["peers"].pop(index)
            wg["one_time_links"] = [
                link for link in wg["one_time_links"]
                if isinstance(link, dict) and link.get("peer_id") != peer_id
            ]
            return peer
    return None


def rotate_peer(state: dict, peer_id: str) -> dict | None:
    """rotate_peer。."""
    peer = find_peer(state, peer_id)
    if peer is None:
        return None
    private, public = new_keypair()
    peer["private_key"] = private
    peer["public_key"] = public
    peer["preshared_key"] = new_preshared_key()
    return peer


def peer_expired(peer: dict, now: int | None = None) -> bool:
    """peer_expired。."""
    expires = int(peer.get("expires_at") or 0)
    return bool(expires and expires <= (now or _now()))


def active_peers(state: dict, now: int | None = None) -> list[dict]:
    """active_peers。."""
    moment = now or _now()
    return [
        p for p in peers(state)
        if p.get("enabled", True) and not peer_expired(p, moment)
    ]


def reap_expired(state: dict, now: int | None = None) -> bool:
    """reap_expired。."""
    moment = now or _now()
    changed = False
    for peer in peers(state):
        if peer.get("enabled", True) and peer_expired(peer, moment):
            peer["enabled"] = False
            peer["expired_at"] = moment
            changed = True
    return changed


# ---------------------------------------------------------------- 配置生成

def _peer_allowed(peer: dict, ipv6: bool) -> str:  # noqa: FBT001
    parts = [f"{peer.get('address')}/32"]
    if ipv6 and peer.get("address6"):
        parts.append(f"{peer['address6']}/128")
    return ", ".join(parts)


def client_config(state: dict, peer: dict, awg: bool | None = None) -> str:  # noqa: FBT001
    """client_config。."""
    wg = bucket(state)
    compat = bool(peer.get("compat"))
    use_awg = client_mode(state, peer, awg)
    # 客户端侧固定用 /32 (/128): GL.iNet 4.9.0 会把 10.x/24 当成 classful /8,
    # 把整个 10.0.0.0/8 路由进隧道 (连上游 DNS/网关一起吞掉), 表现为一直"连接中"。
    # /32 是点对点隧道端点的标准写法, 路由由 AllowedIPs 负责, 不影响全流量/分流。
    address = f"{peer.get('address')}/32"
    if wg.get("ipv6") and peer.get("address6") and not compat:
        address += f", {peer['address6']}/128"
    lines = [
        "[Interface]",
        f"PrivateKey = {peer.get('private_key')}",
        f"Address = {address}",
    ]
    dns = str(wg.get("dns") or "").strip()
    if dns:
        # GL.iNet 的部分固件只接受单个 DNS；兼容模式只写第一个。  # noqa: RUF003
        lines.append(f"DNS = {dns.split(',')[0].strip() if compat else dns}")
    if not compat:
        lines.append(f"MTU = {int(wg.get('mtu') or DEFAULT_MTU)}")
    if use_awg:
        lines += [
            f"Jc = {int(wg.get('awg_jc', 4))}",
            f"Jmin = {int(wg.get('awg_jmin', 40))}",
            f"Jmax = {int(wg.get('awg_jmax', 70))}",
            f"S1 = {int(wg.get('awg_s1', 56))}",
            f"S2 = {int(wg.get('awg_s2', 84))}",
            f"H1 = {int(wg.get('awg_h1') or 1)}",
            f"H2 = {int(wg.get('awg_h2') or 2)}",
            f"H3 = {int(wg.get('awg_h3') or 3)}",
            f"H4 = {int(wg.get('awg_h4') or 4)}",
        ]
    allowed = str(peer.get("allowed_ips") or DEFAULT_ALLOWED_IPS)
    if compat:
        allowed = ", ".join(
            part.strip() for part in allowed.split(",")
            if part.strip() and ":" not in part
        ) or DEFAULT_ALLOWED_IPS
        # 尽量贴近 GL.iNet 自己导出的字段顺序，减少固件解析差异。  # noqa: RUF003
        lines += [
            "",
            "[Peer]",
            f"AllowedIPs = {allowed}",
            f"Endpoint = {endpoint_text(state)}",
            f"PersistentKeepalive = {int(wg.get('keepalive') or 0)}",
            f"PublicKey = {wg.get('server_public_key')}",
        ]
    else:
        lines += [
            "",
            "[Peer]",
            f"PublicKey = {wg.get('server_public_key')}",
            f"Endpoint = {endpoint_text(state)}",
            f"AllowedIPs = {allowed}",
        ]
        if peer.get("preshared_key"):
            lines.append(f"PresharedKey = {peer['preshared_key']}")
        lines.append(f"PersistentKeepalive = {int(wg.get('keepalive') or 0)}")
    lines.append("")
    return "\n".join(lines)


def client_mode(state: dict, peer: dict, awg: bool | None = None) -> bool:  # noqa: FBT001
    """单接口协议由服务端决定，去掉导出字段不能把 AWG 变成标准 WG。."""
    server_awg = bool(bucket(state).get("awg_enabled"))
    if (awg is not None and bool(awg) != server_awg) or (server_awg and peer.get("compat")):
        msg = "客户端协议与服务端不一致：AWG 混淆开启时请使用 AWG 配置；标准 WireGuard/GL.iNet 兼容模式需先关闭服务端混淆"  # noqa: RUF001
        raise ValueError(msg)
    return server_awg


def validate_settings(state: dict) -> None:
    """validate_settings。."""
    wg = bucket(state)
    if not wg.get("awg_enabled"):
        return
    headers = [int(wg.get(f"awg_h{i}") or 0) for i in range(1, 5)]
    if len(set(headers)) != 4 or any(h <= 0 for h in headers):  # noqa: PLR2004
        msg = "AWG 的 H1~H4 必须是互不相同的正整数"
        raise ValueError(msg)
    if int(wg.get("awg_jmin", 40)) > int(wg.get("awg_jmax", 70)):
        msg = "Jmin 不能大于 Jmax"
        raise ValueError(msg)
    if any(p.get("compat") and p.get("enabled", True) and not peer_expired(p) for p in peers(state)):
        msg = "已有启用的标准 WireGuard 兼容设备，请先停用兼容设备或关闭 AWG 混淆"  # noqa: RUF001
        raise ValueError(msg)


def _server_interface(state: dict, runtime: bool = False) -> list[str]:  # noqa: FBT001, FBT002
    wg = bucket(state)
    v4, v6 = server_addresses(state)
    port = int(wg.get("port") or DEFAULT_PORT)
    if not 1 <= port <= 65535:  # noqa: PLR2004
        msg = f"WireGuard 监听端口非法: {port}"
        raise ValueError(msg)
    raw_priv = wg.get("server_private_key")
    priv = (
        validate_wg_key(raw_priv, "server_private_key")
        if (raw_priv or wg.get("enabled"))
        else ""
    )
    lines: list[str] = []
    if not runtime:
        addr_line = f"{v4}" + (f", {v6}" if v6 else "")
        lines.append(f"Address = {_validate_conf_line_value('Address', addr_line)}")
    lines += [
        f"ListenPort = {port}",
        f"PrivateKey = {priv}",
    ]
    if bool(wg.get("awg_enabled")):
        lines += [
            f"Jc = {int(wg.get('awg_jc', 4))}",
            f"Jmin = {int(wg.get('awg_jmin', 40))}",
            f"Jmax = {int(wg.get('awg_jmax', 70))}",
            f"S1 = {int(wg.get('awg_s1', 56))}",
            f"S2 = {int(wg.get('awg_s2', 84))}",
            f"H1 = {int(wg.get('awg_h1') or 1)}",
            f"H2 = {int(wg.get('awg_h2') or 2)}",
            f"H3 = {int(wg.get('awg_h3') or 3)}",
            f"H4 = {int(wg.get('awg_h4') or 4)}",
        ]
    if not runtime:
        mtu = int(wg.get("mtu") or DEFAULT_MTU)
        if not 576 <= mtu <= 65535:  # noqa: PLR2004
            msg = f"WireGuard MTU 非法: {mtu}"
            raise ValueError(msg)
        fw_path = _validate_conf_line_value("wireguard_firewall", paths()["wireguard_firewall"])
        lines.append(f"MTU = {mtu}")
        lines += [
            f'PostUp = "{fw_path}" up',
            f'PostDown = "{fw_path}" down',
        ]
    return lines


def server_config(state: dict, runtime: bool = False) -> str:  # noqa: FBT001, FBT002
    """server_config。."""
    wg = bucket(state)
    ipv6 = bool(wg.get("ipv6"))
    lines = [
        "# 由 ZeroProxy 自动生成 — 改动会在下一次应用时被覆盖",
        "[Interface]",
        *_server_interface(state, runtime=runtime),
    ]
    for peer in active_peers(state):
        safe_comment = _sanitize_conf_comment(peer.get("name") or peer.get("id"))
        pub = validate_wg_key(peer.get("public_key"), "peer.public_key")
        allowed = _validate_conf_line_value("AllowedIPs", _peer_allowed(peer, ipv6))
        lines += [
            "",
            f"# {safe_comment}",
            "[Peer]",
            f"PublicKey = {pub}",
        ]
        if peer.get("preshared_key") and not peer.get("compat"):
            psk = validate_wg_key(peer["preshared_key"], "peer.preshared_key")
            lines.append(f"PresharedKey = {psk}")
        lines.append(f"AllowedIPs = {allowed}")
    lines.append("")
    return "\n".join(lines)


def firewall_script(state: dict) -> str:
    """生成幂等的 NAT / FORWARD 脚本。.

    Debian / Ubuntu 上 iptables 与 ufw 共用同一套 nft 后端；把跳转插在 FORWARD 链
    最前面，可以确保 ufw 的默认 drop 不会把 WireGuard 转发一起挡掉。没有 iptables
    二进制时才退回独立的 nftables 表。.
    .
    """
    wg = bucket(state)
    net = validate_subnet(wg.get("subnet") or DEFAULT_SUBNET)
    ipv6 = bool(wg.get("ipv6"))
    net6 = validate_ipv6_subnet(wg.get("ipv6_subnet") or DEFAULT_IPV6_SUBNET) if ipv6 else None
    v6_up = ""
    v6_down = ""
    v6_nft_up = ""
    if net6 is not None:
        v6_up = f"""
  ip6tables -w 5 -N ZP_WG_FWD6 2>/dev/null || true
  ip6tables -w 5 -F ZP_WG_FWD6
  ip6tables -w 5 -A ZP_WG_FWD6 -i "$IFACE" -o "$IFACE" -j ACCEPT
  ip6tables -w 5 -A ZP_WG_FWD6 -i "$IFACE" -j ACCEPT
  ip6tables -w 5 -A ZP_WG_FWD6 -o "$IFACE" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  ip6tables -w 5 -C FORWARD -j ZP_WG_FWD6 2>/dev/null || ip6tables -w 5 -I FORWARD 1 -j ZP_WG_FWD6
  ip6tables -w 5 -t nat -N ZP_WG_NAT6 2>/dev/null || true
  ip6tables -w 5 -t nat -F ZP_WG_NAT6
  ip6tables -w 5 -t nat -A ZP_WG_NAT6 -s "{net6}" ! -o "$IFACE" -j MASQUERADE
  ip6tables -w 5 -t nat -C POSTROUTING -j ZP_WG_NAT6 2>/dev/null || ip6tables -w 5 -t nat -I POSTROUTING 1 -j ZP_WG_NAT6
"""
        v6_down = """
  ip6tables -w 5 -D FORWARD -j ZP_WG_FWD6 2>/dev/null || true
  ip6tables -w 5 -F ZP_WG_FWD6 2>/dev/null || true
  ip6tables -w 5 -X ZP_WG_FWD6 2>/dev/null || true
  ip6tables -w 5 -t nat -D POSTROUTING -j ZP_WG_NAT6 2>/dev/null || true
  ip6tables -w 5 -t nat -F ZP_WG_NAT6 2>/dev/null || true
  ip6tables -w 5 -t nat -X ZP_WG_NAT6 2>/dev/null || true
"""
        v6_nft_up = (
            '  nft add rule inet zeroproxy_wg postrouting oifname != "$IFACE" '
            f'ip6 saddr "{net6}" masquerade\n'
        )
    return f"""#!/bin/sh
# 由 ZeroProxy 自动生成 — 改动会在下一次应用时被覆盖
# 用法: firewall.sh up|down
set -eu

IFACE="{INTERFACE}"
SUBNET="{net}"

sysctl -qw net.ipv4.ip_forward=1 2>/dev/null || true
{"sysctl -qw net.ipv6.conf.all.forwarding=1 2>/dev/null || true" if ipv6 else ""}

up_iptables() {{
  iptables -w 5 -N ZP_WG_FWD 2>/dev/null || true
  iptables -w 5 -F ZP_WG_FWD
  iptables -w 5 -A ZP_WG_FWD -i "$IFACE" -o "$IFACE" -j ACCEPT
  iptables -w 5 -A ZP_WG_FWD -i "$IFACE" -j ACCEPT
  iptables -w 5 -A ZP_WG_FWD -o "$IFACE" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  iptables -w 5 -C FORWARD -j ZP_WG_FWD 2>/dev/null || iptables -w 5 -I FORWARD 1 -j ZP_WG_FWD
  iptables -w 5 -t nat -N ZP_WG_NAT 2>/dev/null || true
  iptables -w 5 -t nat -F ZP_WG_NAT
  iptables -w 5 -t nat -A ZP_WG_NAT -s "$SUBNET" ! -o "$IFACE" -j MASQUERADE
  iptables -w 5 -t nat -C POSTROUTING -j ZP_WG_NAT 2>/dev/null || iptables -w 5 -t nat -I POSTROUTING 1 -j ZP_WG_NAT
{v6_up}
}}

down_iptables() {{
  iptables -w 5 -D FORWARD -j ZP_WG_FWD 2>/dev/null || true
  iptables -w 5 -F ZP_WG_FWD 2>/dev/null || true
  iptables -w 5 -X ZP_WG_FWD 2>/dev/null || true
  iptables -w 5 -t nat -D POSTROUTING -j ZP_WG_NAT 2>/dev/null || true
  iptables -w 5 -t nat -F ZP_WG_NAT 2>/dev/null || true
  iptables -w 5 -t nat -X ZP_WG_NAT 2>/dev/null || true
{v6_down}
}}

up_nft() {{
  nft list table inet zeroproxy_wg >/dev/null 2>&1 && nft delete table inet zeroproxy_wg || true
  nft add table inet zeroproxy_wg
  nft 'add chain inet zeroproxy_wg forward {{ type filter hook forward priority 0; policy accept; }}'
  nft add rule inet zeroproxy_wg forward iifname "$IFACE" oifname != "$IFACE" accept
  nft add rule inet zeroproxy_wg forward iifname != "$IFACE" oifname "$IFACE" ct state related,established accept
  nft 'add chain inet zeroproxy_wg postrouting {{ type nat hook postrouting priority 100; policy accept; }}'
  nft add rule inet zeroproxy_wg postrouting oifname != "$IFACE" ip saddr "$SUBNET" masquerade
{v6_nft_up}
}}

down_nft() {{
  nft list table inet zeroproxy_wg >/dev/null 2>&1 && nft delete table inet zeroproxy_wg || true
}}

case "${{1:-up}}" in
  up)
    if command -v iptables >/dev/null 2>&1; then
      up_iptables
    elif command -v nft >/dev/null 2>&1; then
      up_nft
    else
      echo "wireguard: 需要 iptables 或 nftables" >&2
      exit 1
    fi
    ;;
  down)
    command -v iptables >/dev/null 2>&1 && down_iptables || true
    command -v nft >/dev/null 2>&1 && down_nft || true
    ;;
  *)
    echo "用法: $0 up|down" >&2
    exit 2
    ;;
esac
"""


def reload_script(state: dict) -> str:
    """reload_script。."""
    wg = bucket(state)
    v4, v6 = server_addresses(state)
    awg = bool(wg.get("awg_enabled"))
    lines = [
        "#!/bin/sh",
        "# 由 ZeroProxy 自动生成 — 用 wg/awg syncconf 增量同步, 不打断在线 peer",
        "set -eu",
    ]
    if awg:
        lines += [
            'command -v awg >/dev/null 2>&1 || { echo "需要 awg 工具" >&2; exit 1; }',
            'WG_CMD="awg"',
            f'$WG_CMD syncconf {INTERFACE} "{paths()["wireguard_runtime"]}"',
        ]
    else:
        lines += [
            f'wg syncconf {INTERFACE} "{paths()["wireguard_runtime"]}"',
        ]
    lines += [
        f'want4="{v4}"',
        f'cur4="$(ip -4 addr show dev {INTERFACE} | awk \'/inet /{{print $2; exit}}\')"',
        'if [ "$cur4" != "$want4" ]; then',
        f"  ip -4 addr flush dev {INTERFACE} scope global || true",
        f'  ip -4 addr add "$want4" dev {INTERFACE}',
        "fi",
    ]
    if v6:
        lines += [
            f'want6="{v6}"',
            f'cur6="$(ip -6 addr show dev {INTERFACE} | awk \'/inet6 /{{print $2; exit}}\')"',
            'if [ "$cur6" != "$want6" ]; then',
            f"  ip -6 addr flush dev {INTERFACE} scope global || true",
            f'  ip -6 addr add "$want6" dev {INTERFACE}',
            "fi",
        ]
    else:
        # F12: IPv6 被禁用时, 清理旧 v6 地址防止残留。
        # 注意这两行必须是 f-string: 以前漏了 f 前缀, 生成出来的脚本里是字面量
        # `{INTERFACE}` 与 `{{print $2; exit}}`。管道末尾是 awk, 退出码仍是 0,
        # 所以脚本"看起来没坏", 但 **"清理旧 v6 地址"从来没生效过**, 而且每次
        # reload 都往 journal 丢一条 `Device "{INTERFACE}" does not exist`。
        lines += [
            f'cur6="$(ip -6 addr show dev {INTERFACE} | awk \'/inet6 /{{print $2; exit}}\')"',
            'if [ -n "$cur6" ]; then',
            f"  ip -6 addr flush dev {INTERFACE} scope global || true",
            "fi",
        ]
    lines += [
        f'ip link set dev {INTERFACE} mtu {int(wg.get("mtu") or DEFAULT_MTU)} up',
        f'"{paths()["wireguard_firewall"]}" up',
        "",
    ]
    return "\n".join(lines)


def start_script(state: dict) -> str:
    """start_script。."""
    wg = bucket(state)
    awg = bool(wg.get("awg_enabled"))
    conf = paths()["wireguard_config"]
    lines = [
        "#!/bin/sh",
        "# 由 ZeroProxy 自动生成 — WireGuard / AmneziaWG 启动脚本",
        "set -eu",
        f'CONF="{conf}"',
    ]
    if awg:
        lines += [
            "if command -v awg-quick >/dev/null 2>&1; then",
            '  exec awg-quick up "$CONF"',
            "fi",
            'echo "AmneziaWG 需要 awg-quick，不能用 wg-quick 代替" >&2',  # noqa: RUF001
            "exit 1",
        ]
    else:
        lines += [
            'exec wg-quick up "$CONF"',
        ]
    lines.append("")
    return "\n".join(lines)


def stop_script(state: dict) -> str:
    """stop_script。."""
    wg = bucket(state)
    awg = bool(wg.get("awg_enabled"))
    conf = paths()["wireguard_config"]
    lines = [
        "#!/bin/sh",
        "# 由 ZeroProxy 自动生成 — WireGuard / AmneziaWG 停止脚本",
        f'CONF="{conf}"',
    ]
    if awg:
        lines += [
            "if command -v awg-quick >/dev/null 2>&1; then",
            '  awg-quick down "$CONF" || true',
            "  exit 0",
            "fi",
        ]
    lines += [
        'wg-quick down "$CONF" || true',
        "",
    ]
    return "\n".join(lines)


def userspace_start_script(state: dict) -> str:
    """userspace_start_script。."""
    wg = bucket(state)
    awg = bool(wg.get("awg_enabled"))
    lines = [
        "#!/bin/sh",
        "# 由 ZeroProxy 自动生成 — 用户态 WireGuard / AmneziaWG 启动",
        "set -eu",
        f'IFACE="{INTERFACE}"',
    ]
    if awg:
        lines += [
            "if command -v amneziawg-go >/dev/null 2>&1; then",
            '  exec amneziawg-go -f "$IFACE"',
            "fi",
            'echo "AmneziaWG 用户态需要 amneziawg-go" >&2',
            "exit 1",
        ]
    else:
        lines += [
            'exec wireguard-go -f "$IFACE"',
        ]
    lines.append("")
    return "\n".join(lines)


def userspace_up_script(state: dict) -> str:
    """wireguard-go / amneziawg-go 的 ExecStartPost: 接口建好后把配置与地址灌进去。."""
    wg = bucket(state)
    v4, v6 = server_addresses(state)
    awg = bool(wg.get("awg_enabled"))
    lines = [
        "#!/bin/sh",
        "# 由 ZeroProxy 自动生成 — 用户态接口初始化",
        "set -eu",
        f'IFACE="{INTERFACE}"',
        "i=0",
        'while [ "$i" -lt 50 ]; do',
        '  ip link show dev "$IFACE" >/dev/null 2>&1 && break',
        "  i=$((i+1))",
        "  sleep 0.1",
        "done",
        ('ip link show dev "$IFACE" >/dev/null 2>&1 || { '
         'echo "用户态守护进程没有建立 wg0" >&2; exit 1; }'),
    ]
    if awg:
        lines += [
            'command -v awg >/dev/null 2>&1 || { echo "需要 awg 工具" >&2; exit 1; }',
            'WG_CMD="awg"',
            f'$WG_CMD setconf "$IFACE" "{paths()["wireguard_runtime"]}"',
        ]
    else:
        lines += [
            f'wg setconf "$IFACE" "{paths()["wireguard_runtime"]}"',
        ]
    lines += [
        f'want4="{v4}"',
        f'cur4="$(ip -4 addr show dev {INTERFACE} | awk \'/inet /{{print $2; exit}}\')"',
        'if [ "$cur4" != "$want4" ]; then',
        f"  ip -4 addr flush dev {INTERFACE} scope global || true",
        f'  ip -4 addr add "$want4" dev {INTERFACE}',
        "fi",
    ]
    if v6:
        lines += [
            f'want6="{v6}"',
            f'cur6="$(ip -6 addr show dev {INTERFACE} | awk \'/inet6 /{{print $2; exit}}\')"',
            'if [ "$cur6" != "$want6" ]; then',
            f"  ip -6 addr flush dev {INTERFACE} scope global || true",
            f'  ip -6 addr add "$want6" dev {INTERFACE}',
            "fi",
        ]
    else:
        # F12: IPv6 被禁用时, 清理旧 v6 地址防止残留
        lines += [
            f'cur6="$(ip -6 addr show dev {INTERFACE} | awk \'/inet6 /{{print $2; exit}}\')"',
            'if [ -n "$cur6" ]; then',
            f"  ip -6 addr flush dev {INTERFACE} scope global || true",
            "fi",
        ]
    lines += [
        f'ip link set dev {INTERFACE} mtu {int(wg.get("mtu") or DEFAULT_MTU)} up',
        f'"{paths()["wireguard_firewall"]}" up',
        "",
    ]
    return "\n".join(lines)


def userspace_down_script(state: dict) -> str:  # noqa: ARG001
    """userspace_down_script。."""
    return "\n".join(
        [
            "#!/bin/sh",
            "# 由 ZeroProxy 自动生成 — wireguard-go / amneziawg-go 停止后的清理",
            f'"{paths()["wireguard_firewall"]}" down || true',
            f"ip link delete dev {INTERFACE} 2>/dev/null || true",
            "",
        ],
    )


def _write(path: str, text: str, mode: int) -> None:
    config.atomic_write_text(path, text, mode=mode)


def _ensure_wireguard_dir() -> None:
    directory = paths()["wireguard_dir"]
    os.makedirs(directory, exist_ok=True)  # noqa: PTH103
    with contextlib.suppress(OSError):
        os.chmod(directory, 0o700)  # noqa: PTH101


def generate(state: dict) -> tuple[bool, str]:
    """generate。."""
    wg = bucket(state)
    if not key_valid(wg.get("server_private_key", "")):
        wg["server_private_key"], wg["server_public_key"] = new_keypair()
    elif not key_valid(wg.get("server_public_key", "")):
        wg["server_public_key"] = public_key(wg["server_private_key"])
    if bool(wg.get("awg_enabled")):
        ensure_awg_params(state)
    try:
        if wg.get("enabled"):
            validate_settings(state)
    except ValueError as exc:
        return False, str(exc)
    ensure_peer_addresses(state)
    _ensure_wireguard_dir()
    _write(paths()["wireguard_config"], server_config(state), 0o600)
    _write(paths()["wireguard_runtime"], server_config(state, runtime=True), 0o600)
    _write(paths()["wireguard_firewall"], firewall_script(state), 0o700)
    _write(paths()["wireguard_reload"], reload_script(state), 0o700)
    _write(paths()["wireguard_start"], start_script(state), 0o700)
    _write(paths()["wireguard_stop"], stop_script(state), 0o700)
    _write(paths()["wireguard_userspace_start"], userspace_start_script(state), 0o700)
    _write(paths()["wireguard_userspace_up"], userspace_up_script(state), 0o700)
    _write(paths()["wireguard_userspace_down"], userspace_down_script(state), 0o700)
    flag_path = paths().get("wireguard_awg_flag")
    if flag_path:
        if bool(wg.get("awg_enabled")):
            _write(flag_path, "1\n", 0o600)
        elif os.path.exists(flag_path):  # noqa: PTH110
            with contextlib.suppress(OSError):
                os.remove(flag_path)  # noqa: PTH107
    active = len(active_peers(state))
    total = len(peers(state))
    awg_desc = " (AmneziaWG 混淆)" if bool(wg.get("awg_enabled")) else ""
    note = f"已生成{awg_desc} · {active}/{total} 个客户端启用 · {endpoint_text(state) or '(尚未确定地址)'}"
    return True, note


# ---------------------------------------------------------------- 运行时

def tools_available() -> bool:
    """tools_available。."""
    return bool(shutil.which("wg") and shutil.which("wg-quick"))


def awg_tools_available() -> bool:
    """awg_tools_available。."""
    return bool(shutil.which("awg") and shutil.which("awg-quick"))


def awg_userspace_available() -> bool:
    """awg_userspace_available。."""
    return bool(shutil.which("amneziawg-go") and os.path.exists("/dev/net/tun"))  # noqa: PTH110


def firewall_tool_available() -> bool:
    """firewall_tool_available。."""
    return bool(shutil.which("iptables") or shutil.which("nft"))


def userspace_available() -> bool:
    """标准 WireGuard 的用户态工具与 TUN 是否可用。."""
    has_daemon = bool(shutil.which("wireguard-go"))
    return bool(has_daemon and os.path.exists("/dev/net/tun"))  # noqa: PTH110


def _apt_install(packages: list[str], timeout: int) -> tuple[bool, str]:
    if not packages:
        return True, ""
    if not shutil.which("apt-get"):
        return False, "本机没有 apt-get, 请手动安装: " + " ".join(packages)
    ok, out = services.run(
        ["apt-get", "install", "-y", *packages],
        timeout=timeout,
        env={"DEBIAN_FRONTEND": "noninteractive"},
    )
    if not ok:
        services.run(
            ["apt-get", "update", "-y"],
            timeout=timeout,
            env={"DEBIAN_FRONTEND": "noninteractive"},
        )
        ok, out = services.run(
            ["apt-get", "install", "-y", *packages],
            timeout=timeout,
            env={"DEBIAN_FRONTEND": "noninteractive"},
        )
    return ok, " ".join(out.split())[:200]


def ensure_tools(timeout: int = 180, state: dict | None = None) -> tuple[bool, str]:
    """ensure_tools。."""
    if not services.is_prod():
        return False, "本地开发环境没有 wg / wg-quick（生产机会自动安装）"  # noqa: RUF001
    need: list[str] = []
    if not shutil.which("ip"):
        need.append("iproute2")
    if not firewall_tool_available():
        need.append("iptables")
    wg = bucket(state) if state else {}
    ready = awg_tools_available if wg.get("awg_enabled") else tools_available
    if not ready():
        need.append("amneziawg-tools" if wg.get("awg_enabled") else "wireguard-tools")
    if need:
        ok, out = _apt_install(need, timeout)
        if not ok or not ready():
            return False, f"WireGuard 工具安装失败: {out}"
    detail = "wireguard-tools 已就绪"
    if awg_tools_available():
        detail += " · amneziawg-tools 已就绪"
    detail += " · wireguard-go 可用" if shutil.which("wireguard-go") else " · wireguard-go 未安装"
    if shutil.which("amneziawg-go"):
        detail += " · amneziawg-go 可用"
    return True, detail


def service_state(name: str = SERVICE) -> str:
    """service_state。."""
    if not services.is_prod():
        return "dry-run"
    if not shutil.which("systemctl"):
        return "unavailable"
    ok, out = services.run(["systemctl", "is-active", name], timeout=10)  # noqa: RUF059
    state = (out or "").strip().splitlines()[0] if out.strip() else "unknown"
    return state or "inactive"


def active_service() -> str:
    """active_service。."""
    for name in (SERVICE, SERVICE_USERSPACE):
        if service_state(name) in ("active", "activating"):
            return name
    return ""


def interface_exists() -> bool:
    """interface_exists。."""
    if not services.is_prod():
        return False
    ok, _ = services.run(["ip", "link", "show", "dev", INTERFACE], timeout=5)
    return ok


def kernel_probe(awg: bool = False) -> tuple[bool, str]:  # noqa: FBT001, FBT002
    """真正建一个临时 WireGuard 接口再删掉 —— 只看 /sys/module 会误判。.

    容器里常见两种情况: 模块根本不存在; 或者宿主机加载了模块, 但容器没有
    NET_ADMIN (`Operation not permitted`)。两者的处理都是改走 wireguard-go。.
    .
    """
    probe = "zpwgprobe0"
    services.run(["ip", "link", "delete", "dev", probe], timeout=5)
    ok, out = services.run(
        ["ip", "link", "add", "dev", probe, "type", "amneziawg" if awg else "wireguard"], timeout=10,
    )
    services.run(["ip", "link", "delete", "dev", probe], timeout=5)
    if ok:
        return True, ""
    lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return False, (lines[-1] if lines else "ip link add 失败")[:200]


def runtime_mode(state: dict) -> tuple[str, str]:  # noqa: C901, PLR0911, PLR0912
    """决定这次用内核还是 wireguard-go。返回 (kernel|userspace|none, 说明)。."""
    wg = bucket(state)
    if wg.get("awg_enabled"):
        pref = validate_mode(wg.get("mode") or "auto")
        if not awg_tools_available():
            return "none", "AmneziaWG 需要 awg / awg-quick，标准 WireGuard 工具不能代替"  # noqa: RUF001
        if pref != "userspace":
            ok, err = kernel_probe(awg=True)
            if ok:
                return "kernel", "AmneziaWG 内核"
            if pref == "kernel":
                return "none", f"AmneziaWG 内核不可用: {err}"
        if awg_userspace_available():
            return "userspace", "AmneziaWG 用户态 (amneziawg-go)"
        return "none", "AmneziaWG 内核不可用或指定用户态，但缺少 amneziawg-go / TUN"  # noqa: RUF001
    try:
        pref = validate_mode(wg.get("mode") or "auto")
    except ValueError:
        pref = "auto"
    if pref == "kernel":
        if not tools_available():
            return "none", "强制内核模式, 但 wg / wg-quick 未安装"
        ok, err = kernel_probe()
        if not ok:
            return "none", f"强制内核模式, 但内核无法创建 WireGuard 接口: {err}"
        return "kernel", ""
    if pref == "userspace":
        if userspace_available():
            return "userspace", "强制用户态 (wireguard-go)"
        return "none", (
            "强制用户态, 但缺少 wireguard-go 或 /dev/net/tun "
            "(容器需要 --device /dev/net/tun 并允许 TUN)"
        )
    if tools_available():
        ok, err = kernel_probe()
        if ok:
            return "kernel", ""
        if userspace_available():
            return "userspace", f"内核不可用 ({err}); 自动改用 wireguard-go"
        return "none", (
            f"内核不支持 WireGuard ({err}); 且没有可用的 wireguard-go / TUN。"
            "这是容器或受限内核最常见的失败原因。"
        )
    return "none", "wg / wg-quick 未安装"


def _interface_public_key(state: dict | None = None) -> str:
    wg = bucket(state) if state else {}
    tool = "awg" if (bool(wg.get("awg_enabled")) and shutil.which("awg")) else "wg"
    if not shutil.which(tool) and shutil.which("wg"):
        tool = "wg"
    ok, out = services.run([tool, "show", INTERFACE, "public-key"], timeout=5)
    return out.strip() if ok else ""


def _runtime_stats(state: dict | None = None) -> dict[str, dict]:
    wg = bucket(state) if state else {}
    tool = "awg" if (bool(wg.get("awg_enabled")) and shutil.which("awg")) else "wg"
    if not shutil.which(tool) and shutil.which("wg"):
        tool = "wg"
    ok, out = services.run([tool, "show", INTERFACE, "dump"], timeout=10)
    if not ok:
        return {}
    stats: dict[str, dict] = {}
    for line in out.splitlines()[1:]:
        fields = line.split("\t")
        if len(fields) < 8:  # noqa: PLR2004
            continue
        public, _psk, endpoint_, allowed, handshake, rx, tx, keepalive = fields[:8]
        try:
            stats[public.strip()] = {
                "endpoint": "" if endpoint_.strip() in ("", "(none)") else endpoint_.strip(),
                "allowed_ips": allowed.strip(),
                "latest_handshake": int(handshake or 0),
                "rx": int(rx or 0),
                "tx": int(tx or 0),
                "keepalive": int(keepalive or 0),
            }
        except ValueError:
            continue
    return stats


def nat_rule_present() -> bool:
    """尽力确认 MASQUERADE 规则在 (iptables 或 nft 任一)。."""
    ok, out = services.run(
        ["iptables", "-w", "5", "-t", "nat", "-S", "ZP_WG_NAT"], timeout=5,
    )
    if ok and "MASQUERADE" in out:
        return True
    ok, out = services.run(["nft", "list", "table", "inet", "zeroproxy_wg"], timeout=5)
    return bool(ok and "masquerade" in out)


def journal_tail(name: str = SERVICE, lines: int = 20) -> str:
    """把 systemd 的"control process exited"换成真正的原因。."""
    if not services.is_prod():
        return ""
    ok, out = services.run(
        ["journalctl", "-u", name, "-n", str(int(lines)), "--no-pager"], timeout=15,
    )
    if not ok:
        return ""
    rows = [" ".join(line.split()) for line in out.splitlines() if line.strip()]
    return " | ".join(rows[-6:])[:600]


def _stop_unit(name: str, timeout: int) -> tuple[bool, str]:
    if service_state(name) not in ("active", "activating", "reloading"):
        return True, ""
    ok, out = services.run(["systemctl", "disable", "--now", name], timeout=timeout)
    return ok, " ".join(out.split())[:200]


def _teardown_interface(state: dict, timeout: int) -> tuple[bool, str]:
    """拆掉 wg0，兼容内核接口与 wireguard-go 的 TUN 接口。."""
    if not interface_exists():
        return True, ""
    existing = _interface_public_key(state)
    if existing and existing != str(bucket(state).get("server_public_key") or ""):
        return False, (
            f"{INTERFACE} 已存在且不是本面板管理的接口, 未做改动 "
            f"(公钥 {existing[:12]}…)"
        )
    quick = "awg-quick" if (bool(bucket(state).get("awg_enabled")) and shutil.which("awg-quick")) else "wg-quick"
    if not shutil.which(quick) and shutil.which("wg-quick"):
        quick = "wg-quick"
    ok, out = services.run(
        [quick, "down", paths()["wireguard_config"]], timeout=timeout,
    )
    if ok and not interface_exists():
        return True, ""
    services.run(["ip", "link", "delete", "dev", INTERFACE], timeout=timeout)
    services.run(["sh", paths()["wireguard_firewall"], "down"], timeout=timeout)
    if interface_exists():
        return False, f"wg0 无法拆除: {' '.join(out.split())[:160]}"
    return True, ""


def sync(state: dict, timeout: int = 90) -> tuple[bool, str]:  # noqa: C901, PLR0911, PLR0912, PLR0915
    """sync。."""
    ok, detail = generate(state)
    if not ok:
        return ok, detail
    wg = bucket(state)
    if not wg.get("enabled"):
        if not services.is_prod():
            return True, detail + " · WireGuard 未启用 (本地开发跳过服务操作)"
        for name in (SERVICE, SERVICE_USERSPACE):
            ok, out = _stop_unit(name, timeout)
            if not ok:
                return False, f"停用 {name} 失败: {out}"
        if interface_exists():
            ok, out = _teardown_interface(state, timeout)
            if not ok:
                return False, out
        wg["active_mode"] = ""
        wg["active_awg"] = False
        return True, "已停用 WireGuard (wg0 已拆除)"
    if not services.is_prod():
        return True, detail + " · 本地开发跳过服务操作"

    try:
        import inspect  # noqa: PLC0415
        sig = inspect.signature(ensure_tools)
        if "state" in sig.parameters or any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values()):
            tools_ok, tools_detail = ensure_tools(max(timeout, 180), state=state)
        else:
            tools_ok, tools_detail = ensure_tools(max(timeout, 180))
    except Exception:  # noqa: BLE001
        tools_ok, tools_detail = ensure_tools(max(timeout, 180))
    if not tools_ok:
        return False, tools_detail

    pref = validate_mode(wg.get("mode") or "auto")
    active_name = active_service()
    mode_detail = ""
    protocol_changed = bool(wg.get("active_awg")) != bool(wg.get("awg_enabled"))
    if pref == "auto" and active_name and interface_exists() and not protocol_changed:
        # 已经在跑就不要每次加 peer 都重新探测内核 (探测会建/删临时接口)
        mode = "kernel" if active_name == SERVICE else "userspace"
    else:
        mode, mode_detail = runtime_mode(state)
        if mode == "none" and pref != "kernel" and not wg.get("awg_enabled") and not shutil.which("wireguard-go"):
            # 只有真的走不通内核时才去装用户态, 不让正常服务器每次同步都碰 apt
            _apt_install(["wireguard-go"], timeout)
            if userspace_available():
                mode, mode_detail = runtime_mode(state)
    if mode == "none":
        return False, mode_detail
    if mode == "userspace" and not wg.get("awg_enabled") and not userspace_available():
        _apt_install(["wireguard-go"], timeout)
        if not userspace_available():
            return False, (
                "用户态 WireGuard 需要 wireguard-go 与 /dev/net/tun; "
                "容器请确认已映射 /dev/net/tun 并允许 TUN"
            )

    unit = SERVICE if mode == "kernel" else SERVICE_USERSPACE
    other = SERVICE_USERSPACE if mode == "kernel" else SERVICE
    if service_state(other) in ("active", "activating", "reloading"):
        ok, out = _stop_unit(other, timeout)
        if not ok:
            return False, f"切换运行方式时停止 {other} 失败: {out}"
        for _ in range(20):
            if not interface_exists():
                break
            time.sleep(0.1)

    active = service_state(unit) in ("active", "activating", "reloading")
    if active and protocol_changed:
        ok, out = _stop_unit(unit, timeout)
        if not ok:
            return False, f"切换 WireGuard/AWG 协议失败: {out}"
        if interface_exists():
            ok, out = _teardown_interface(state, timeout)
            if not ok:
                return False, out
        active = False
    if active and not interface_exists():
        ok, out = services.run(["systemctl", "restart", unit], timeout=timeout)
        action = "重启"
    elif active:
        ok, out = services.run(["systemctl", "reload", unit], timeout=timeout)
        action = "重载"
    else:
        if interface_exists():
            ok, out = _teardown_interface(state, timeout)
            if not ok:
                return False, out
        ok, out = services.run(["systemctl", "start", unit], timeout=timeout)
        action = "启动"
        if ok:
            # 起得来才写开机自启: 配置/内核不支持时不要留下一个每次开机都失败的单元  # noqa: ERA001
            services.run(["systemctl", "enable", unit], timeout=30)
    if not ok:
        tail = journal_tail(unit)
        message = f"{unit} {action}失败: {' '.join(out.split())[:300]}"
        if tail:
            message += f" · 最近日志: {tail}"
        return False, message
    for _ in range(25):
        if interface_exists():
            break
        time.sleep(0.1)
    if not interface_exists():
        tail = journal_tail(unit)
        message = f"{unit} {action}后 wg0 仍未建立"
        if tail:
            message += f" · 最近日志: {tail}"
        return False, message
    wg["active_mode"] = mode
    wg["active_awg"] = bool(wg.get("awg_enabled"))
    suffix = f" · {mode_detail}" if mode_detail else ""
    return True, (
        f"WireGuard {action}成功{suffix} · {len(active_peers(state))} 个客户端 · "
        f"{endpoint_text(state)}"
    )


# ---------------------------------------------------------------- 一次性链接

def _prune_links(state: dict, now: int | None = None) -> None:
    wg = bucket(state)
    moment = now or _now()
    live_ids = {str(p.get("id")) for p in peers(state)}
    links = [
        link for link in wg["one_time_links"]
        if isinstance(link, dict)
        and int(link.get("expires_at") or 0) > moment
        and str(link.get("peer_id")) in live_ids
    ]
    wg["one_time_links"] = links[-MAX_ONE_TIME:]


def one_time_create(state: dict, peer_id: str, ttl: int = ONE_TIME_TTL) -> str | None:
    """one_time_create。."""
    if find_peer(state, peer_id) is None:
        return None
    wg = bucket(state)
    _prune_links(state)
    token = secrets.token_urlsafe(32)
    now = _now()
    wg["one_time_links"].append(
        {
            "token": token,
            "peer_id": peer_id,
            "created_at": now,
            "expires_at": now + max(60, min(int(ttl), 24 * 3600)),
        },
    )
    wg["one_time_links"] = wg["one_time_links"][-MAX_ONE_TIME:]
    return token


def one_time_consume(state: dict, token: str, awg: bool | None = None) -> tuple[dict, str] | None:  # noqa: FBT001
    """one_time_consume。."""
    wg = bucket(state)
    now = _now()
    for index, link in enumerate(list(wg["one_time_links"])):
        if not isinstance(link, dict) or not hmac.compare_digest(
            str(link.get("token") or "").encode("utf-8"), token.encode("utf-8"),
        ):
            continue
        wg["one_time_links"].pop(index)
        if int(link.get("expires_at") or 0) <= now:
            return None
        peer = find_peer(state, str(link.get("peer_id") or ""))
        if peer is None or not peer.get("enabled", True) or peer_expired(peer, now):
            return None
        return peer, client_config(state, peer, awg=awg)
    return None


# ---------------------------------------------------------------- 面板视图 / 诊断

def view(state: dict, now: int | None = None) -> dict:
    """面板用的只读视图 —— 绝不包含任何私钥 / PSK。."""
    wg = bucket(state)
    moment = now or _now()
    prod = services.is_prod()
    is_enabled = bool(wg.get("enabled"))
    stats = _runtime_stats(state) if is_enabled else {}
    host, _port = endpoint(state)
    online_count = 0
    total_rx = 0
    total_tx = 0
    out_peers: list[dict] = []
    for peer in peers(state):
        runtime = stats.get(str(peer.get("public_key") or ""), {})
        handshake = int(runtime.get("latest_handshake") or 0)
        rx = int(runtime.get("rx") or 0)
        tx = int(runtime.get("tx") or 0)
        expired = peer_expired(peer, moment)
        active = bool(peer.get("enabled", True)) and not expired
        online = bool(active and handshake and moment - handshake < 180)  # noqa: PLR2004
        if online:
            online_count += 1
        total_rx += rx
        total_tx += tx
        out_peers.append(
            {
                "id": peer.get("id", ""),
                "name": peer.get("name") or "设备",
                "address": peer.get("address") or "",
                "address6": peer.get("address6") or "",
                "allowed_ips": peer.get("allowed_ips") or DEFAULT_ALLOWED_IPS,
                "enabled": bool(peer.get("enabled", True)),
                "compat": bool(peer.get("compat")),
                "expired": expired,
                "expires_at": int(peer.get("expires_at") or 0),
                "created_at": int(peer.get("created_at") or 0),
                "online": online,
                "latest_handshake": handshake,
                "endpoint": runtime.get("endpoint") or "",
                "rx": rx,
                "tx": tx,
                "public_key": peer.get("public_key") or "",
            },
        )
    tools = awg_tools_available() if wg.get("awg_enabled") else tools_available()
    running = interface_exists() if is_enabled else False
    svc_active: Any = active_service() if is_enabled else ""
    service: str = svc_active or ("inactive" if prod else "dry-run")
    try:
        mode_pref = validate_mode(wg.get("mode") or "auto")
    except ValueError:
        mode_pref = "auto"
    reason = ""
    if wg.get("enabled") and not prod:
        reason = "本地开发环境: 配置已生成, 不启动内核接口"
    elif wg.get("enabled") and not tools:
        reason = "未安装 wireguard-tools / amneziawg-tools（启用时会自动尝试安装）"  # noqa: RUF001
    elif wg.get("enabled") and not running:
        reason = f"服务未运行（{service}）"  # noqa: RUF001
    return {
        "enabled": bool(wg.get("enabled")),
        "mode": mode_pref,
        "active_mode": str(wg.get("active_mode") or ""),
        "userspace_available": awg_userspace_available() if wg.get("awg_enabled") else userspace_available(),
        "port": int(wg.get("port") or DEFAULT_PORT),
        "subnet": str(wg.get("subnet") or DEFAULT_SUBNET),
        "mtu": int(wg.get("mtu") or DEFAULT_MTU),
        "dns": str(wg.get("dns") or ""),
        "keepalive": int(wg.get("keepalive") or 0),
        "ipv6": bool(wg.get("ipv6")),
        "ipv6_subnet": str(wg.get("ipv6_subnet") or DEFAULT_IPV6_SUBNET),
        "endpoint_input": str(wg.get("endpoint") or ""),
        "endpoint_host": host,
        "endpoint": endpoint_text(state),
        "interface": INTERFACE,
        "service": service,
        "running": running,
        "tools": tools,
        "awg": {
            "enabled": bool(wg.get("awg_enabled")),
            "tools_available": awg_tools_available(),
            "userspace_available": awg_userspace_available(),
            "jc": int(wg.get("awg_jc", 4)),
            "jmin": int(wg.get("awg_jmin", 40)),
            "jmax": int(wg.get("awg_jmax", 70)),
            "s1": int(wg.get("awg_s1", 56)),
            "s2": int(wg.get("awg_s2", 84)),
            "h1": int(wg.get("awg_h1") or 0),
            "h2": int(wg.get("awg_h2") or 0),
            "h3": int(wg.get("awg_h3") or 0),
            "h4": int(wg.get("awg_h4") or 0),
        },
        "prod": prod,
        "reason": reason,
        "server_public_key": str(wg.get("server_public_key") or ""),
        "peer_count": len(out_peers),
        "online_count": online_count,
        "enabled_count": sum(1 for p in out_peers if p["enabled"] and not p["expired"]),
        "total_rx": total_rx,
        "total_tx": total_tx,
        "peers": out_peers,
        "one_time_ttl": ONE_TIME_TTL,
        "max_peers": MAX_PEERS,
    }


def diagnose(state: dict) -> tuple[bool, str]:  # noqa: PLR0911
    """diagnose。."""
    wg = bucket(state)
    if not wg.get("enabled"):
        return True, "未启用"
    if not services.is_prod():
        return True, "本地开发环境, 跳过接口检查"
    if not (awg_tools_available() if wg.get("awg_enabled") else tools_available()):
        return False, "未安装 wireguard-tools / amneziawg-tools（wg / awg 不存在）"  # noqa: RUF001
    if not firewall_tool_available():
        return False, "未安装 iptables / nftables, 无法建立 NAT 转发"
    if not interface_exists():
        mode, mode_detail = runtime_mode(state)
        states = (
            f"{SERVICE}={service_state(SERVICE)} / "
            f"{SERVICE_USERSPACE}={service_state(SERVICE_USERSPACE)}"
        )
        if mode == "none":
            return False, mode_detail
        message = f"{INTERFACE} 不存在 — {states}; 可用方式: {mode} {mode_detail}".strip()
        tail = journal_tail(SERVICE_USERSPACE if mode == "userspace" else SERVICE)
        if tail:
            message += f" · 最近日志: {tail}"
        return False, message
    port = int(wg.get("port") or DEFAULT_PORT)
    listening = services.udp_port_listening(port)
    if listening is False:
        return False, f"{INTERFACE} 在, 但 UDP {port} 没有监听"
    if not nat_rule_present():
        return False, (
            f"{INTERFACE} 与 UDP {port} 都在, 但未见 NAT/MASQUERADE 规则 — "
            "客户端会显示已连接却上不了网"
        )
    active = len(active_peers(state))
    mode = str(bucket(state).get("active_mode") or "")
    mode_text = f" · {mode}" if mode else ""
    awg_text = " (AmneziaWG 混淆)" if bool(wg.get("awg_enabled")) else ""
    return True, f"{INTERFACE} 运行中{mode_text}{awg_text} · UDP {port} · {active} 个启用客户端"
