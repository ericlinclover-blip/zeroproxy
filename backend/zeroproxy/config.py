"""运行时状态管理。

所有可变参数集中保存在 $ZP_HOME/data/state.json (权限 0600)。
「修改配置 → 重新生成 → 热重载」闭环完全由这份状态驱动，
订阅 URL 恒定不变 (见 README「自动化逻辑」一节)。

并发模型: 面板是单进程 (uvicorn) + 线程池执行同步端点, 因此 `locked()`
同时提供进程内互斥 (threading) 与跨进程互斥 (fcntl.flock); 读-改-写事务
一律走 `locked()`, 避免并发端点互相覆盖状态。写盘走「临时文件 + fsync +
rename」原子替换, 断电/崩溃不会留下半个 JSON。
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time

try:  # POSIX (Linux/macOS); 其他平台退化为纯进程内锁
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

#: state.json 结构版本 — 新增字段时 +1, `_merge` 会自动补齐缺失键
#: v5: 新增 devices (客户端设备注册表, 见 devices.py)
#: v6: 新增 wireguard (原生 WireGuard 入站 / 每设备 peer, 见 wireguard.py)
#: v7: 新增 wireguard.awg_* (AmneziaWG 抗 DPI 混淆参数)
#: v8: 新增 admin.totp (RFC 6238 两步验证与一次性恢复码)
#: v9: 新增 hysteria_obfs (Salamander UDP 混淆) 与 chain.failover (多落地高可用切换)
#: v10: 新增 xhttp.xmux / xhttp.padding 与全局 mptcp 多路径开关
STATE_VERSION = 10
#: SQLite 存储层 schema (v4.0.0): state.db 存整份 state JSON, state.json 仍写
#: 镜像 (外部工具 / 人工编辑兼容), load_state 按 mtime 取新者。
DB_SCHEMA_VERSION = 1


class StateError(RuntimeError):
    """state.json 存在但读不出来 / 不是合法状态对象。

    这是**必须停机**的故障, 不能回落 DEFAULTS: 回落之后 `configured` 变成 False,
    而引导令牌在初始化成功那一刻就被删掉了 (见 clear_bootstrap_token), 于是 setup
    的门禁整段被跳过 —— 谁先打开面板谁就能设置新管理员 (P2-4)。上层 (main.py)
    把它统一翻成 503「状态文件损坏」, 面板进入只读维护态而不是"像没初始化过一样"。
    """

DEFAULT_HOME = "/opt/zeroproxy"
#: 面板对外端口 (nginx 监听, 默认 8899) — 用于生成订阅/面板链接
PANEL_PORT = int(os.environ.get("ZP_PORT", "8899"))
#: 面板进程 (uvicorn) 自身监听地址 — 默认仅本机回环, 由 nginx 终结 TLS 并反代
PANEL_BIND_HOST = os.environ.get("ZP_BIND_HOST", "127.0.0.1")
PANEL_BIND_PORT = int(os.environ.get("ZP_BIND_PORT", "9900"))

LOCK = threading.RLock()
#: 当前线程已持有的 flock 嵌套层数。
#:
#: 为什么需要它: `threading.RLock` 是可重入的, 但 `flock` 是**按打开文件描述符**
#: 上锁的 —— 同一个线程再次 `os.open()` 同一个锁文件并 `flock(LOCK_EX)` 会把自己
#: 阻塞住 (fcntl 记录锁在进程内是可重入的, flock 不是)。而确实存在这条路径:
#: apply 的命令行入口 `with config.locked(): reapply(...)`, reapply 收尾落盘时还要
#: 再进一次 `locked()` 去合并最新 state。没有这层计数就是**永久死锁**。
#: 同一个线程嵌套时直接复用外层已经拿到的锁, 语义与可重入锁一致。
_LOCK_DEPTH = threading.local()

#: 会话默认有效期 (72h) / 允许同时在线的会话数上限
SESSION_TTL = 72 * 3600
MAX_SESSIONS = 8

#: Reality 默认伪装的 SNI 目标 (技术文档 §7.6.3: 知名度高、TLS1.3、x25519 key_share)。
#: 硬约束 (Xray 26.3 实测 + `xtls/reality` 源码 `size = 8192`): 目标站点发回的
#: Certificate 握手报文必须 ≤ 8192 字节, 超了 REALITY 服务端会直接放弃握手 ——
#: 客户端只看到连接被重置。www.microsoft.com 的证书链是 8273 字节, 必定失败;
#: cloudflare 的 ECDSA 链只有 4KB 出头, 实测握手通过且有 X25519MLKEM768 支持。
#: 注意: 这里只填域名 —— 面板会写成 `<域名>:443`, 且 SNI 与 dest 必须一致。
DEFAULT_REALITY_DEST = "www.cloudflare.com:443"
DEFAULT_REALITY_SNI = "www.cloudflare.com"

#: 历史默认伪装目标 (v2.3.3 及更早)。证书链超过 REALITY 的 8KB 缓冲, 握手必然
#: 失败 → 落地时若发现用户没改过这个默认值, 自动迁移到新默认 (见 apply)。
LEGACY_REALITY_DEST = "www.microsoft.com:443"
LEGACY_REALITY_SNI = "www.microsoft.com"

#: WebSocket 传输路径 (nginx 反代 + 客户端 path 参数共用)
WS_PATH = "/ws/zeroproxy"

#: XHTTP 传输路径 (技术文档 §9) — VLESS + XHTTP + Reality, 免证书且流量特征更接近普通 HTTP
XHTTP_PATH = "/xhttp-zeroproxy"

#: Hysteria 2 伪装目标 (非代理流量会被反代到这里, 技术文档 §4.3)
DEFAULT_MASQUERADE = "https://www.microsoft.com/"

#: GeoIP / GeoSite 数据自动更新的默认周期 (7 天)
GEODATA_TTL = 7 * 86400

#: 节点元数据 — id 与 state["nodes"] 的键一致
NODES = [
    {
        "id": "vless-reality",
        "name": "VLESS Reality",
        "protocol": "VLESS",
        "transport": "TCP + Vision",
        "security": "XTLS-Reality (无证书)",
        "service": "xray",
        "port_key": "reality",
        "desc": "反封锁最强组合, 免证书, 推荐主力节点",
    },
    {
        "id": "vless-xhttp",
        "name": "VLESS XHTTP Reality",
        "protocol": "VLESS",
        "transport": "XHTTP",
        "security": "XTLS-Reality (无证书)",
        "service": "xray",
        "port_key": "xhttp",
        "desc": "新一代 HTTP 形态传输, 特征最接近普通网站 (需 Xray 25+)",
    },
    {
        "id": "vless-ws",
        "name": "VLESS WebSocket",
        "protocol": "VLESS",
        "transport": "WebSocket",
        "security": "TLS 1.3 (Let's Encrypt)",
        "service": "xray",
        "port_key": "ws",
        "desc": "nginx 443 反代, 浏览器/全平台兼容 (可挂 CDN)",
    },
    {
        "id": "trojan",
        "name": "Trojan",
        "protocol": "Trojan",
        "transport": "TCP",
        "security": "TLS 1.3 完美 HTTPS 伪装",
        "service": "xray",
        "port_key": "trojan",
        "desc": "协议层即 HTTPS, 流量整形抗 DPI",
    },
    {
        "id": "hysteria2",
        "name": "Hysteria 2",
        "protocol": "Hysteria 2",
        "transport": "QUIC/UDP",
        "security": "ChaCha20-Poly1305",
        "service": "hysteria2",
        "port_key": "hysteria",
        "desc": "弱网最优, 支持端口跳跃抗封锁",
    },
]
NODE_IDS = [n["id"] for n in NODES]
NODE_BY_ID = {n["id"]: n for n in NODES}
#: 由 Xray 承载的节点 (用于判断是否需要重启 xray)
XRAY_NODE_IDS = ("vless-reality", "vless-xhttp", "vless-ws", "trojan")

DEFAULTS: dict = {
    "version": STATE_VERSION,
    "configured": False,
    "domain": "",
    "admin": {
        "username": "",
        "password_hash": "",
        "totp": {
            "enabled": False,
            "secret": "",
            "pending_secret": "",
            "recovery_hashes": [],
            "enabled_at": 0,
            "last_step": -1,
        },
    },
    # 由 用户名+密码 确定性派生的 VLESS UUID (同一凭据始终得到同一 UUID)
    "uuid": "",
    "reality": {
        "private_key": "",   # base64url(32B X25519 私钥, 见 crypto.new_reality_keys)
        "public_key": "",    # base64url(32B 公钥)
        "short_id": "",      # hex, 客户端 sid
        "dest": DEFAULT_REALITY_DEST,
        "server_name": DEFAULT_REALITY_SNI,
        # 现代 REALITY 服务端要求混合 key_share；显式 False 留给旧内核兼容。
        # 此键进入配置内容哈希，让旧设备在升级面板后能重新拉取修正后的订阅。
        "support_x25519mlkem768": True,
    },
    # XHTTP 传输参数 (技术文档 §9): mode=auto 由两端协商; xmux 控制连接池复用; padding 开启抗 DPI 随机长度填充
    "xhttp": {"path": XHTTP_PATH, "mode": "auto", "host": "", "xmux": "off", "padding": False},
    # MPTCP (多路径 TCP): Linux 6.x + Mihomo/sing-box 支持双网口/Wi-Fi+5G 并发与无感切换
    "mptcp": False,
    "trojan_password": "",
    "hysteria_password": "",
    "hysteria_congestion": "negotiated",
    # Hysteria 2 Salamander 混淆 (抗运营商 QUIC/UDP 限速与特征阻断; 默认关闭保持兼容)
    "hysteria_obfs": {"enabled": False, "password": ""},
    # Hysteria 2 伪装: 非代理流量反向代理到该站点 (技术文档 §4.3)
    "hysteria_masquerade": {"enabled": True, "url": DEFAULT_MASQUERADE},
    "ports": {
        "reality": 8443,        # Xray Reality 直连
        "xhttp": 8445,          # Xray XHTTP + Reality 直连
        "ws_internal": 6000,    # Xray WS 入站 (仅 127.0.0.1, nginx 终结 TLS)
        "trojan": 8444,         # Xray Trojan (复用同一证书)
        "hysteria": 30001,      # Hysteria 2 (UDP)
        "api": 10085,           # Xray Stats API (仅 127.0.0.1)
    },
    "hysteria_hopping": True,   # 端口跳跃 (技术文档 附录 C)
    "hysteria_ports": [30001, 31001, 32001],
    # 客户端分流模板 — 决定订阅里生成的规则 (smart/precision/global/direct, 见 share_links)
    "routing": {
        "template": "smart",
        "custom_rules": {
            "direct": [],     # 自定义直连 (域名或 IP/CIDR)
            "proxy": [],      # 自定义代理 (走 🚀 节点选择)
            "ai": [],         # 自定义走 🤖 AI 服务
            "streaming": [],  # 自定义走 🎬 国际流媒体
            "landing": [],    # 自定义走 🌍 落地节点
            "block": [],      # 自定义拦截 (走 🛑 广告拦截)
        },
    },
    # GeoIP/GeoSite 数据 (Loyalsoldier/v2ray-rules-dat) 与基于它的分流防护。
    # 关键: 只要配置里出现 `geoip:*` / `geosite:*` 规则, 而数据文件不存在,
    # Xray 会直接拒绝启动整份配置 — 因此 `enabled` 只在数据齐备时才允许为真
    # (见 geodata.usable())。
    "geodata": {
        "enabled": False,       # 是否下发 geo 分流规则 (需要数据文件齐备)
        "block_private": True,  # 阻止客户端访问服务器内网/私有地址
        "block_ads": True,      # 商业广告域名拦截 (按 geosite:category-ads-all 与高频商业广告 SDK)
        "block_tracking": True, # 隐私遥测与数据防追踪 (友盟/极光/Adjust/Appsflyer/OS遥测等)
        "block_malicious": True,# 恶意挖矿与钓鱼威胁拦截 (Coinhive/恶意挖矿/C2威胁)
        "ad_allowlist": [],     # 广告放行白名单 (防误杀域名列表, 优先于广告拦截放行)
        "user_set": False,      # 用户是否手动调整过分流开关 (为真则不再自动启用)
        "updated_at": 0,        # 上次成功更新时间
        "source": "",           # 实际生效的数据源
        "files": {},            # 文件名 -> {"size": int, "sha256": str}
    },
    "nodes": {nid: True for nid in NODE_IDS},
    # 链式代理 (中转 → 落地)。两台机器各装一份本程序: 落地端生成配对码, 中转端粘贴即连。
    #   exit    — 本机作为落地端时的专用凭据 (独立 UUID + 独立端口, 可与订阅凭据分开吊销)
    #   entries — 本机作为中转端时已连接的落地端清单 (每条 = 一个入站 + 一个出站 + 一条路由)
    #
    # 内层传输 (两跳之间那一层) 有两种, 由落地端决定、随配对码一起交给入口端:
    #   reality   VLESS + TCP + Reality + Vision (默认; 免证书, 抗封锁最强)
    #   hysteria2 Hysteria 2 (QUIC/UDP): 跨洋链路上"TCP over TCP"会互相拖累,
    #             换 UDP 能绕开 (见 chain_quic.py 顶部)。需要落地端多开一个 UDP 端口,
    #             且 hysteria 二进制必须存在 —— 两端都是按需启停, 不占用 systemd。
    "chain": {
        "exit": {
            "enabled": False,
            "port": 8447,
            "uuid": "",
            "label": "",
            "created_at": 0,
            # QUIC 内层 (可选): 独立 UDP 端口 + 独立密码, 与主 Hysteria 2 节点互不影响
            "hy_enabled": False,
            "hy_port": 8448,
            "hy_password": "",
            "hy_sni": "",       # 客户端必须用这个 SNI (本机自签证书的 SAN 就是它)
        },
        "entries": [],
        # 多落地高可用模式 (需 >= 2 条启用中的链且已设默认出口):
        #   off       — 固定走默认出口 (保持原行为)
        #   leastPing — Xray observatory 30s 并发测速, 自动走延迟最低的健康落地
        #   leastLoad — Xray observatory 综合延迟与稳定性自动均衡并故障转移
        "failover": "off",
    },
    # 客户端设备 (手机 / 电脑 / 路由器)。每台设备一条记录, 由 devices.py 维护:
    #   items      — 已接入的设备 (设备侧持有 secret, 这里只存 sha256)
    #   pair_codes — 待使用的一次性配对码 (安装命令里带的就是它, 用完即废)
    # 设备凭自己的 secret 拉订阅 (/c/sub/{id}?k=…) 并轮询开关状态 (/c/report),
    # 因此主订阅令牌永远不会落到路由器上, 单台设备也能被单独吊销。
    "devices": {
        "items": [],
        "pair_codes": [],
    },
    # 原生 WireGuard 入站 (官方 iOS / Android / Windows / macOS 客户端直接连接)。
    #
    # 它不属于 Xray 的节点表: WireGuard 是 UDP + 内核接口, 客户端要的是标准 .conf,
    # 不是订阅链接; 若把 peer 私钥塞进统一订阅, 新版 sing-box (1.13 起移除 WG 出站)
    # 会拒绝整份配置。每台设备一条独立 peer, 私钥 / PSK 只在本机 state.json (0600)。
    "wireguard": {
        "enabled": False,
        # auto: 先试内核, 失败自动退到 wireguard-go 用户态; kernel / userspace 可强制
        "mode": "auto",
        "active_mode": "",         # 上次成功启动用的是 kernel / userspace
        "active_awg": False,       # 已应用协议，切换 WG/AWG 时重建接口
        "port": 51820,             # UDP 监听端口
        "subnet": "10.66.66.0/24", # 隧道网段; 服务端固定用 .1
        "ipv6": False,             # 可选 IPv6 隧道 (ULA), 默认关
        "ipv6_subnet": "fd66:66:66::/64",
        "mtu": 1420,
        "dns": "1.1.1.1, 8.8.8.8",
        "keepalive": 25,           # 客户端 PersistentKeepalive
        "endpoint": "",            # 留空 = 用面板域名
        "server_private_key": "",
        "server_public_key": "",
        # AmneziaWG 抗 DPI 混淆参数 (支持 Shadowrocket / sing-box / AmneziaVPN)
        "awg_enabled": False,      # 是否启用 AmneziaWG 混淆
        "awg_jc": 4,               # 握手前垃圾包数量 (Junk Packet Count)
        "awg_jmin": 40,            # 垃圾包最小尺寸 (Junk Packet Min Size)
        "awg_jmax": 70,            # 垃圾包最大尺寸 (Junk Packet Max Size)
        "awg_s1": 56,              # 握手发起包填充长度 (Init Packet Padding)
        "awg_s2": 84,              # 握手响应包填充长度 (Response Packet Padding)
        "awg_h1": 0,               # 握手发起 Magic Header (32 位整数)
        "awg_h2": 0,               # 握手响应 Magic Header
        "awg_h3": 0,               # Under Load / Cookie Magic Header
        "awg_h4": 0,               # Transport / 数据 Magic Header
        "peers": [],               # [{id,name,private_key,public_key,preshared_key,address,...}]
        "one_time_links": [],      # [{token,peer_id,created_at,expires_at}]
    },
    "cert": {
        "type": "none",  # none | letsencrypt | selfsigned
        "issuer": "",
        "cert_file": "",
        "key_file": "",
        "not_after": 0,
    },
    "subscription_token": "",
    "sessions": {},
    # 登录失败限流: ip -> {"n": 连续失败次数, "until": 解封时间戳}
    "login_failures": {},
    # 审计日志 (最近 500 条; 更老的滚动到 data/audit.log, 见 audit())
    "audit": [],
    "audit_seq": 0,      # 审计记录的单调递增 id (面板按它做游标分页)
    "audit_dropped": 0,  # 累计滚出缓冲区的条数 (面板如实显示"更早的已归档")
    "created_at": 0,
    "updated_at": 0,
    "steps": [],
}


def home() -> str:
    return os.environ.get("ZP_HOME", DEFAULT_HOME)


def paths() -> dict:
    h = home()
    return {
        "home": h,
        "data_dir": f"{h}/data",
        "state": f"{h}/data/state.json",
        "state_db": f"{h}/data/state.db",
        "lock": f"{h}/data/state.lock",
        # install.sh 生成的一次性引导令牌 (0600): 只有拿到它的人能完成初始化
        "bootstrap_token": f"{h}/data/bootstrap_token",
        "xray_dir": f"{h}/xray",
        "xray_config": f"{h}/xray/config.json",
        "hysteria_dir": f"{h}/hysteria",
        "hysteria_config": f"{h}/hysteria/config.yaml",
        "hysteria_cert": f"{h}/hysteria/cert.pem",
        "hysteria_key": f"{h}/hysteria/key.pem",
        # 原生 WireGuard: 服务端配置 / 运行时配置 / 防火墙与增量同步脚本
        "wireguard_dir": f"{h}/wireguard",
        "wireguard_config": f"{h}/wireguard/wg0.conf",
        "wireguard_runtime": f"{h}/wireguard/wg0.runtime.conf",
        "wireguard_firewall": f"{h}/wireguard/firewall.sh",
        "wireguard_reload": f"{h}/wireguard/reload.sh",
        "wireguard_start": f"{h}/wireguard/start.sh",
        "wireguard_stop": f"{h}/wireguard/stop.sh",
        "wireguard_userspace_start": f"{h}/wireguard/userspace-start.sh",
        "wireguard_userspace_up": f"{h}/wireguard/userspace-up.sh",
        "wireguard_userspace_down": f"{h}/wireguard/userspace-down.sh",
        "wireguard_awg_flag": f"{h}/wireguard/awg.enabled",
        # 链式代理的内层 QUIC (Hysteria 2) — 配置 / 进程日志 / 临时测速都放这里
        "chain_quic_dir": f"{h}/data/chain-quic",
        "chain_quic_cert": f"{h}/data/chain-quic/cert.pem",
        "chain_quic_key": f"{h}/data/chain-quic/key.pem",
        "cert_dir": f"{h}/certs",
        # GeoIP/GeoSite 数据目录 — Xray 通过 XRAY_LOCATION_ASSET 指向它
        "geo_dir": f"{h}/geo",
        "cert_file": f"{h}/certs/cert.pem",
        "cert_key": f"{h}/certs/key.pem",
        # 面板自身的 HTTPS 自签证书 (install.sh 部署时生成; 不存在则面板回退明文 HTTP)
        "panel_dir": f"{h}/panel",
        "panel_cert": os.environ.get("ZP_PANEL_CERT", f"{h}/panel/cert.pem"),
        "panel_key": os.environ.get("ZP_PANEL_KEY", f"{h}/panel/key.pem"),
        "nginx_etc": "/etc/nginx/conf.d/zeroproxy.conf",
        "nginx_home": f"{h}/nginx/zeroproxy.conf",
        "nginx_dir": f"{h}/nginx",
        "www": f"{h}/www",
        # 一键升级: 升级脚本自身、进度文件与备份目录
        "upgrade_script": f"{h}/upgrade.sh",
        "update_status": f"{h}/data/update.json",
        "update_log": f"{h}/data/update.log",
        "backup_dir": f"{h}/data/backups",
    }


def _ensure_dirs() -> None:
    p = paths()
    for key in (
        "data_dir", "xray_dir", "hysteria_dir", "cert_dir", "nginx_dir", "www", "panel_dir",
        "geo_dir", "chain_quic_dir", "wireguard_dir",
    ):
        os.makedirs(p[key], exist_ok=True)


#: `_merge` 允许的最大嵌套层数。DEFAULTS 只有 4 层, 这里给足余量; 设上限是为了
#: 让"递归"这一步永远不会变成无限深 —— 坏掉的 state.json / 备份文件不该能把
#: 面板进程推进 RecursionError。
_MERGE_MAX_DEPTH = 16


def _kind(value: object) -> str:
    """值的"种类" (bool 必须排在 int 前面, 否则 True 会被当成数字)。"""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    return type(value).__name__


def _too_deep(value: object, budget: int = _MERGE_MAX_DEPTH) -> bool:
    """这个值是否嵌套过深 (深到 json.dump 自己会 RecursionError)。

    坏文件里塞一个 8000 层的 `{"a":{"a":…}}`, `_merge` 会把它当成"未知字段"整段
    收进 state —— 之后每次 save_state 都在 json.dump 里炸掉, 面板从此**一次都存
    不了盘**。所以在收下任何值之前先量一下深度, 过深就当它不存在。
    """
    if budget <= 0:
        return isinstance(value, (dict, list))
    if isinstance(value, dict):
        return any(_too_deep(item, budget - 1) for item in value.values())
    if isinstance(value, list):
        return any(_too_deep(item, budget - 1) for item in value)
    return False


def _merge(base: dict, extra: dict, depth: int = 0) -> None:
    """把 extra 递归合并进 base, **只接受与默认值同种类**的值。

    state.json 或备份文件被外部改坏时, 直接赋值会让之后每一处 `.get()` 都 500:
      * `"reality": null`      → `None.get(...)`            (NoneType 无 get)
      * `"sessions": "abc"`    → `str.get(...)`             (**每个**已登录请求 500)
      * `"ports": [1,2,3]`     → `list["reality"]`          (TypeError)
      * `"configured": "no"`   → 字符串在布尔判断里恒为真   (门禁失效)
    这里改成"种类不匹配就保留默认值", 坏数据退化成"该字段缺失", 由各接口给出
    400 / 自愈, 而不是把整个面板打挂。
    """
    if depth > _MERGE_MAX_DEPTH:
        return
    for key, value in extra.items():
        if key in base:
            default = base[key]
            if isinstance(default, dict):
                if isinstance(value, dict):
                    _merge(default, value, depth + 1)
                continue   # null / 字符串 / 列表 → 保留默认结构
            if _kind(default) != _kind(value):
                continue   # 类型被改坏 → 保留默认值
        if _too_deep(value):
            continue       # 深到存不下盘的嵌套 → 直接丢掉
        base[key] = value


# ---------------------------------------------------------------- 引导令牌

def bootstrap_token() -> str:
    """初始化引导令牌。

    优先级: 环境变量 ZP_BOOTSTRAP_TOKEN > $ZP_HOME/data/bootstrap_token。
    两者都不存在时返回空串 — 本地开发 (dev.sh) 允许无令牌初始化;
    生产环境由 install.sh 必定写入该文件, 从而关闭「谁先打开面板谁就能
    抢注管理员」的时间窗。
    """
    env = os.environ.get("ZP_BOOTSTRAP_TOKEN", "").strip()
    if env:
        return env
    try:
        with open(paths()["bootstrap_token"], "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def write_bootstrap_token(token: str) -> None:
    """写入引导令牌 (0600)。"""
    _ensure_dirs()
    path = paths()["bootstrap_token"]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(token.strip() + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def clear_bootstrap_token() -> None:
    """作废引导令牌 (初始化成功后调用, 防止重放)。"""
    try:
        os.remove(paths()["bootstrap_token"])
    except OSError:
        pass


def initialization_traces() -> list[str]:
    """已经存在的初始化痕迹 (文件路径列表)。

    用途: setup 在没有引导令牌时据此拒绝 —— 一台**已经动过**的机器不该因为
    state.json 被删/坏而重新变成"谁先打开谁初始化"。判据刻意选那些只有初始化
    才会产生的文件 (state.json / 证书 / nginx 配置 / xray 配置), 空目录不算。
    """
    p = paths()
    seen: list[str] = []
    for path in (
        p["state"],
        p["cert_file"],
        p["cert_key"],
        p["panel_cert"],
        p["nginx_etc"],
        p["nginx_home"],
        p["xray_config"],
    ):
        if not path:
            continue
        try:
            if os.path.exists(path):
                seen.append(path)
        except OSError:  # pragma: no cover - 权限异常时当作"看不见"
            continue
    return seen


# ---------------------------------------------------------------- 状态读写

@contextlib.contextmanager
def locked():
    """读-改-写事务互斥锁。

    进程内 threading.RLock (可重入, 允许嵌套), 进程间 fcntl.flock。
    锁文件独立于 state.json, 避免 rename 让锁失效。「读 → 改 → 写」应整体
    包在 `with locked():` 内。

    嵌套调用 (同一线程第二次进入) 只复用外层的锁: flock 不能重入, 见 _LOCK_DEPTH。
    """
    with LOCK:
        depth = int(getattr(_LOCK_DEPTH, "depth", 0) or 0)
        if fcntl is None or depth > 0:
            _LOCK_DEPTH.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_DEPTH.depth = depth
            return
        _ensure_dirs()
        fd = os.open(paths()["lock"], os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _LOCK_DEPTH.depth = depth + 1
            yield
        finally:
            _LOCK_DEPTH.depth = depth
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


def lock_held_here() -> bool:
    """当前线程是否已经持有配置锁 (即正处在一次 `with locked():` 里)。

    给"收尾落盘"这类逻辑用: 持锁期间**不可能**有别的写入者 (其它线程/进程都卡在
    同一把 flock 上), 所以此刻内存里的 state 就是权威的; 反之 (锁外跑了几秒的
    后台任务) 就必须只合并自己改过的字段, 免得覆盖别人在这期间写的东西。
    """
    return int(getattr(_LOCK_DEPTH, "depth", 0) or 0) > 0


def _state_db_read(path: str):
    """从 state.db 读整份 state; 库不存在/损坏/无行返回 None (调用方决定是否报错)。"""
    if not os.path.exists(path):
        return None
    try:
        with sqlite3.connect(path) as conn:
            row = conn.execute("SELECT value FROM kv WHERE key = 'state'").fetchone()
            if row is None:
                return None
            data = json.loads(row[0])
    except (sqlite3.Error, json.JSONDecodeError, RecursionError, UnicodeDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _state_db_write(path: str, state: dict) -> None:
    """事务写 state.db (schema v1): 单行 blob, synchronous=FULL 防断电半写。"""
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute("INSERT OR REPLACE INTO kv VALUES ('state', ?)", (json.dumps(state, ensure_ascii=False),))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('db_schema', ?)", (str(DB_SCHEMA_VERSION),))
        conn.commit()
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def load_state() -> dict:
    """读状态并补齐默认结构 (v4.0.0: SQLite 主存 + JSON 镜像, 按 mtime 取新者)。

    save_state 先写 DB、再写 JSON 镜像, 故正常情况下 JSON 更新; 若进程在两写
    之间崩溃, DB 更新而 JSON 陈旧 —— mtime 判定正好取 DB。人工改 JSON 则取 JSON
    (mtime 更新)。**文件存在但读不出来时抛 StateError, 不回落 DEFAULTS** ——
    静默回落会把已初始化的面板伪装成"还没初始化", setup 引导令牌门禁随之失效 (P2-4)。
    两份都不存在 (真正的第一次启动) 才返回 DEFAULTS。
    """
    with LOCK:
        _ensure_dirs()
        state = copy.deepcopy(DEFAULTS)
        path = paths()["state"]
        db_path = paths()["state_db"]
        data = None
        use_json = os.path.exists(path) and (
            not os.path.exists(db_path) or os.path.getmtime(path) >= os.path.getmtime(db_path)
        )
        if use_json:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (json.JSONDecodeError, OSError, UnicodeDecodeError, RecursionError) as exc:
                raise StateError(
                    f"状态文件 {path} 无法读取 ({type(exc).__name__}: {exc})。"
                    "面板已进入维护态: 请先备份/修复该文件再重启面板, 不要删掉它重新初始化 "
                    "(那会丢掉全部节点凭据与设备注册)。"
                ) from exc
            if not isinstance(data, dict):
                raise StateError(
                    f"状态文件 {path} 的内容不是对象 ({type(data).__name__}), 已被外部改坏。"
                    "请恢复上一份可用备份后重启面板。"
                )
        else:
            data = _state_db_read(db_path)
            if data is None and os.path.exists(db_path):
                raise StateError(
                    f"状态库 {db_path} 无法读取, 已被外部改坏。"
                    "请恢复上一份可用备份后重启面板。"
                )
        if data is not None:
            _merge(state, data)
        state["version"] = STATE_VERSION
        ensure_audit_ids(state)
        return state


def state_from(data: dict) -> dict:
    """由外部数据构造完整 state (备份恢复用): DEFAULTS 兜底 + 递归合并 + 版本对齐。

    缺失的新字段会被自动补齐, 因此旧版本备份也能恢复。
    """
    state = copy.deepcopy(DEFAULTS)
    if isinstance(data, dict):
        _merge(state, data)
    state["version"] = STATE_VERSION
    return state


def save_state(state: dict) -> None:
    with LOCK:
        _ensure_dirs()
        state["version"] = STATE_VERSION
        state["updated_at"] = int(time.time())
        # 先写 DB (主存), 再写 JSON 镜像: 崩溃窗口里 mtime 判定会取更新的 DB。
        _state_db_write(paths()["state_db"], state)
        path = paths()["state"]
        fd, tmp = tempfile.mkstemp(
            prefix=".state.", suffix=".tmp", dir=os.path.dirname(path)
        )
        try:
            # mkstemp 从创建瞬间就是 0600，避免 rename 后再 chmod 的可见窗口。
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def atomic_write_text(path: str, text: str, mode: int = 0o600) -> None:
    """原子写一个文本文件 (临时文件 + fsync + rename)。

    为什么不能 `open(path, "w").write(...)`: 写一半崩溃 / 断电 / 磁盘满, 留下的
    就是**半个配置** —— Xray 与 Hysteria 2 读到半截 JSON/YAML 会直接拒绝启动,
    下次开机整台机器就没节点了, 而这台机器往往是用户唯一能连出去的路。rename
    在同一文件系统内是原子的, 读方看到的永远是完整的旧版或完整的新版。

    临时文件建在**目标目录里** (而不是 /tmp): 跨文件系统的 rename 会
    `OSError: [Errno 18] Invalid cross-device link` (见 geodata.atomic_install)。
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".zp-", suffix=".tmp", dir=directory)
    try:
        # mkstemp 建出来就是 0600; 需要更宽权限 (nginx 配置) 由调用方显式声明。
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)


