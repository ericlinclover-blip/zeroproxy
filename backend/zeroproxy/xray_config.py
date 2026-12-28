"""Xray 配置生成器 — 由面板状态驱动, 一键生成 $ZP_HOME/xray/config.json。. # noqa: CPY001, EXE002.

四个 Xray 入站 (对应技术文档中的协议组合):
  - vless-reality  VLESS + TCP + XTLS-Reality + Vision   技术文档 §7.3, 反封锁最强, 免证书
  - vless-xhttp    VLESS + XHTTP + XTLS-Reality          技术文档 §9,   HTTP 形态, 特征最像普通流量
  - vless-ws       VLESS + WebSocket                     技术文档 §2.3, TLS 由 nginx 443 终结
  - trojan         Trojan + TLS 1.3                       技术文档 §3,   完美 HTTPS 伪装

另外固定开启 Stats API (仅 127.0.0.1): 面板通过 `xray api statsquery` 读取
上下行流量, 用于仪表盘统计与订阅的 subscription-userinfo 头。

未启用的节点直接从 inbounds 中移除; 重新生成后 systemctl restart xray 生效。.
.
"""
from __future__ import annotations

import os

from . import cidrs, config, device_credentials, geodata
from .config import WS_PATH, XHTTP_PATH, paths


def _is_domain(host: str) -> bool:
    return "." in host


def _sniffing() -> dict:
    # destOverride 的合法取值是 http / tls / quic / fakedns — "dns" 不是,
    # Xray 26.x 遇到未知值会直接拒绝启动整份配置。
    return {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": False}


XHTTP_MODES = ("auto", "packet-up", "stream-up", "stream-one")
XHTTP_XMUX_PROFILES = ("off", "balanced", "aggressive")
XHTTP_PADDING_RANGE = "100-1000"


def _inbound_sockopt(state: dict | None = None) -> dict:
    """公网入站 TCP 调优。.

    注意: 绝不开启 tcpFastOpen！
    中国大陆各省运营商、校园网及移动蜂窝网络对公网入站的 SYN 包携带数据 (TFO)
    极易出现丢包、阻断或超时，导致客户端连接超时卡死；入站 listener 必须禁用 TFO。
    - `tcpNoDelay`: 关掉 Nagle, 小包立刻发。
    - `tcpKeepAliveInterval`: 长连接定期探活。
    - `tcpMptcp`: 显式开启多路径 TCP 时透传给 Linux 6.x 内核。.
    .
    """
    opt: dict = {"tcpNoDelay": True, "tcpKeepAliveInterval": 15}
    if state and state.get("mptcp"):
        opt["tcpMptcp"] = True
    return opt


def _outbound_sockopt(state: dict | None = None) -> dict:
    """跨 VPS 出站 TCP 调优 (如中转端至落地端)。.

    在受控 Linux 数据中心机房之间保持 tcpFastOpen (服务端已开启 net.ipv4.tcp_fastopen = 3),
    省去跨洋连接握手的 1 个 RTT。.
    .
    """
    opt: dict = {"tcpFastOpen": True, "tcpNoDelay": True, "tcpKeepAliveInterval": 15}
    if state and state.get("mptcp"):
        opt["tcpMptcp"] = True
    return opt


def _reality_settings(state: dict) -> dict:
    r = state["reality"]
    # 抗主动探测加固: 已分配有效 short_id 时绝不混入空串 "" 放行无 sid 握手;
    # 仅在极老配置缺失 short_id 时回退 [""]。同时开启 60s 时间差防重放窗口。
    short_id = str(r.get("short_id") or "").strip()
    sids = [short_id] if short_id else [""]
    return {
        "show": False,
        "xver": 0,
        "dest": r["dest"],
        "serverNames": [r["server_name"]],
        "privateKey": r["private_key"],
        # 显式放开握手版本下限。Xray 676eaf6 中留空也表示不设下限，  # noqa: RUF003
        # 并不会默认要求客户端达到服务端产品版本；此字段不能绕过 key_share 校验。  # noqa: RUF003
        "minClientVer": "0.0.0",
        "maxTimeDiff": 60000,
        "shortIds": sids,
    }


def _reality_inbound(state: dict) -> dict:
    return {
        "tag": "vless-reality",
        "listen": "0.0.0.0",  # noqa: S104
        "port": state["ports"]["reality"],
        "protocol": "vless",
        "settings": {
            # 技术文档写作 "xtls-rp"; xray 各版本官方名称为 xtls-rprx-vision
            "clients": [{"id": state["uuid"], "flow": "xtls-rprx-vision"}],
            "decryption": "none",
        },
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "sockopt": _inbound_sockopt(state),
            "tcpSettings": {"header": {"type": "none"}},
            "realitySettings": _reality_settings(state),
        },
        "sniffing": _sniffing(),
    }


