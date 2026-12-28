"""链式代理 (中转 → 落地): 把两台服务器接成一条链的最短路径。. # noqa: CPY001, EXE002.

用户场景: 香港机器做入口 (离用户近、延迟低), 美国机器做落地 (出口 IP 是美国),
客户端只连香港那个节点, 出网走美国。

角色分工
--------
  - **落地端 / 出口**: 面板里点「生成配对码」。本地生成一份**专用凭据** —— 独立 UUID +
    独立端口, 与订阅里那份凭据分开, 可以单独吊销/轮换; 落地成 `chain-exit` 入站
    (VLESS + TCP + Reality + Vision, 复用本机 Reality 密钥与伪装目标), 免证书、抗封锁。
  - **入口端 / 中转**: 粘贴配对码 → 校验 → 起一个临时 Xray 客户端**真的穿过落地端出网**
    并读回落地出口 IP → 一键落地: 本机新增一个入站 (客户端连它) + 一个出站 (连落地端) +
    一条路由规则 (该入站 → 该出站)。订阅里随即多出一个普通节点, 客户端无需任何改动。

为什么把链式做在服务端
----------------------
Clash 的 relay / sing-box 的 detour 都要求客户端支持并手写配置, 手机上尤其难;
服务端链式对客户端来说只是"多了一个节点", 导入订阅即用, 中转链路对客户端完全透明。

配对码
------
`ZPC1~<base64url(payload)>~<sha256 前 6 位>` —— 一行, 可复制可扫码。
那位校验和只用来挡"复制粘贴被截断/串行", **不是签名**; 配对码本身等同于一份节点凭据,
不要公开发出去。面板里有「重新生成」(作废旧的) 与「关闭落地端」。.
.
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid as uuid_mod

from . import services

#: 配对码前缀与分隔符 (base64url 字母表是 A-Za-z0-9-_ , 所以 `~` 不会与之冲突)
CODE_PREFIX = "ZPC1"
CODE_SEP = "~"

#: 落地端默认端口 / 入口端新入站端口的起始值。
#: 8443 Reality / 8444 Trojan / 8445 XHTTP 已被主力节点占用, 从这里往后找空闲端口。
DEFAULT_EXIT_PORT = 8447
ENTRY_PORT_BASE = 8446

#: 探测"落地出口 IP"用的回显服务 (纯 HTTP, 逐个尝试)。
#: 顺序按"从中国大陆直连也能到"排: api.ipify.org 在国内多数网络是黑洞 (真机实测
#: 连上却读不到任何字节), 放最后兜底; 前两个任一可用即可。
IP_ECHO = ("http://ip.3322.net", "http://ifconfig.me/ip", "http://api.ipify.org")

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", re.IGNORECASE)
#: QUIC 内层的 SNI —— 证书是我们自己按这个值签的, 只挡明显不合法的输入
_SNI_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$", re.IGNORECASE)
_HEX_RE = re.compile(r"^[0-9a-f]{0,16}$", re.IGNORECASE)
FLOWS = ("", "xtls-rprx-vision")


class CodeError(ValueError):
    """配对码不合法 (信息直接给用户看)。."""


# ---------------------------------------------------------------- 小工具

def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _checksum(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:6]


def new_id() -> str:
    """链式条目的短 id (同时用作 Xray 入站 tag: `chain-<id>`)。."""
    return uuid_mod.uuid4().hex[:8]


def free_port() -> int:
    """free_port。."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def is_host(value: str) -> bool:
    """落地地址: 域名或 IPv4 都行 (IPv6 未支持, 面板里也没暴露)。."""
    try:
        return isinstance(ipaddress.ip_address(value), ipaddress.IPv4Address)
    except ValueError:
        return bool(_DOMAIN_RE.fullmatch(value))


def local_hosts(state: dict) -> set[str]:
    """本机可能出现在配对码里的地址: 面板域名、回环、缓存的公网 IP。."""
    hosts = {
        str(state.get("domain") or "").strip().lower().rstrip("."),
        "127.0.0.1",
        "localhost",
        "::1",
    }
    try:
        snapshot = services.public_ip()
        ip = str((snapshot or {}).get("ip") or "").strip().lower()
        if ip:
            hosts.add(ip)
    except Exception:  # noqa: BLE001, S110 — 公网 IP 读失败不能挡住配对校验
        pass
    return {h for h in hosts if h}


def points_at_self(state: dict, target: dict) -> bool:
    """配对码是否指向本机自己的端口 (域名 / 公网 IP / DNS 解析到本机三种写法都拦)。."""
    host = str(target.get("host") or "").strip().lower().rstrip(".")
    try:
        port = int(target.get("port") or 0)
    except (TypeError, ValueError):
        return False
    if port not in used_ports(state):
        return False
    mine = local_hosts(state)
    if host in mine:
        return True
    # 域名别名指向本机公网 IP 时也拦住 (跳过纯 IP 字面量, 避免无谓 DNS 查询)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            resolved = {str(ip).strip().lower() for ip in services.resolve_host(host)}
            if resolved & mine:
                return True
        except Exception:  # noqa: BLE001, S110
            pass
    return False


def exit_host_error(state: dict) -> str:
    """本机地址能不能当"落地地址"写进配对码 —— 不能就返回给用户看的原因。.

    配对码里的地址既要是对方能连的, 也要能通过 `parse_code` 的校验: 本机如果是
    IPv6 (面板允许用 IPv6 初始化), 生成出来的码对方一律解析失败, 不如当场说清。.
    .
    """
    host = str(state.get("domain") or "").strip()
    if not host:
        return "本机还没有域名 / IP, 无法生成配对码"
    if not is_host(host):
        return (
            f"本机地址 {host} 不是域名或 IPv4 —— 配对码里放不下 IPv6 地址, "
            "请给落地端一个域名 (或在面板里改用 IPv4 重新初始化)"
        )
    return ""


def node_label(entry: dict) -> str:
    """条目在订阅 / 客户端里的显示名 (没填名称就回退到落地地址)。."""
    return (entry.get("label") or "").strip() or str(entry.get("host") or "")


def unique_label(entries: list[dict], label: str, host: str, keep_id: str = "") -> str:
    """给链式条目挑一个不与其它条目重名的名称。.

    客户端把节点名当代理名 / 出站 tag: 两条链同名时 Clash(mihomo) 会丢掉重复项、
    sing-box 直接报 duplicate tag —— 整个订阅都导不进来。所以重名时自动加序号后缀
    (后缀加在 34 字符以内, 保证截断后仍然唯一)。.
    .
    """
    base = (label or "").strip()[:40]
    mine = base or host
    taken = {node_label(e) for e in entries if e.get("id") != keep_id}
    if mine not in taken:
        return base
    for n in range(2, 100):
        candidate = f"{mine[:34]} ({n})"
        if candidate not in taken:
            return candidate
    return f"{mine[:36]} ({keep_id or 'x'})"[:40]  # pragma: no cover - 兜底