def atomic_write_json(path: str, data: object, mode: int = 0o600) -> None:
    """原子写一份 JSON (缩进 2, 不转义非 ASCII) —— 供各配置生成器共用。"""
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", mode)


# ---------------------------------------------------------------- 审计日志
#
# 面板上的「操作记录」是运维时最有用的一块信息 (谁在什么时候改了什么)。这里做四件事:
#   1. 每条记录带**单调递增的 id** —— 面板按游标分页, 新记录不断进来也不会让翻页错位;
#   2. 动作名 → 中文名 + 分类登记在**服务端** (AUDIT_ACTIONS): 面板只负责画, 新增一个
#      动作不会留下"面板上还是一串英文代号"的尾巴;
#   3. 同一条记录在窗口内重复发生就**合并计数** —— 被扫登录失败时, 几百条一模一样的
#      login_failed 会把环形缓冲刷满, 把真正重要的操作挤出去;
#   4. 滚出缓冲区的记录落到 data/audit.log (NDJSON), 不再无声丢弃。

#: 动作 → (中文名, 分类)。分类决定面板上的筛选分组。
AUDIT_ACTIONS: dict[str, tuple[str, str]] = {
    "setup": ("初始化部署", "config"),
    "login": ("登录面板", "auth"),
    "login_failed": ("登录失败", "auth"),
    "logout": ("退出登录", "auth"),
    "logout_all": ("吊销全部会话", "auth"),
    "settings": ("修改设置", "config"),
    "network_confirm": ("保留网络变更", "config"),
    "network_rollback": ("恢复网络变更", "config"),
    "network_rollback_failed": ("网络回滚失败", "config"),
    "runtime_restore": ("恢复运行配置", "config"),
    "toggle_node": ("启停节点", "config"),
    "toggle_hopping": ("端口跳跃", "config"),
    "apply": ("重新应用配置", "config"),
    "repair": ("一键修复", "config"),
    "chain_exit": ("落地端设置", "chain"),
    "chain_add": ("接入落地端", "chain"),
    "chain_update": ("修改落地端", "chain"),
    "chain_repair_failed": ("配对更新失败", "chain"),
    "chain_repair": ("更新配对参数", "chain"),
    "chain_probe": ("落地端测速", "chain"),
    "chain_delete": ("断开落地端", "chain"),
    "chain_warmup": ("预热入口链路", "chain"),
    "chain_warmup_failed": ("链路预热失败", "chain"),
    "chain_transport": ("切换内层传输", "chain"),
    "device_pair": ("生成客户端配对码", "device"),
    "device_add": ("客户端接入", "device"),
    "device_rename": ("重命名客户端", "device"),
    "device_toggle": ("客户端总开关", "device"),
    "device_template": ("客户端分流模板", "device"),
    "device_remove": ("移除客户端", "device"),
    "wireguard_settings": ("WireGuard 设置", "config"),
    "wireguard_awg_reseed": ("重置 AmneziaWG 混淆参数", "config"),
    "wireguard_peer_add": ("新增 WireGuard 客户端", "device"),
    "wireguard_peer_update": ("修改 WireGuard 客户端", "device"),
    "wireguard_peer_remove": ("移除 WireGuard 客户端", "device"),
    "wireguard_peer_rotate": ("轮换 WireGuard 密钥", "device"),
    "wireguard_one_time": ("生成 WireGuard 一次性链接", "device"),
    "wireguard_expire": ("WireGuard 客户端到期", "device"),
    "geodata_update": ("更新 GeoIP 数据", "data"),
    "geodata_update_failed": ("GeoIP 更新失败", "data"),
    "geodata_auto": ("自动更新 GeoIP", "data"),
    "backup": ("导出备份", "data"),
    "restore": ("从备份恢复", "data"),
    "handoff_ip_mismatch": ("交接票据来源 IP 不符", "auth"),
    "update": ("升级面板", "system"),
    "renew_cert": ("证书续期", "system"),
    "audit_clear": ("清空操作记录", "data"),
}