def _xhttp_inbound(state: dict) -> dict:
    """VLESS + XHTTP + Reality (技术文档 §9)。.

    XHTTP 把代理流量伪装成普通 HTTP 请求/响应流, 且可与 Reality 叠加,
    因此同样免证书。注意: Vision flow 只能用于 TCP, 这里 flow 必须为空。.
    .
    """
    r = state["reality"]
    x = state.get("xhttp", {})
    host = (x.get("host") or "").strip() or r["server_name"]
    mode = str(x.get("mode") or "auto").strip()
    if mode not in XHTTP_MODES:
        mode = "auto"
    xhttp_settings: dict = {
        "host": host,
        "path": x.get("path") or XHTTP_PATH,
        "mode": mode,
        "scMaxEachPostBytes": 1000000,
    }
    if x.get("padding"):
        xhttp_settings["xPaddingBytes"] = XHTTP_PADDING_RANGE
    return {
        "tag": "vless-xhttp",
        "listen": "0.0.0.0",  # noqa: S104
        "port": state["ports"]["xhttp"],
        "protocol": "vless",
        "settings": {
            "clients": [{"id": state["uuid"], "flow": ""}],
            "decryption": "none",
        },
        "streamSettings": {
            "network": "xhttp",
            "security": "reality",
            "sockopt": _inbound_sockopt(state),
            "xhttpSettings": xhttp_settings,
            "realitySettings": _reality_settings(state),
        },
        "sniffing": _sniffing(),
    }


def _ws_inbound(state: dict) -> dict:
    return {
        "tag": "vless-ws",
        "listen": "127.0.0.1",
        "port": state["ports"]["ws_internal"],
        "protocol": "vless",
        "settings": {
            "clients": [{"id": state["uuid"], "flow": ""}],
            "decryption": "none",
        },
        "streamSettings": {
            "network": "websocket",
            "security": "none",  # TLS 由 nginx (443 + Let's Encrypt) 终结
            "sockopt": _inbound_sockopt(state),
            "wsSettings": {"path": WS_PATH},
        },
        "sniffing": _sniffing(),
    }


def _trojan_fallback_dest(state: dict) -> str:
    """Trojan 入站已在 streamSettings 终结 TLS, fallbacks 转发的是明文 HTTP 请求。.

    不能直接复用 reality.dest (其端口是 443 HTTPS) —— 把明文 HTTP 发到远程 443
    会立刻收到 400 Plain HTTP sent to HTTPS port 暴露代理特征; 统一归一化到明文 80 端口。.
    """
    raw = str((state.get("reality") or {}).get("dest") or "").strip()
    if not raw:
        return "www.cloudflare.com:80"
    if raw.startswith("["):
        host = raw.partition("]")[0] + "]"
        return f"{host}:80"
    host = raw.rsplit(":", 1)[0] if ":" in raw else raw
    return f"{host}:80"


def _trojan_inbound(state: dict) -> dict:
    cert = state["cert"]
    domain = str(state.get("domain") or "").strip()
    has_domain = _is_domain(domain)
    return {
        "tag": "trojan",
        "listen": "0.0.0.0",  # noqa: S104
        "port": state["ports"]["trojan"],
        "protocol": "trojan",
        "settings": {
            "clients": [{"password": state["trojan_password"]}],
            # 非代理连接 → 转发到明文 HTTP 80 端口伪装目标 (TLS 已在外层终结)
            "fallbacks": [{"dest": _trojan_fallback_dest(state), "xver": 0}],
        },
        "streamSettings": {
            "network": "tcp",
            "security": "tls",
            "sockopt": _inbound_sockopt(state),
            "tlsSettings": {
                "serverName": domain if has_domain else "",
                "minVersion": "1.2",
                "maxVersion": "1.3",
                "alpn": ["http/1.1", "h2"],
                # 域名部署拒绝错误/空 SNI (防裸 IP 扫描套取证书域名); IP 模式保持放行
                "rejectUnknownSni": has_domain,
                # Xray 25+ 的 TLSCertConfig 里 `certificate`/`key` 已改为 []string
                # (内联 PEM 内容), 证书路径必须用 certificateFile / keyFile。
                "certificates": [
                    {"certificateFile": cert["cert_file"], "keyFile": cert["key_file"]},
                ],
            },
        },
        "sniffing": _sniffing(),
    }