# ---------------------------------------------------------------- 配对码

def make_code(  # noqa: PLR0913
    *,
    host: str,
    port: int,
    uuid: str,
    pbk: str,
    sid: str = "",
    sni: str,
    flow: str = "",
    label: str = "",
    hy_port: int | None = None,
    hy_password: str = "",
    hy_sni: str = "",
    hy_cert_sha256: str = "",
) -> str:
    """把落地端的连接参数打包成一行配对码 (字段名压到 1 个字母, 码更短)。.

    版本 1: 只有 Reality 内层 (老版本生成的码, 新版本照样认);
    版本 2: 落地端同时开了 QUIC (Hysteria 2) 内层 —— Reality 那组参数挪进 `r`,
    QUIC 那组放进 `y`; 入口端可以逐条选走哪一层。
    版本 3: 在版本 2 基础上加入落地端证书 DER SHA-256 (`y.c`), 客户端据此固定
    Hysteria 2 的对端证书。.
    .
    """
    reality = {
        "p": int(port),
        "u": uuid,
        "k": pbk,
        "s": sid or "",
        "f": flow,
    }
    if hy_port and hy_password:
        version = 3 if hy_cert_sha256 else 2
        hy = {"p": int(hy_port), "w": hy_password, "n": hy_sni or sni}
        if hy_cert_sha256:
            hy["c"] = hy_cert_sha256
        payload = {
            "v": version,
            "h": host,
            "n": sni,
            "l": label or "",
            "r": reality,
            "y": hy,
        }
    else:
        payload = {"v": 1, "h": host, "n": sni, "l": label or "", **reality}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return CODE_SEP.join((CODE_PREFIX, _b64e(raw), _checksum(raw)))


def parse_code(text: str) -> dict:  # noqa: C901, PLR0912, PLR0915
    """解析 + 严格校验配对码。出错抛 CodeError (中文说明, 直接给用户看)。.

    返回的字典里 Reality 那组参数是平铺的 (老代码路径不变), QUIC (v2 才有) 的
    参数挂在 `hy_port` / `hy_pw` / `hy_sni` 上: 为空表示落地端没开 QUIC 内层。.
    .
    """
    code = re.sub(r"\s+", "", (text or "").strip())
    if not code:
        msg = "配对码为空: 请到落地服务器面板「链式代理 → 作为落地端」复制配对码"
        raise CodeError(msg)
    parts = code.split(CODE_SEP)
    if len(parts) != 3 or parts[0] != CODE_PREFIX:  # noqa: PLR2004
        msg = "配对码格式不对 (应以 ZPC1~ 开头); 请整段复制, 别只复制一部分"
        raise CodeError(msg)
    payload_b64, checksum = parts[1], parts[2].lower()
    try:
        raw = _b64d(payload_b64)
    except (ValueError, binascii.Error) as exc:
        msg = "配对码内容损坏 (base64 解不开), 请重新复制一次"
        raise CodeError(msg) from exc
    if _checksum(raw) != checksum:
        msg = "配对码校验和不匹配 (复制时被截断或改动了), 请重新复制"
        raise CodeError(msg)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = "配对码内容损坏 (不是合法 JSON), 请重新复制"
        raise CodeError(msg) from exc
    if not isinstance(payload, dict):
        msg = "配对码内容损坏 (不是一份参数), 请重新复制"
        raise CodeError(msg)
    # 恶意/损坏的配对码可以把 `v` 做成 dict/list —— `int()` 会抛 TypeError 直接
    # 冒到路由层变成 500。这里统一收成 CodeError, 面板才有"配对码不合法"的中文提示。
    try:
        version = int(payload.get("v") or 0)
    except (TypeError, ValueError):
        msg = "配对码版本字段不合法 (可能来自更新版本的面板), 请升级本机程序后重试"
        raise CodeError(msg) from None
    if version not in (1, 2, 3):
        msg = "配对码版本不认识 (可能来自更新版本的面板), 请升级本机程序后重试"
        raise CodeError(msg)

    host = str(payload.get("h") or "").strip()
    sni = str(payload.get("n") or "").strip().lower()
    # v1: Reality 参数平铺在顶层; v2/v3: 挪进 `r`, QUIC 参数在 `y`
    reality = payload.get("r") if version in (2, 3) else payload
    if not isinstance(reality, dict):
        msg = "配对码内容损坏 (缺少落地参数), 请重新复制"
        raise CodeError(msg)
    uid = str(reality.get("u") or "").strip().lower()
    pbk = str(reality.get("k") or "").strip()
    sid = str(reality.get("s") or "").strip().lower()
    flow = str(reality.get("f") or "")
    try:
        port = int(reality.get("p") or 0)
    except (TypeError, ValueError):
        msg = "配对码里的端口不合法"
        raise CodeError(msg) from None

    if not is_host(host):
        msg = f"配对码里的落地地址不合法: {host or '(空)'}"
        raise CodeError(msg)
    if not 1 <= port <= 65535:  # noqa: PLR2004
        msg = f"配对码里的端口不合法: {port}"
        raise CodeError(msg)
    if not _UUID_RE.match(uid):
        msg = "配对码里的 UUID 不合法 (需要标准 UUID 格式)"
        raise CodeError(msg)
    # shortId 是十六进制串, 且长度必须是偶数 —— Xray 会 hex 解码, 奇数长度会让
    # **整份配置**构建失败 (不是这一个入站连不上), 所以必须在粘贴时就挡住。
    if not _HEX_RE.match(sid) or len(sid) % 2:
        msg = "配对码里的 shortId 不合法 (应为不超过 16 位、长度为偶数的十六进制)"
        raise CodeError(msg)
    if not _DOMAIN_RE.match(sni):
        msg = f"配对码里的伪装 SNI 不合法: {sni or '(空)'}"
        raise CodeError(msg)
    if flow not in FLOWS:
        msg = f"配对码里的 flow 不支持: {flow or '(空)'}"
        raise CodeError(msg)
    try:
        key = _b64d(pbk)
    except (ValueError, binascii.Error) as exc:
        msg = "配对码里的 Reality 公钥不合法 (base64url 解不开)"
        raise CodeError(msg) from exc
    if len(key) != 32:  # noqa: PLR2004
        msg = "配对码里的 Reality 公钥长度不对 (应为 32 字节 X25519 公钥)"
        raise CodeError(msg)

    target = {
        "host": host,
        "port": port,
        "uuid": uid,
        "pbk": pbk,
        "sid": sid,
        "sni": sni,
        "flow": flow,
        "label": str(payload.get("l") or "").strip()[:40],
        "hy_port": 0,
        "hy_pw": "",
        "hy_sni": "",
        "hy_cert_sha256": "",
    }

    hy = payload.get("y") if version in (2, 3) else None
    if isinstance(hy, dict) and hy:
        hy_pw = str(hy.get("w") or "")
        hy_sni = str(hy.get("n") or sni).strip().lower()
        hy_cert_sha256 = str(hy.get("c") or "").strip().lower()
        try:
            hy_port = int(hy.get("p") or 0)
        except (TypeError, ValueError):
            msg = "配对码里的 QUIC 端口不合法"
            raise CodeError(msg) from None
        if not 1 <= hy_port <= 65535:  # noqa: PLR2004
            msg = f"配对码里的 QUIC 端口不合法: {hy_port}"
            raise CodeError(msg)
        if not hy_pw:
            msg = "配对码里的 QUIC 密码为空, 请重新复制"
            raise CodeError(msg)
        # SNI 会原样写进客户端的 TLS 配置, 这里挡一下明显不合法的值
        if not _SNI_RE.match(hy_sni):
            msg = f"配对码里的 QUIC SNI 不合法: {hy_sni or '(空)'}"
            raise CodeError(msg)
        if version == 3 and not re.fullmatch(r"[0-9a-f]{64}", hy_cert_sha256):  # noqa: PLR2004
            msg = "配对码里的 QUIC 证书指纹不合法 (需要 64 位十六进制 SHA-256)"
            raise CodeError(msg)
        target.update(
            {
                "hy_port": hy_port,
                "hy_pw": hy_pw,
                "hy_sni": hy_sni,
                "hy_cert_sha256": hy_cert_sha256,
            },
        )
    return target