#: 分类 → 中文名。字典顺序就是面板上筛选按钮的顺序。
AUDIT_CATEGORIES: dict[str, str] = {
    "auth": "安全",
    "config": "配置",
    "chain": "链路",
    "device": "客户端",
    "data": "数据",
    "system": "程序",
    "other": "其它",
}

#: 失败的动作: 除了 `*_failed` 这个约定, 还有这几个写法不规则的。
AUDIT_FAILING = {"login_failed", "geodata_update_failed"}

#: 不可逆 / 影响面大的动作: 面板上单独标一下, 方便回看"谁动过这一下"。
#: 设备被移除 = 那台机器上的代理立刻失效 (不能靠"再装一次"恢复), 值得单独标出来。
AUDIT_RISK = {
    "setup", "restore", "update", "logout_all", "chain_delete", "audit_clear", "device_remove",
    "wireguard_peer_remove", "wireguard_peer_rotate",
}

AUDIT_MAX = 500             # state.json 里保留的条数 (再老的滚进 audit.log)
AUDIT_COALESCE_S = 60       # 同一条记录在这个窗口内重复出现就合并计数
AUDIT_LOG_MAX = 1_000_000   # data/audit.log 超过 1 MB 时轮转一次 (audit.log.1)


def audit_log_path() -> str:
    return os.path.join(paths()["data_dir"], "audit.log")