def _api_inbound(state: dict) -> dict:
    """Stats API 入站 (仅本机回环, 不对公网暴露)。."""
    return {
        "tag": "api",
        "listen": "127.0.0.1",
        "port": state["ports"]["api"],
        "protocol": "dokodemo-door",
        "settings": {"address": "127.0.0.1"},
    }


def cert_usable(state: dict) -> bool:
    """证书是否可用于 Trojan 入站 (文件存在)。."""
    cert = state["cert"]
    return cert.get("type") in ("letsencrypt", "selfsigned") and bool(
        cert.get("cert_file") and cert.get("key_file") and os.path.exists(cert["cert_file"]),  # noqa: PTH110
    )


def geo_rules(state: dict) -> list[dict]:
    """基础私网/域名防护始终可用；数据库齐备时才添加 Geo 匹配。."""
    from . import share_links  # noqa: PLC0415

    geo = state.get("geodata", {})
    usable = geodata.usable(state)
    rules: list[dict] = []

    if geo.get("block_private", True):
        # 回退名单 = cidrs.XRAY_PRIVATE_FALLBACK (单一来源; 为什么是这 14 条、
        # 与 preview 名单的集合关系, 见 cidrs 模块 docstring)。
        private = ["geoip:private"] if usable else list(cidrs.XRAY_PRIVATE_FALLBACK)
        rules.append({"type": "field", "outboundTag": "block", "ip": private})

    # 广告防误杀白名单优先直连放行 (早于任何广告与黑洞拦截)  # noqa: ERA001
    allowlist = share_links.ad_allowlist_of(state)
    if allowlist:
        rules.append({"type": "field", "outboundTag": "direct", "domain": [f"domain:{d}" for d in allowlist]})

    if geo.get("block_ads", True):
        # 商业广告与开屏广告拦截
        ad_domains = (["geosite:category-ads-all"] if usable else []) + [f"domain:{d}" for d in share_links.COMMERCIAL_ADS_DOMAINS]
        rules.append({"type": "field", "outboundTag": "block", "domain": ad_domains})

    if geo.get("block_tracking", True):
        # 隐私遥测与数据防追踪
        rules.append({"type": "field", "outboundTag": "block", "domain": [f"domain:{d}" for d in share_links.TRACKING_DOMAINS]})

    if geo.get("block_malicious", True):
        # 恶意挖矿与钓鱼威胁拦截
        rules.append({"type": "field", "outboundTag": "block", "domain": [f"domain:{d}" for d in share_links.MALICIOUS_DOMAINS]})

    return rules


# ---------------------------------------------------------------- 链式代理

def chain_exit_enabled(state: dict) -> bool:
    """本机是否作为落地端对外开放 (已生成专用凭据)。."""
    exit_cfg = (state.get("chain") or {}).get("exit") or {}
    return bool(exit_cfg.get("enabled")) and bool(exit_cfg.get("uuid"))


def chain_entries(state: dict) -> list[dict]:
    """本机作为中转端时, 已启用的落地端条目。."""
    return [e for e in (state.get("chain") or {}).get("entries") or [] if e.get("enabled", True)]


def chain_node_id(entry: dict) -> str:
    """链式节点 id —— 同时用作 Xray 入站 tag, 面板/订阅里到处都是这个值。."""
    return f"chain-{entry['id']}"


def _reality_stream(state: dict) -> dict:
    """本机 Reality 入站的 streamSettings (与主力节点共用同一套密钥与伪装目标)。."""
    return {
        "network": "tcp",
        "security": "reality",
        "sockopt": _inbound_sockopt(state),
        "tcpSettings": {"header": {"type": "none"}},
        "realitySettings": _reality_settings(state),
    }