def exit_code(state: dict, grant: dict | None = None) -> str:
    """本机作为落地端时给对方的配对码 (关闭 / 没生成过凭据就返回空串)。.

    传入 `grant` 时为该独立入口授权生成专属配对码 (独立 UUID + 独立 QUIC 密码),
    方便多入口机共享同一落地端时按入口单独吊销/轮换，互不影响。
    QUIC SNI 始终实时取 `chain_quic.exit_sni(state)`，避免换域名或改 Reality SNI 后
    导出陈旧 SNI 导致 TLS 握手失败。.
    """
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if not exit_cfg.get("enabled"):
        return ""
    uid = str((grant or exit_cfg).get("uuid") or "")
    if not uid:
        return ""
    reality = state.get("reality") or {}
    # 开了 QUIC 内层就把那组参数一并写进 v3 配对码。证书读不出来时退回 v1,
    # 不生成看似支持 QUIC、实际却无法固定对端身份的 v2 码。
    hy_pw = str((grant or exit_cfg).get("hy_password") or "")
    hy_requested = bool(exit_cfg.get("hy_enabled")) and bool(hy_pw)
    hy_pin = ""
    hy_sni = ""
    if hy_requested:
        from . import chain_quic  # noqa: PLC0415

        hy_pin = chain_quic.cert_sha256()
        hy_sni = chain_quic.exit_sni(state)
    hy_on = hy_requested and bool(hy_pin)
    label = str(exit_cfg.get("label") or "") or (state.get("domain") or "")
    return make_code(
        host=state.get("domain") or "",
        port=int(exit_cfg.get("port") or DEFAULT_EXIT_PORT),
        uuid=uid,
        pbk=str(reality.get("public_key") or ""),
        sid=str(reality.get("short_id") or ""),
        sni=str(reality.get("server_name") or ""),
        flow="",
        label=label,
        hy_port=int(exit_cfg.get("hy_port") or 0) if hy_on else None,
        hy_password=hy_pw if hy_on else "",
        hy_sni=hy_sni if hy_on else "",
        hy_cert_sha256=hy_pin,
    )


# ---------------------------------------------------------------- 证书固定闭环

def _quic_entries(state: dict) -> list[dict]:
    """State 里所有走 QUIC 内层 (Hysteria 2) 的链式条目。."""
    entries = (state.get("chain") or {}).get("entries") or []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict) and (entry.get("transport") or "reality") == "hysteria2"
    ]