def _archive_audit(entries: list[dict]) -> None:
    """把滚出环形的记录追加到 data/audit.log (每行一条 JSON)。

    只写不读: 面板里查的是最近 500 条, 更早的用这个文件查 (grep / 直接下载)。
    任何写失败都不能影响主流程 —— 审计是"尽量留痕", 不该让一次登录失败因为它报 500。
    """
    path = audit_log_path()
    try:
        # data 目录在正常启动时已存在; 这里补一次是为了"审计先于任何写盘"的路径
        # (例如迁移脚本 / 首次登录失败) 也能落下一条记录。
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > AUDIT_LOG_MAX:
            os.replace(path, path + ".1")
        # 审计记录里有 actor (IP / 用户名) 与失败登录的用户名: 默认 umask 下会是 0644,
        # 同机其它用户就能读到。用 os.open 明确 0600 创建 (已有文件也顺手收紧)。
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)
    except (OSError, TypeError, ValueError):
        pass


def ensure_audit_ids(state: dict) -> None:
    """给老版本留下的、没有 id 的审计记录补上序号。

    v2.6.15 之前的记录只有 ts/action/detail/actor; 没有 id 就没法按游标分页
    (新记录一进来, 按条数翻页会错位)。这里按现有顺序补号并推进 audit_seq。
    """
    entries = state.get("audit")
    if not isinstance(entries, list) or not entries:
        return
    if all(isinstance(e, dict) and int(e.get("id") or 0) > 0 for e in entries):
        return
    seq = int(state.get("audit_seq") or 0)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        own = int(entry.get("id") or 0)
        if own > seq:
            seq = own
            continue
        seq += 1
        entry["id"] = seq
    state["audit_seq"] = seq