def _chain_exit_inbound(state: dict) -> dict:
    """落地端入站: 给中转服务器用的专用凭据 (独立 UUID + 多入口授权 grants)。.

    两端对齐 flow: "" (标准 VLESS + Reality 隧道):
    链式中转场景为二级代理转发, 绝不能开启 Vision 流控, 否则内核态 splice
    会向代理套接字二次争夺 TLS 帧导致客户端超时卡死。.
    .
    """
    exit_cfg = state["chain"]["exit"]
    clients: list[dict[str, str]] = [
        {"id": exit_cfg["uuid"], "flow": "", "email": "chain-exit-primary"},
        *(
            {"id": str(grant["uuid"]), "flow": "", "email": f"grant-{grant['id']}"}
            for grant in exit_cfg.get("grants") or []
            if isinstance(grant, dict) and grant.get("uuid") and grant.get("id")
        ),
    ]
    return {
        "tag": "chain-exit",
        "listen": "0.0.0.0",  # noqa: S104
        "port": int(exit_cfg["port"]),
        "protocol": "vless",
        "settings": {
            "clients": clients,
            "decryption": "none",
        },
        "streamSettings": _reality_stream(state),
        "sniffing": _sniffing(),
    }


def _chain_entry_inbound(state: dict, entry: dict) -> dict:
    """中转端入站: 客户端连这里 (地址就是本机), 流量随后交给落地端出网。.

    注意: 链式中转入站必须使用 flow: "" (无 Vision):
    XTLS Vision 是面向直连出站 (freedom) 的零拷贝 splice 机制。当出站为二级代理
    (连落地端的 vless 或 hysteria socks 出站) 时, 入站若开启 Vision 会尝试向代理套接字
    执行 TLS 记录 splice, 导致 TLS 帧冲突并在客户端表现为超时卡死。
    中转端入站保持纯净的 VLESS + Reality 传输 (免证书、全加密), 落地出网畅通无阻。.
    .
    """
    return {
        "tag": chain_node_id(entry),
        "listen": "0.0.0.0",  # noqa: S104
        "port": int(entry["local_port"]),
        "protocol": "vless",
        "settings": {
            "clients": [{"id": state["uuid"], "flow": ""}],
            "decryption": "none",
        },
        "streamSettings": _reality_stream(state),
        "sniffing": _sniffing(),
    }


def chain_hy_bridge_inbound() -> dict:
    """给本机 Hysteria 2 用的回环 SOCKS: Hy2 客户端流量从这里进 Xray, 再走默认出口。."""
    return {
        "tag": "chain-hy-in",
        "listen": "127.0.0.1",
        "port": CHAIN_HY_BRIDGE_PORT,
        "protocol": "socks",
        "settings": {"udp": True, "auth": "noauth"},
        "sniffing": _sniffing(),
    }


def chain_entry_outbound(entry: dict, state: dict | None = None) -> dict:
    """中转端出站: 连落地端。.

    内层传输由落地端的配对码决定 (入口端按条选):

      * `reality` (默认) —— 本进程直接以 VLESS Reality 客户端身份连过去;
      * `hysteria2` —— 交给本机那个托管的小 hysteria 客户端 (它把 SOCKS5 开在
        127.0.0.1 上), 我们只做一次 socks 出站。QUIC 客户端是独立进程, 这样
        不需要 Xray 侧支持 Hysteria 2 (它并不支持), 也不必为此退化成明文。.
    .
    """
    if (entry.get("transport") or "reality") == "hysteria2":
        return {
            "tag": f"chain-out-{entry['id']}",
            "protocol": "socks",
            # Xray 26.12 移除嵌套 settings.servers[] 写法; 扁平键位全版本可用。
            "settings": {"address": "127.0.0.1", "port": int(entry.get("hy_socks_port") or 0)},
            "streamSettings": {"network": "tcp", "sockopt": _outbound_sockopt(state)},
        }
    return {
        "tag": f"chain-out-{entry['id']}",
        "protocol": "vless",
        # Xray 26.12 移除嵌套 settings.vnext[] 写法; 扁平键位全版本可用。
        "settings": {
            "address": entry["host"],
            "port": int(entry["port"]),
            "id": entry["uuid"],
            "encryption": "none",
            "flow": "",
        },
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            # 内层这一跳是受控数据中心直连: TFO 省掉新连接的一个 RTT (跨洋约 170ms)
            "sockopt": _outbound_sockopt(state),
            "tcpSettings": {"header": {"type": "none"}},
            "realitySettings": {
                "serverName": entry["sni"],
                "publicKey": entry["pbk"],
                "shortId": entry.get("sid") or "",
                "fingerprint": "chrome",
                "spiderX": "/",
            },
        },
    }


def local_inbound_tags(state: dict) -> list[str]:
    """本机主力节点当前启用的入站 tag (链式"设为默认出口"要把它们整体改道)。."""
    nodes = state.get("nodes", {})
    tags: list[str] = []
    if nodes.get("vless-reality") and state["reality"]["private_key"]:
        tags.append("vless-reality")
    if nodes.get("vless-xhttp") and state["reality"]["private_key"]:
        tags.append("vless-xhttp")
    if nodes.get("vless-ws"):
        tags.append("vless-ws")
    if nodes.get("trojan") and cert_usable(state):
        tags.append("trojan")
    return tags