def unpinned_quic_entries(state: dict) -> list[dict]:
    """走 QUIC 内层却没有落地端证书指纹的条目 (旧 v2 配对码的残留, P1-1)。.

    v2.12.12 之前的配对码没有 `y.c`; 用它们落地的条目只有 `insecure: true`,
    hysteria 客户端**完全不校验对端身份** —— 入口↔落地之间能 MITM 的人可以冒充
    落地端拿到 QUIC 密码。新配对码 (v3) 才带指纹, 旧条目只能重新配对修好;
    这里把它们找出来交给「一键诊断」/ apply 明确告警, 而不是继续静默运行。

    返回 `{"id", "label", "host", "port"}`。`port` 是 QUIC 内层的 UDP 端口
    (没有就退回条目本身的端口), 面板上展示"这个地址上的 QUIC 没有身份校验"。.
    .
    """
    out: list[dict] = []
    for entry in _quic_entries(state):
        if str(entry.get("hy_cert_sha256") or "").strip():
            continue
        try:
            port = int(entry.get("hy_port") or entry.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        out.append(
            {
                "id": str(entry.get("id") or ""),
                "label": node_label(entry),
                "host": str(entry.get("host") or ""),
                "port": port,
            },
        )
    return out


def _current_exit_pin(state: dict) -> tuple[str, str]:
    """本机作为落地端时 QUIC 证书的当前指纹: (pin, 读取失败原因)。.

    没开落地端 / 没开内层 QUIC → 空串且无错误 (这台机器没有可比的 pin);
    证书存在但读不出来 → 空串 + 原因 (chain_quic 同时写面板日志)。两者以前都被
    压成空串, 面板分不清"没开 QUIC"和"证书坏了" (P3-2)。.
    .
    """
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if not (exit_cfg.get("enabled") and exit_cfg.get("hy_enabled")):
        return "", ""
    from . import chain_quic  # noqa: PLC0415

    return chain_quic.cert_pin()


def current_exit_pin(state: dict) -> str:
    """本机落地端 QUIC 证书的当前 DER SHA-256 指纹 (P2-7: 展示 / 快照对比用)。.

    没有/读不出来都返回空串; 需要区分原因时用 `_current_exit_pin` (diagnose_items
    就是这么做的)。.
    .
    """
    return _current_exit_pin(state)[0]


def diagnose_items(state: dict) -> list[dict]:
    """链式 QUIC 证书固定的自检项 (routes 把它们拼进 /api/diagnose)。.

    字段与 `routes._diagnose` 的项保持一套: `id` / `ok` / `title` / `detail` /
    `hint` / `fixable`; 额外带一个 `name` 别名 —— 现前端按 `name` 渲染, 两种接线
    方式都不会显示空白标题。

    两项:
      * `chain_quic_pin` —— 旧 v2 配对码落地、没有证书指纹的条目 (P1-1);
      * `chain_quic_pin_mismatch` —— 兼容旧 id，现仅检查本机落地证书可用性。
    只在本机确实用到 QUIC 内层时才产出, 不用这个功能的机器看不到新噪声。.
    .
    """
    items: list[dict] = []

    def add(  # noqa: PLR0913, PLR0917
        item_id: str,
        ok: bool,  # noqa: FBT001
        title: str,
        detail: str,
        hint: str = "",
        fixable: bool = False,  # noqa: FBT001, FBT002
    ) -> None:
        """add。."""
        items.append(
            {
                "id": item_id,
                "name": title,   # 兼容现前端 (c.name) 的渲染
                "title": title,
                "ok": bool(ok),
                "detail": detail,
                "hint": hint,
                "fixable": fixable,
            },
        )

    quic_entries = _quic_entries(state)
    if quic_entries:
        unpinned = unpinned_quic_entries(state)
        if unpinned:
            rows = ", ".join(f"{e['label']} ({e['host']}:{e['port']})" for e in unpinned)
            add(
                "chain_quic_pin",
                False,  # noqa: FBT003
                "链式 QUIC 证书固定",
                f"{len(unpinned)} 条内层 QUIC 链路来自旧配对码, 没有落地端证书指纹: {rows}。"
                "它们以 insecure 方式连接, 不校验对端身份",
                "到落地端重新生成配对码, 删掉这些条目后按新码重新添加 (新码带证书指纹); "
                "暂时不确定的话先停用这些条目, 避免继续无校验运行",
            )
        else:
            add(
                "chain_quic_pin",
                True,  # noqa: FBT003
                "链式 QUIC 证书固定",
                f"{len(quic_entries)} 条内层 QUIC 链路都固定了落地端证书指纹",
            )

    # Local server certificates and remote client pins belong to different peers.
    # A local read failure is actionable; it cannot prove a remote pin mismatch.
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if exit_cfg.get("enabled") and exit_cfg.get("hy_enabled"):
        pin, pin_error = _current_exit_pin(state)
        add(
            "chain_quic_pin_mismatch",  # Retain the existing diagnostic id.
            bool(pin) and not pin_error,
            "本机落地端 QUIC 证书",
            f"本机证书指纹可读 ({pin[:16]}…); 远端证书由各链路握手独立验证"
            if pin and not pin_error else f"本机落地端证书不可用: {pin_error or '尚未生成'}",
            "重新应用配置以检查本机证书；本机证书不能用来判断远端链路的指纹是否匹配",  # noqa: RUF001
        )
    return items


# ---------------------------------------------------------------- 端口分配

def used_ports(state: dict) -> set[int]:
    """本机已经占用的 TCP 端口 (含面板端口与各链式入站)。."""
    from . import config  # noqa: PLC0415

    used: set[int] = set()
    for value in (state.get("ports") or {}).values():
        try:
            used.add(int(value))
        except (TypeError, ValueError):  # noqa: PERF203
            continue
    chain = state.get("chain") or {}
    exit_cfg = chain.get("exit") or {}
    if exit_cfg.get("port"):
        used.add(int(exit_cfg["port"]))
    # QUIC 关掉时不再预留 hy_port, 多落地时把 8448 还给入口入站用。
    if exit_cfg.get("hy_enabled") and exit_cfg.get("hy_port"):
        used.add(int(exit_cfg["hy_port"]))
    from . import xray_config  # noqa: PLC0415

    used.add(int(xray_config.CHAIN_HY_BRIDGE_PORT))
    for entry in chain.get("entries") or []:
        if entry.get("local_port"):
            used.add(int(entry["local_port"]))
        if entry.get("hy_socks_port"):
            used.add(int(entry["hy_socks_port"]))
    used.update({80, 443, int(config.PANEL_PORT)})
    return used


def pick_port(state: dict, preferred: int | None = None) -> int:
    """挑一个没被占用的入站端口 (指定了就用指定的, 冲突则从 8446 往后找)。."""
    used = used_ports(state)
    if preferred is not None:
        port = int(preferred)
        if not 1 <= port <= 65535:  # noqa: PLR2004
            msg = "端口需在 1-65535 之间"
            raise ValueError(msg)
        if port in used:
            msg = f"端口 {port} 已被本机其它节点/链式条目占用, 换一个"
            raise ValueError(msg)
        if not services.port_available(port, "tcp"):
            msg = f"端口 {port}/tcp 已被系统里其它进程占用, 换一个"
            raise ValueError(msg)
        return port
    for port in range(ENTRY_PORT_BASE, 65535):
        if port in used:
            continue
        if services.port_available(port, "tcp"):
            return port
    msg = "找不到空闲端口, 请手动指定"
    raise ValueError(msg)


# ---------------------------------------------------------------- 真实握手探测

def client_config(target: dict, socks_port: int, state: dict | None = None) -> dict:  # noqa: ARG001
    """把落地端参数渲染成一份最小 Xray 客户端 (本地 SOCKS 入站 + Reality 出站)。.

    `state` 参数保留以兼容已有调用；出站参数与正式链式配置同源。 # noqa: RUF002.
    .
    """
    from . import xray_config  # noqa: PLC0415

    # Use the exact same outbound renderer as the persistent runtime.
    outbound = xray_config.chain_entry_outbound({**target, "id": "probe"})
    outbound["tag"] = "chain-out"
    return {
        "log": {"loglevel": "error"},
        "inbounds": [{"listen": "127.0.0.1", "port": int(socks_port),
                      "protocol": "socks", "settings": {"udp": False}}],
        "outbounds": [outbound],
    }


def _wait_socks(proc: subprocess.Popen, port: int, timeout: float = 4.0) -> str:
    """等临时客户端的 SOCKS 端口起来; 返回空串表示成功。."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if services.tcp_connect_ms("127.0.0.1", port, 0.3)[0]:
            return ""
        if proc.poll() is not None:
            return "临时客户端启动失败 (xray 退出, 详见 journalctl -u xray)"
        time.sleep(0.15)
    return "临时客户端 SOCKS 端口未就绪"


def read_exit_ip(socks_port: int, timeout: float = 10.0) -> tuple[str, str]:
    """经一个已经建好的 SOCKS 隧道逐个试回显服务, 读回出口 IP。.

    返回 (ip, 说明)。`ip` 为空表示没读到 —— 说明里带上最后一次的失败原因,
    方便面板直接展示。调用方负责起停那个 SOCKS 客户端。

    `timeout` 是**整段探测的总预算** (不是每个回显服务各给一份): 三个回显服务
    各试 6 秒的话, 面板上一次"测速"最长要等 18 秒, 用户会以为卡死了。.
    .
    """
    deadline = time.monotonic() + max(2.0, float(timeout))
    last = "没有可用的出口 IP 回显服务"
    for url in IP_ECHO:
        left = deadline - time.monotonic()
        if left <= 0.5:  # noqa: PLR2004
            break
        per_try = max(1.5, min(left, 6.0))
        host, _, path = url[len("http://"):].partition("/")
        body, detail = services.socks5_http_get(socks_port, host, 80, "/" + path, per_try)
        last = f"{host}: {detail}"
        try:
            ip = ipaddress.ip_address((body or "").strip())
        except ValueError:
            last = f"{host}: 回显内容不是合法 IP 地址"
            continue
        return str(ip), "HTTP 往返成功"
    return "", last


def probe_target(target: dict, timeout: float = 10.0, state: dict | None = None) -> dict:
    """真的穿过落地端出一次网, 并读回落地出口 IP。.

    返回 {"ok", "probe_ok", "ms", "tcp_ms", "exit_ip", "detail"}.

    `tcp_ms` 是**入口→落地这一跳的 TCP 握手耗时** (链路本身多出来的那个 RTT),
    面板要单独显示它; `ms` 是整段探测的总耗时 (含起临时客户端、经链出去问一次
    回显服务), 只能当"通不通"的参考 —— 拿它当延迟看会把人吓到。

    `probe_ok=False` 表示"本机环境没法做这个测试"(没有 xray 二进制), 与"配错了
    连不通"区分开 —— 前者不该拦住用户, 后者才该拦住 (由调用方决定要不要 force)。

    QUIC 内层 (Hysteria 2) 走 `_probe_quic`: 那边是 UDP, 没有"TCP 握手 RTT"
    可以量, 所以 `tcp_ms` 留空 (面板对应位置显示的是传输方式而不是延迟)。

    F04: 接受 `state` 以传递给 `client_config` / `_probe_quic` 做证书 SHA256 校验。.
    .
    """
    if (target.get("transport") or "reality") == "hysteria2":
        return _probe_quic(target, timeout, state=state)
    started = time.perf_counter()
    reachable, tcp_ms, tcp_detail = services.tcp_connect_ms(target["host"], target["port"], 5.0)
    if not reachable:
        return {
            "ok": False,
            "probe_ok": True,
            "ms": None,
            "tcp_ms": None,
            "exit_ip": "",
            "detail": f"连不上落地端 {target['host']}:{target['port']} — {tcp_detail} "
            "(落地端安全组/防火墙是否放行该端口?)",
        }

    binary = services.bin_path("xray")
    if not binary:
        return {
            "ok": False,
            "probe_ok": False,
            "ms": None,
            "tcp_ms": round(tcp_ms, 1),
            "exit_ip": "",
            "detail": f"TCP 可达 ({tcp_ms:.0f}ms), 但本机没有 xray 二进制, 无法做链路测试",
        }

    socks_port = free_port()
    workdir = tempfile.mkdtemp(prefix="zp-chain-probe-")
    cfg_path = os.path.join(workdir, "client.json")  # noqa: PTH118
    with open(cfg_path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(client_config(target, socks_port, state=state), fh)
    proc = subprocess.Popen(  # noqa: S603
        [binary, "run", "-c", cfg_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, **services.xray_env()},
    )
    try:
        wait_err = _wait_socks(proc, socks_port)
        if wait_err:
            return {
                "ok": False,
                "probe_ok": True,
                "ms": None,
                "tcp_ms": round(tcp_ms, 1),
                "exit_ip": "",
                "detail": wait_err,
            }
        ip, detail = read_exit_ip(socks_port, timeout)
        if ip:
            return {
                "ok": True,
                "probe_ok": True,
                "ms": round((time.perf_counter() - started) * 1000, 1),
                "tcp_ms": round(tcp_ms, 1),
                "exit_ip": ip,
                "detail": f"链路通, 落地出口 IP {ip}",
            }
        return {
            "ok": False,
            "probe_ok": True,
            "ms": None,
            "tcp_ms": round(tcp_ms, 1),
            "exit_ip": "",
            "detail": f"链路不通 (Reality 公钥 / shortId / SNI 任一不匹配都会这样): {detail}",
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
            proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)


def _probe_quic(target: dict, timeout: float = 10.0, state: dict | None = None) -> dict:
    """QUIC 内层 (Hysteria 2) 的链路探测: 起一个临时客户端, 经它出一次网。.

    F04: 接受 state 以传递给 start_temp_client 做证书 SHA256 校验。

    与 Reality 那条路等价的语义: `ok` 表示真的读到落地出口 IP, `probe_ok=False`
    表示本机没条件测 (没有 hysteria 二进制)。区别是这里量不到"TCP 握手 RTT"
    —— 内层走的是 UDP, 所以 `tcp_ms` 留空。.
    .
    """
    from . import chain_quic  # noqa: PLC0415

    if not target.get("hy_port") or not target.get("hy_pw"):
        return {
            "ok": False,
            "probe_ok": True,
            "ms": None,
            "tcp_ms": None,
            "exit_ip": "",
            "detail": "这条链缺 QUIC 凭据 (落地端的配对码是旧格式), 重新复制一次配对码即可",
        }
    if not chain_quic.binary():
        return {
            "ok": False,
            "probe_ok": False,
            "ms": None,
            "tcp_ms": None,
            "exit_ip": "",
            "detail": "本机没有 hysteria 二进制, 无法测试 QUIC 内层",
        }

    socks_port = free_port()
    started = time.perf_counter()
    proc, workdir, err = chain_quic.start_temp_client(target, socks_port, state=state)
    if proc is None:
        return {
            "ok": False,
            "probe_ok": True,
            "ms": None,
            "tcp_ms": None,
            "exit_ip": "",
            "detail": err or "临时 QUIC 客户端启动失败",
        }
    try:
        wait_err = chain_quic.wait_socks(socks_port, timeout=8.0, proc=proc)
        if wait_err:
            return {
                "ok": False,
                "probe_ok": True,
                "ms": None,
                "tcp_ms": None,
                "exit_ip": "",
                "detail": f"{wait_err} (落地端没开 QUIC 内层 / 配对码已作废 / UDP 端口没放行?)",
            }
        ip, detail = read_exit_ip(socks_port, timeout)
        if ip:
            return {
                "ok": True,
                "probe_ok": True,
                "ms": round((time.perf_counter() - started) * 1000, 1),
                "tcp_ms": None,
                "exit_ip": ip,
                "detail": f"QUIC 内层通, 落地出口 IP {ip}",
            }
        return {
            "ok": False,
            "probe_ok": True,
            "ms": None,
            "tcp_ms": None,
            "exit_ip": "",
            "detail": f"QUIC 内层通了但读不到出口 IP (落地端 UDP 端口 / 密码不匹配?): {detail}",
        }
    finally:
        chain_quic.cleanup_temp(proc, workdir)


def probe_fingerprint(entry: dict) -> str:
    """Identity of the parameters actually being tested (never sent as credentials)."""
    fields = ("host", "port", "uuid", "pbk", "sid", "sni", "flow", "transport",
              "hy_port", "hy_pw", "hy_sni", "hy_cert_sha256", "hy_bw")
    normalized = {key: entry.get(key) or ("reality" if key == "transport" else "") for key in fields}
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def routing_fingerprint(state: dict) -> str:
    """routing_fingerprint。."""
    entries = (state.get("chain") or {}).get("entries") or []
    shape = [(e.get("id"), e.get("enabled", True), bool(e.get("default_out")),
              e.get("local_port"), probe_fingerprint(e)) for e in entries]
    return hashlib.sha256(json.dumps(shape, separators=(",", ":")).encode()).hexdigest()


def same_target(entry: dict, target: dict) -> bool:
    """same_target。."""
    return (str(entry.get("host") or "").lower().rstrip("."), int(entry.get("port") or 0)) == (
        str(target.get("host") or "").lower().rstrip("."), int(target.get("port") or 0))


def as_target(entry: dict, state: dict | None = None) -> dict:
    """从 state 里的条目取出探测 / 出站需要的参数。.

    F04: state 传入时, 额外带上 chain_quic 配置供证书校验使用。.
    .
    """
    result = {
        "host": entry["host"],
        "port": int(entry["port"]),
        "uuid": entry["uuid"],
        "pbk": entry["pbk"],
        "sid": entry.get("sid") or "",
        "sni": entry["sni"],
        "flow": entry.get("flow", ""),
        "transport": entry.get("transport") or "reality",
        "hy_port": int(entry.get("hy_port") or 0),
        "hy_pw": entry.get("hy_pw") or "",
        "hy_sni": entry.get("hy_sni") or "",
        "hy_cert_sha256": entry.get("hy_cert_sha256") or "",
        "hy_socks_port": int(entry.get("hy_socks_port") or 0),
        "hy_bw": int(entry.get("hy_bw") or 0),
    }
    if state is not None:
        # F04: 把 chain_quic 配置塞进去 (start_temp_client 用它拼 hysteria 客户端配置)
        chain_entries = (state.get("chain") or {}).get("entries") or []
        if chain_entries:
            result["_chain_entries"] = chain_entries
            result["_chain_state"] = state
    return result


# ---------------------------------------------------------------- 重启后预热

#: 预热的总预算。够把 3 个入口各穿一次 (第一个要吃掉那 ~5 秒冷启动), 又不会让
#: 后台线程长时间挂着。多落地时按入口数加预算, 上限 60 秒。
WARMUP_BUDGET = 20.0
WARMUP_SCALE_FLOOR = 20.0


def warmup_budget(state: dict | None = None) -> float:
    """按启用中的链式入口数放大预热预算。."""
    if not state:
        return WARMUP_BUDGET
    n = sum(
        1
        for entry in (state.get("chain") or {}).get("entries") or []
        if isinstance(entry, dict) and entry.get("enabled", True)
    )
    # 测试夹具会把 WARMUP_BUDGET 封到 1 秒; 这时不要再按入口数放大。
    if WARMUP_BUDGET < WARMUP_SCALE_FLOOR:
        return WARMUP_BUDGET
    return min(60.0, WARMUP_BUDGET + 8.0 * max(0, n - 1))


def warmup_targets(state: dict) -> list[dict]:
    """重启后值得预热的**本机入口** (客户端连的那一侧), 保序去重。.

    为什么要预热: Xray 的 Reality 入站在进程刚起来时, **第一次**握手要 ~5 秒才回来
    —— 真机实测连回环都复现, 冷启动过后立刻恢复到毫秒级。这 5 秒以前是算在用户
    头上的: 每次改配置重启完, 第一条连接就是"卡住不动"。

    预热的对象是主力 Reality 入站 + 每条启用中的链式入站。它们共用同一套 Reality
    密钥和伪装目标, 所以第一个入口就把大头吃掉了, 后面几个基本是 0.2 秒级;
    仍然逐个走一遍, 是因为每个端口都是独立的 listener。.
    .
    """
    reality = state.get("reality") or {}
    uid = str(state.get("uuid") or "")
    pbk = str(reality.get("public_key") or "")
    if not uid or not pbk:
        return []

    base = {
        "host": "127.0.0.1",  # 回环即可: 冷启动在服务端, 与客户端在哪无关
        "uuid": uid,
        "pbk": pbk,
        "sid": str(reality.get("short_id") or ""),
        "sni": str(reality.get("server_name") or ""),
        "flow": "xtls-rprx-vision",
    }

    ports: list[int] = []
    if (state.get("nodes") or {}).get("vless-reality"):
        with contextlib.suppress(TypeError, ValueError):
            ports.append(int((state.get("ports") or {}).get("reality") or 0))
    for entry in (state.get("chain") or {}).get("entries") or []:
        if not entry.get("enabled", True):
            continue
        try:
            ports.append(int(entry.get("local_port") or 0))
        except (TypeError, ValueError):
            continue

    targets: list[dict] = []
    seen: set[int] = set()
    reality_port = 0
    with contextlib.suppress(TypeError, ValueError):
        reality_port = int((state.get("ports") or {}).get("reality") or 0)

    for port in ports:
        if 1 <= port <= 65535 and port not in seen:  # noqa: PLR2004
            seen.add(port)
            flow = "xtls-rprx-vision" if port == reality_port else ""
            targets.append({**base, "port": port, "flow": flow})
    return targets


def _warm_one(binary: str, target: dict, timeout: float, state: dict | None = None) -> tuple[bool, str, float]:
    """起一个临时客户端穿一次这个入口; 返回 (是否读到出口 IP, 说明, 耗时秒)。.

    F04: 接受 state 以传递给 client_config。.
    .
    """
    started = time.perf_counter()
    # 等待入口就绪: Xray 刚重启时 (包含 ExecStartPre 脚本耗时与配置加载) 端口可能要
    # 几百毫秒才 bind() 成功。在预算内给它短暂重试等待 (最多 6 秒, 步长 0.2 秒),
    # 避免因回环瞬间 RST (0.0s ConnectionRefused) 误判为"入口没在监听"。
    wait_limit = min(6.0, max(0.5, float(timeout)))
    wait_deadline = time.monotonic() + wait_limit
    reachable = False
    detail = ""
    while True:
        reachable, _ms, detail = services.tcp_connect_ms(target["host"], target["port"], 0.5)
        if reachable or time.monotonic() >= wait_deadline:
            break
        time.sleep(min(0.2, max(0.0, wait_deadline - time.monotonic())))

    if not reachable:
        return False, f"入口没在监听 ({detail})", time.perf_counter() - started

    socks_port = free_port()
    workdir = tempfile.mkdtemp(prefix="zp-chain-warmup-")
    cfg_path = os.path.join(workdir, "client.json")  # noqa: PTH118
    local_cfg = client_config(target, socks_port, state=state)
    # Warmup connects to a local inbound, not the remote chain exit. The main
    # Reality inbound still requires Vision; chain inbounds use an empty flow.
    # (扁平 settings 形式: Xray 26.12 起不再有 settings.vnext[] 嵌套。)
    local_cfg["outbounds"][0]["settings"]["flow"] = target.get("flow") or ""
    with open(cfg_path, "w", encoding="utf-8") as fh:  # noqa: PTH123
        json.dump(local_cfg, fh)
    proc = subprocess.Popen(  # noqa: S603
        [binary, "run", "-c", cfg_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, **services.xray_env()},
    )
    try:
        wait_err = _wait_socks(proc, socks_port)
        if wait_err:
            return False, wait_err, time.perf_counter() - started
        remain = max(1.0, float(timeout) - (time.perf_counter() - started))
        ip, read_detail = read_exit_ip(socks_port, remain)
        # 没读到出口 IP 也算"穿过一次" —— 预热只要握手真的走完一遍就达到目的,
        # 回显服务偶发读不到不该被当成失败。
        return bool(ip), (f"读到出口 IP {ip}" if ip else read_detail), time.perf_counter() - started
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
            proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)


def warmup(state: dict, timeout: float | None = None) -> tuple[bool, str]:
    """把 Reality 冷启动从用户身上挪走: 自己先穿一遍入口。.

    返回 (是否全部走通, 面板/操作记录里显示的一句话)。**永不抛异常** —— 预热是
    锦上添花, 任何失败都不该影响刚落地的那次配置变更。.

    `timeout=None` 时取 `warmup_budget(state)` —— 在调用时读模块全局 (而不是
    def 时绑定), 测试夹具才能把预算封顶, 让后台预热线程快速收尾。
    .
    """
    budget = warmup_budget(state) if timeout is None else float(timeout)
    targets = warmup_targets(state)
    if not targets:
        return True, "无需预热 (本机没有开着的 Reality 入口)"
    binary = services.bin_path("xray")
    if not binary:
        # 本地开发环境 / 卸载了 xray: 跳过而不是报错
        return True, "本机没有 xray 二进制, 跳过预热"

    deadline = time.monotonic() + max(0.5, budget)
    rows: list[str] = []
    all_ok = True
    for target in targets:
        left = deadline - time.monotonic()
        if left <= 1.5:  # noqa: PLR2004
            rows.append(f"{target['port']} ↘ 预算用尽")
            break
        ok, detail, cost = _warm_one(binary, target, min(left - 0.5, 12.0), state=state)
        all_ok = all_ok and ok
        rows.append(f"{target['port']} {'✓' if ok else '↷'} {cost:.1f}s ({detail})")
    return all_ok, "; ".join(rows)


#: 还在跑的后台预热线程。线程 fire-and-forget, 会活过发起它的用例 (测试) 或请求
#: (面板) —— 测试夹具用 drain_background_warmups() 等它收尾, 免得踩进下一条用例的
#: monkeypatch。
_BG_WARMUPS: set[threading.Thread] = set()
_BG_LOCK = threading.Lock()


def drain_background_warmups(timeout: float = 25.0) -> None:
    """等所有在跑的后台预热线程结束; 没有线程时立即返回。.

    供测试隔离用 (conftest 的 autouse 夹具在每条用例后调用)。默认 25 秒 >
    `WARMUP_BUDGET` (20 秒): 预热把预算用满是合法的, 不能提前放弃等待。
    .
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _BG_LOCK:
            live = list(_BG_WARMUPS)
        if not live:
            return
        for thread in live:
            # add 与 start() 之间有纳秒窗口: 未启动的线程 join 会抛 RuntimeError,
            # 用 ident 守卫跳过 (下一轮循环再等), 不在循环里放 try/except。
            if thread.ident is not None:
                thread.join(timeout=max(0.05, deadline - time.monotonic()))


def warmup_in_background(state: dict) -> None:
    """后台预热: 不阻塞"重载服务"那一步, 也不占用面板的这次请求。.

    结果写进操作记录。注意后台线程手里那份 state 是重启前的快照, 直接 save 会把
    预热期间用户在面板上做的改动覆盖掉 —— 所以重新从磁盘读一份再写。.
    .
    """
    if not warmup_targets(state) or not services.bin_path("xray"):
        return
    # 预热要跑好几秒, 期间面板可能已经指向了另一个 $ZP_HOME (部署演练 / 测试里
    # 每个用例一个临时目录)。写回前确认还是同一份 state, 免得把结果塞到别处。
    from .config import paths as _paths  # noqa: PLC0415

    home_state_path = _paths()["state"]

    holder: list[threading.Thread] = []

    def run() -> None:
        """run。."""
        try:
            try:
                ok, detail = warmup(state)
            except Exception as exc:  # noqa: BLE001 - 预热绝不能影响主流程
                ok, detail = False, f"预热异常: {exc}"
            # 留痕失败也不该炸掉线程 (审计是"尽量留痕", 不是主流程)。
            with contextlib.suppress(Exception):
                from .config import audit, mutate_state  # noqa: PLC0415

                if _paths()["state"] != home_state_path:
                    return
                # F11: 拿锁再写, 防止与面板的并发写入冲突 —— mutate_state 持的是
                # 与面板写路径同一把锁 (RLock + flock), 连跨进程互斥也一并覆盖。
                mutate_state(
                    lambda fresh: audit(
                        fresh, "chain_warmup" if ok else "chain_warmup_failed", detail, actor="system",
                    ),
                )
        finally:
            with _BG_LOCK:
                if holder:
                    _BG_WARMUPS.discard(holder[0])

    thread = threading.Thread(target=run, name="zp-chain-warmup", daemon=True)
    holder.append(thread)
    with _BG_LOCK:
        _BG_WARMUPS.add(thread)
    thread.start()


def exit_peers(state: dict) -> list[dict]:  # noqa: C901
    """当前连到本机落地端口的入口地址 (同时覆盖 Reality/TCP 与 QUIC/UDP 入口)。.

    落地端以前看不见谁在用这份凭据，且只查 TCP 套接字表会漏掉所有 QUIC 内层入口。
    现在同时汇总 TCP 套接字表与 Hysteria 2 QUIC 活跃连接，轮换/关闭前都能准确告知。.
    """
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    if not exit_cfg.get("enabled") or not exit_cfg.get("port"):
        return []
    port = int(exit_cfg["port"])
    peers: dict[tuple[str, str], dict] = {}
    commands = (
        ["ss", "-tnH", "state", "established", f"( sport = :{port} )"],
        ["netstat", "-tn"],
    )
    text = ""
    for cmd in commands:
        try:
            proc = subprocess.run(  # noqa: S603
                cmd, capture_output=True, text=True, timeout=2, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout
            break
    if text:
        port_s = str(port)
        for line in text.splitlines():
            host = _peer_host_from_socket_line(line, port_s)
            if host:
                peers[(host, "reality")] = {"host": host, "port": port, "transport": "reality"}
    if exit_cfg.get("hy_enabled"):
        from . import chain_quic  # noqa: PLC0415

        for qpeer in chain_quic.exit_quic_peers(state):
            host = str(qpeer.get("host") or "")
            if host:
                peers[(host, "hysteria2")] = qpeer
    return list(peers.values())


def _peer_host_from_socket_line(line: str, port_s: str) -> str:
    """从 ss / netstat 一行里取出连到本机落地端口的对端地址。."""
    parts = line.split()
    addrs = [p for p in parts if ":" in p or p.count(".") >= 4]  # noqa: PLR2004
    if len(addrs) < 2:  # noqa: PLR2004
        return ""
    local, remote = addrs[-2], addrs[-1]
    local_port = local.rsplit(":", 1)[-1] if ":" in local else local.rsplit(".", 1)[-1]
    if local_port != port_s:
        return ""
    if remote.startswith("["):
        host = remote[1:].split("]", 1)[0]
    elif remote.count(":") == 1:
        host = remote.rsplit(":", 1)[0]
    elif remote.count(".") >= 4:  # noqa: PLR2004
        host = remote.rsplit(".", 1)[0]
    else:
        host = remote.rsplit(":", 1)[0]
    host = host.strip("[]").lower()
    if not host or host in {"0.0.0.0", "*", "127.0.0.1", "::", "::1", "localhost"}:  # noqa: S104
        return ""
    return host


FALLBACK_INTERVAL = 60.0
#: 后台轮询触发故障转移所需的连续失败次数 (防单次外网回显毛刺导致无谓重启断流)
FALLBACK_FAIL_THRESHOLD = 2
_FALLBACK_STREAKS: dict[str, int] = {}


def fallback_tick(*, min_failures: int = 1) -> str:  # noqa: C901, PLR0911, PLR0912
    """默认出口故障时切到另一条已启用的链。只在 failover=fallback 时动手。.

    不在 leastPing 模式下跑: 那一档由 Xray observatory 自己选最低延迟。
    有待确认的网络变更时不动, 避免和 90 秒回滚打架。
    `min_failures` 允许后台循环设置连续失败防抖阈值 (默认 1 保持单次调用确定性)。
    调用 apply.reapply 前获取 `_APPLY_RUN_LOCK`, 避免与面板手动落地并发踩踏。.
    """
    from . import apply, change_guard, config, xray_config  # noqa: PLC0415
    from .routes import common as routes_common  # noqa: PLC0415

    with config.locked():
        state = config.load_state()
        if change_guard.active(state):
            return ""
        if xray_config.chain_failover_mode(state) != "fallback":
            _FALLBACK_STREAKS.clear()
            return ""
        entries = [e for e in (state.get("chain") or {}).get("entries") or [] if e.get("enabled", True)]
        default = next((e for e in entries if e.get("default_out")), None)
        if default is None or len(entries) < 2:  # noqa: PLR2004
            _FALLBACK_STREAKS.clear()
            return ""
        target = as_target(default, state=state)
        default_id = str(default.get("id") or "")
        others = [as_target(e, state=state) | {"id": e.get("id")} for e in entries if e.get("id") != default_id]

    probe = probe_target(target, state=state)
    if probe.get("ok") or probe.get("probe_ok") is False:
        _FALLBACK_STREAKS.pop(default_id, None)
        return ""

    streak = _FALLBACK_STREAKS.get(default_id, 0) + 1
    _FALLBACK_STREAKS[default_id] = streak
    if streak < max(1, int(min_failures)):
        return ""

    replacement = None
    replacement_probe: dict = {}
    for other in others:
        candidate = probe_target(other, state=state)
        if candidate.get("ok"):
            replacement = other
            replacement_probe = candidate
            break
    if replacement is None:
        return ""

    with routes_common._APPLY_RUN_LOCK:  # noqa: SLF001
        with config.locked():
            state = config.load_state()
            if change_guard.active(state) or xray_config.chain_failover_mode(state) != "fallback":
                return ""
            current = None
            for entry in (state.get("chain") or {}).get("entries") or []:
                entry["default_out"] = entry.get("id") == replacement.get("id")
                if entry.get("default_out"):
                    current = entry
                    entry["last_probe"] = {
                        "config_fingerprint": probe_fingerprint(entry),
                        "ts": int(time.time()),
                        "ok": True,
                        "probe_ok": True,
                        "ms": replacement_probe.get("ms"),
                        "tcp_ms": replacement_probe.get("tcp_ms"),
                        "exit_ip": replacement_probe.get("exit_ip") or "",
                        "detail": replacement_probe.get("detail") or "",
                    }
            if current is None:
                return ""
            if not state["chain"].get("failover_from"):
                state["chain"]["failover_from"] = default_id
            _FALLBACK_STREAKS.pop(default_id, None)
            label = current.get("label") or current.get("host")
            config.audit(
                state, "chain_fallback",
                f"默认出口故障, 已切到 {label}",
                actor="system",
                detail_code="chain_fallback",
                detail_params={"label": str(label or "")},
            )
            config.save_state(state)
            snapshot = state
        apply.reapply(snapshot)
    return str(label or "")


def fallback_loop(stop: threading.Event) -> None:
    """后台故障转移: 每分钟看一次默认出口, 连续失败 2 次才切换。."""
    if os.environ.get("ZP_CHAIN_FALLBACK_AUTO", "1") == "0":
        return
    while not stop.wait(FALLBACK_INTERVAL):
        with contextlib.suppress(Exception):
            fallback_tick(min_failures=FALLBACK_FAIL_THRESHOLD)