def audit(state: dict, action: str, detail: str = "", actor: str = "") -> None:
    """追加一条审计记录 (仅改内存态, 由调用方决定何时 save_state)。"""
    entries = state.setdefault("audit", [])
    now = int(time.time())
    detail = detail[:200]
    actor = actor[:64]

    last = entries[-1] if entries else None
    if (
        isinstance(last, dict)
        and last.get("action") == action
        and last.get("detail") == detail
        and last.get("actor") == actor
        and now - int(last.get("ts") or 0) <= AUDIT_COALESCE_S
    ):
        # 同一件事在窗口内又发生了一次 (最典型的是被扫登录失败): 只加计数, 不再
        # 追加新条目 —— 否则几百条重复记录会把 500 条的缓冲刷满, 把真正的操作挤出去
        last["ts"] = now
        last["count"] = int(last.get("count") or 1) + 1
        return

    # 只在真正追加时推进 id —— 被合并掉的那次不占号, 面板上的 id 才是连续的
    seq = int(state.get("audit_seq") or 0) + 1
    state["audit_seq"] = seq
    entries.append(
        {
            "id": seq,
            "ts": now,
            "action": action[:48],
            "detail": detail,
            "actor": actor,
            "count": 1,
        }
    )
    overflow = len(entries) - AUDIT_MAX
    if overflow > 0:
        state["audit_dropped"] = int(state.get("audit_dropped") or 0) + overflow
        _archive_audit(entries[:overflow])
        del entries[:overflow]