CHAIN_FAILOVER_MODES = ("off", "fallback", "leastPing", "leastLoad")
#: Hysteria 2 默认出口改道用的本机 SOCKS 口。只绑 127.0.0.1, 不进订阅、不对公网开放。
CHAIN_HY_BRIDGE_PORT = 39880
#: 多落地探测地址。gstatic 在部分入口网络不可达, Cloudflare 的 generate_204 更稳。
CHAIN_OBSERVATORY_URL = "https://cp.cloudflare.com/generate_204"


def chain_failover_mode(state: dict) -> str:
    """chain_failover_mode。."""
    mode = str((state.get("chain") or {}).get("failover") or "off").strip()
    return mode if mode in CHAIN_FAILOVER_MODES else "off"


def default_chain_entry(state: dict) -> dict | None:
    """被设为"默认出口"的链式条目 (同时只允许一个)。."""
    for entry in chain_entries(state):
        if entry.get("default_out"):
            return entry
    return None


def build_xray_config(state: dict) -> dict:  # noqa: C901, PLR0912, PLR0915
    """build_xray_config。."""
    cfg: dict = {
        "log": {"loglevel": "warning"},
        "stats": {},
        "api": {"tag": "api", "services": ["StatsService"]},
        "policy": {
            "levels": {
                "0": {
                    "handshake": 4,
                    "connIdle": 300,
                    "uplinkOnly": 2,
                    "downlinkOnly": 5,
                    "statsUserUplink": True,
                    "statsUserDownlink": True,
                },
            },
            "system": {
                "statsInboundUplink": True,
                "statsInboundDownlink": True,
                "statsOutboundUplink": True,
                "statsOutboundDownlink": True,
            },
        },
        "dns": {
            # 显式配置 IPv4 优先的上游 DNS:
            # 优先使用本机系统解析器 (localhost), 避免部分 VPS 机房阻断向 1.1.1.1/8.8.8.8 发起 UDP 53 请求
            # 导致所有目标网站解析超时卡死; 同时保留公共 DNS 兜底。
            "servers": [
                "localhost",
                "1.1.1.1",
                "8.8.8.8",
            ],
            "queryStrategy": "UseIPv4",
        },
        "inbounds": [],
        # 强制出站使用 IPv4 解析与建联:
        # 大多数云厂商 VPS 默认分配了数据中心机房的 IPv6 (ASN 与 IPv4 往往不同甚至不可路由),
        # 且 Linux 系统的 getaddrinfo 默认优先走 IPv6。若不强制 UseIPv4, 目标网站 (如 OpenAI/Claude/金融风控)
        # 会收到来自机房 IPv6 的请求, 识别为机房低纯净度 IP 拦截或直接因 IPv6 缺网关超时。
        # 显式指定 domainStrategy: UseIPv4 保证始终使用服务器配置的高纯净度 IPv4 出网。
        "outbounds": [
            {
                "protocol": "freedom",
                "tag": "direct",
                "settings": {"domainStrategy": "UseIPv4"},
            },
        ],
        "routing": {
            "domainStrategy": "IPOnDemand" if state.get("geodata", {}).get("block_private", True) else "AsIs",
            # API 入站的流量必须交给 tag=api 的内置处理器 (而不是 direct),
            # 否则 `xray api statsquery` 会直接连不上
            "rules": [{"type": "field", "inboundTag": ["api"], "outboundTag": "api"}],
        },
    }
    # 基础防护不引用数据库，数据缺失时仍可启动并阻止私网访问。  # noqa: RUF003
    extra_rules = geo_rules(state)
    if extra_rules:
        cfg["outbounds"].append({"protocol": "blackhole", "tag": "block"})
        cfg["routing"]["rules"].extend(extra_rules)

    nodes = state.get("nodes", {})
    if nodes.get("vless-reality") and state["reality"]["private_key"]:
        cfg["inbounds"].append(_reality_inbound(state))
    if nodes.get("vless-xhttp") and state["reality"]["private_key"]:
        cfg["inbounds"].append(_xhttp_inbound(state))
    if nodes.get("vless-ws"):
        cfg["inbounds"].append(_ws_inbound(state))
    if nodes.get("trojan") and cert_usable(state):
        cfg["inbounds"].append(_trojan_inbound(state))

    # 链式代理: 中转端每条落地连接 = 一个入站 + 一个出站 + 一条路由规则  # noqa: ERA001
    entries = chain_entries(state)
    if chain_exit_enabled(state):
        cfg["inbounds"].append(_chain_exit_inbound(state))
    for entry in entries:
        cfg["inbounds"].append(_chain_entry_inbound(state, entry))
        cfg["outbounds"].append(chain_entry_outbound(entry, state))

    # API 入站始终存在: 面板靠它读流量, 但如果没有启用的 xray 节点则没必要开
    if cfg["inbounds"]:
        cfg["inbounds"].append(_api_inbound(state))

    # 路由顺序即优先级: API 处理 → geo 拦截 → 链式默认出口 → 各链式入口。
    # "设为默认出口"会把本机 4 个主力节点的流量整体改道到落地端 —— 这正是
    # "拿香港机器给美国落地加速"的用法; 放在 geo 拦截之后, 保证广告/私有地址
    # 的拦截规则依然优先。
    default_entry = default_chain_entry(state)
    failover = chain_failover_mode(state)
    use_balancer = (
        default_entry is not None
        and failover in ("leastPing", "leastLoad")
        and len(entries) >= 2  # noqa: PLR2004
    )
    hy_enabled = bool(nodes.get("hysteria2", True))
    if default_entry is not None and hy_enabled:
        cfg["inbounds"].append(chain_hy_bridge_inbound())
    if use_balancer:
        cfg["observatory"] = {
            "subjectSelector": ["chain-out-"],
            "probeURL": CHAIN_OBSERVATORY_URL,
            "probeInterval": "30s",
            "enableConcurrency": True,
        }
        cfg["routing"]["balancers"] = [
            {
                "tag": "chain-balancer",
                "selector": ["chain-out-"],
                "fallbackTag": f"chain-out-{(default_entry or {}).get('id')}",
                "strategy": {"type": failover},
            },
        ]
    if default_entry is not None:
        tags = list(local_inbound_tags(state))
        if hy_enabled:
            tags.append("chain-hy-in")
        exit_cfg = (state.get("chain") or {}).get("exit") or {}
        if chain_exit_enabled(state) and exit_cfg.get("cascade"):
            # 允许三跳级联 (A → B → C): 显式开启 cascade 时, 进入本机 chain-exit 的流量
            # 同样跟随本机默认出口转发到下一跳落地端。
            tags.append("chain-exit")
        if tags:
            rule = {"type": "field", "inboundTag": tags}
            if use_balancer:
                rule["balancerTag"] = "chain-balancer"
            else:
                rule["outboundTag"] = f"chain-out-{default_entry['id']}"
            cfg["routing"]["rules"].append(rule)
    for entry in entries:
        cfg["routing"]["rules"].append(
            {
                "type": "field",
                "inboundTag": [chain_node_id(entry)],
                "outboundTag": f"chain-out-{entry['id']}",
            },
        )
    # Add independent identities to ordinary and chain-entry client-facing
    # inbounds only. Chain-exit service credentials remain isolated.
    client_tags = set(config.XRAY_NODE_IDS) | {chain_node_id(entry) for entry in entries}
    for inbound in cfg["inbounds"]:
        if inbound["tag"] not in client_tags:
            continue
        users = inbound.get("settings", {}).get("clients", [])
        for device in device_credentials.active(state):
            credentials = device["dataplane"]
            if inbound["protocol"] == "vless":
                user = {"id": credentials["uuid"], "flow": users[0].get("flow", "") if users else ""}
            elif inbound["protocol"] == "trojan":
                user = {"password": credentials["trojan_password"]}
            else:
                continue
            user["email"] = device["id"]
            users.append(user)
    return cfg


def write_xray_config(state: dict) -> None:
    """原子落盘 Xray 配置。.

    **不在这里保存 state**: 落盘由调用方 (apply.reapply 的收尾步骤) 统一负责,
    它会把本次真正改过的字段合并进最新 state。以前这里顺手 `save_state(state)`,
    等于把一份几秒前的旧快照写回磁盘 —— 落地期间用户在面板上改的开关会被
    悄悄覆盖 (lost update)。.
    .
    """
    p = paths()
    os.makedirs(p["xray_dir"], exist_ok=True)  # noqa: PTH103
    config.atomic_write_json(p["xray_config"], build_xray_config(state), mode=0o600)