def audit_view(entry: dict) -> dict:
    """把一条原始记录补成面板要的形态 (中文名 / 分类 / 成功与否 / 是否敏感)。"""
    action = str(entry.get("action") or "")
    label, category = AUDIT_ACTIONS.get(action, (action or "未知操作", "other"))
    return {
        "id": int(entry.get("id") or 0),
        "ts": int(entry.get("ts") or 0),
        "action": action,
        "label": label,
        "category": category,
        "detail": str(entry.get("detail") or ""),
        "actor": str(entry.get("actor") or ""),
        "count": max(1, int(entry.get("count") or 1)),
        "ok": not (action.endswith("_failed") or action in AUDIT_FAILING),
        "risk": action in AUDIT_RISK,
    }


def audit_query(
    state: dict,
    *,
    limit: int = 50,
    before: int | None = None,
    category: str = "",
    q: str = "",
    only_failed: bool = False,
) -> dict:
    """按条件取一页审计记录 (新的在前)。

    `before` 是上一页最后一条的 id (游标): 用 id 而不是 offset, 是因为分页期间
    随时可能来新记录 —— 用 offset 会让第二页里混进已看过的条目。
    `facets` 统计的是**未经筛选**的存量, 这样筛选按钮上的数字不会随着点击跳来跳去。
    """
    limit = max(1, min(int(limit or 50), 200))
    views = [
        audit_view(e) for e in state.get("audit", []) if isinstance(e, dict)
    ][::-1]

    facets: list[dict] = []
    for cid, cname in AUDIT_CATEGORIES.items():
        n = sum(1 for v in views if v["category"] == cid)
        if n:
            facets.append({"id": cid, "label": cname, "count": n})

    failed = sum(1 for v in views if not v["ok"])
    rows = views
    if category:
        rows = [v for v in rows if v["category"] == category]
    if only_failed:
        rows = [v for v in rows if not v["ok"]]
    if q:
        needle = q.lower()
        rows = [
            v
            for v in rows
            if needle
            in f"{v['action']} {v['label']} {v['detail']} {v['actor']} {v['category']}".lower()
        ]
    if before:
        rows = [v for v in rows if v["id"] < int(before)]

    page = rows[:limit]
    return {
        "entries": page,
        "total": len(rows),
        "has_more": len(rows) > len(page),
        "next_before": page[-1]["id"] if page else 0,
        "facets": facets,
        "stats": {
            "retained": len(views),
            "failed": failed,
            "dropped": int(state.get("audit_dropped") or 0),
            "max": AUDIT_MAX,
            "log": audit_log_path() if int(state.get("audit_dropped") or 0) else "",
        },
    }


RUNTIME_FIELDS = ("domain", "uuid", "ports", "reality", "xhttp", "mptcp", "nodes", "chain",
                  "trojan_password", "hysteria_password", "hysteria_hopping", "hysteria_ports",
                  "hysteria_masquerade", "hysteria_congestion", "hysteria_obfs", "geodata", "wireguard", "cert")


def configuration_revision(state: dict) -> str:
    """Stable desired configuration identity, not a telemetry/dashboard fingerprint."""
    payload = copy.deepcopy({key: state.get(key) for key in RUNTIME_FIELDS})
    geo = payload.get("geodata")
    if isinstance(geo, dict):
        for key in ("updated_at", "last_attempt", "last_error", "last_check"):
            geo.pop(key, None)
    chain = payload.get("chain") or {}
    for entry in chain.get("entries") or []:
        if isinstance(entry, dict):
            for key in ("last_probe", "last_error", "checked_at"):
                entry.pop(key, None)
    payload["device_credentials"] = sorted(
        [(d.get("id"), d.get("dataplane")) for d in (state.get("devices") or {}).get("items", [])
         if isinstance(d, dict) and not d.get("deleted") and d.get("dataplane")], key=lambda item: str(item[0]))
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def settings_revision(state: dict) -> str:
    payload = [configuration_revision(state), state.get("routing") or {}]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]
