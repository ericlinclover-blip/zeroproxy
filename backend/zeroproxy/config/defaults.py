"""运行时状态管理。. # noqa: CPY001.

所有可变参数集中保存在 $ZP_HOME/data/state.json (权限 0600)。
「修改配置 → 重新生成 → 热重载」闭环完全由这份状态驱动，
订阅 URL 恒定不变 (见 README「自动化逻辑」一节)。

并发模型: 面板是单进程 (uvicorn) + 线程池执行同步端点, 因此 `locked()`
同时提供进程内互斥 (threading) 与跨进程互斥 (fcntl.flock); 读-改-写事务
一律走 `locked()`, 避免并发端点互相覆盖状态。写盘走「临时文件 + fsync +
rename」原子替换, 断电/崩溃不会留下半个 JSON。.
.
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
#: v11: 新增 ai (AI 小核心: 遥测/影子预测开关, 数据在独立 data/ai/ai.db, 见 ai.py)
STATE_VERSION = 11
#: SQLite 存储层 schema (v4.0.0): state.db 存整份 state JSON, state.json 仍写
#: 镜像 (外部工具 / 人工编辑兼容), load_state 按 mtime 取新者。
DB_SCHEMA_VERSION = 1


class StateError(RuntimeError):
    """state.json 存在但读不出来 / 不是合法状态对象。.

    这是**必须停机**的故障, 不能回落 DEFAULTS: 回落之后 `configured` 变成 False,
    而引导令牌在初始化成功那一刻就被删掉了 (见 clear_bootstrap_token), 于是 setup
    的门禁整段被跳过 —— 谁先打开面板谁就能设置新管理员 (P2-4)。上层 (main.py)
    把它统一翻成 503「状态文件损坏」, 面板进入只读维护态而不是"像没初始化过一样"。.
    .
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
        # 现代 REALITY 服务端要求混合 key_share；显式 False 留给旧内核兼容。  # noqa: RUF003
        # 此键进入配置内容哈希，让旧设备在升级面板后能重新拉取修正后的订阅。  # noqa: RUF003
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
    # 发布资产 Ed25519 签名验证策略: 默认 enforce (强制, 验签失败拒绝升级);
    # 紧急逃生可显式切为 shadow (仅记录不拦截), 每次变更写入审计日志。
    "release_signing": {
        "mode": "enforce",
    },
    "nodes": {nid: True for nid in NODE_IDS},  # noqa: C420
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
            # 是否允许把来自其它入口机的流量再经本机默认出口转发 (A → B → C 级联; 默认关闭防环路)
            "cascade": False,
            # 多入口独立授权清单: [{id, name, uuid, hy_password, created_at}], 支持按入口单独吊销/轮换
            "grants": [],
            # QUIC 内层 (可选): 独立 UDP 端口 + 独立密码, 与主 Hysteria 2 节点互不影响
            "hy_enabled": False,
            "hy_port": 8448,
            "hy_password": "",
            "hy_sni": "",       # 客户端必须用这个 SNI (本机自签证书的 SAN 就是它)
        },
        "entries": [],
        # 多落地高可用模式 (需 >= 2 条启用中的链且已设默认出口):
        #   off       — 固定走默认出口
        #   fallback  — 默认出口故障时切到另一条已探测通过的链 (出口 IP 只在故障时变)
        #   leastPing — Xray observatory 30s 并发测速, 自动走延迟最低的健康落地
        #   leastLoad — Xray observatory 综合延迟与稳定性自动均衡并故障转移
        "failover": "off",
        # 自动故障转移触发时记录原首选出口 id (供面板提示“已自动切换”及一键恢复)
        "failover_from": "",
    },
    # 客户端设备 (手机 / 电脑 / 路由器)。每台设备一条记录, 由 devices.py 维护:
    #   items      — 已接入的设备 (设备侧持有 secret, 这里只存 sha256)
    #   pair_codes — 待使用的一次性配对码 (安装命令里带的就是它, 用完即废)
    # 设备凭自己的 secret 拉订阅 (/c/sub/{id}, Bearer 头优先、?k= 仅旧路径兼容)
    # 并轮询开关状态 (/c/report),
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
        "active_awg": False,       # 已应用协议，切换 WG/AWG 时重建接口  # noqa: RUF003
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
    # AI 中央大脑 (2026-12-26): 遥测/预测/决策记录在独立 data/ai/ai.db;
    # 白名单自动动作默认关闭 (AUC 未赢过规则基线前硬门禁拦截), 绝不碰防火墙/端口/凭据/设备。
    "ai": {
        "enabled": True,
        "auto_enabled": False,
        "auto_actions": ["switch_node", "refresh_subscription"],
        "auto_min_confidence": 0.88,
        "auto_cooldown_s": 1800,
        "preferred_node": "",
        "subscription_rev": 0,
        "hint_epoch": 0,
        "hint_mode": "",
        "hint_reason": "",
        "hint_updated_ts": 0,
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
    """home。."""
    return os.environ.get("ZP_HOME", DEFAULT_HOME)

def paths() -> dict:
    """paths。."""
    h = home()
    return {
        "home": h,
        "data_dir": f"{h}/data",
        "state": f"{h}/data/state.json",
        "state_db": f"{h}/data/state.db",
        "lock": f"{h}/data/state.lock",
        # AI 小核心 (Phase 0): 遥测/影子预测独立库 + 权重运行时覆盖位 (主本在包内)
        "ai_dir": f"{h}/data/ai",
        "ai_db": f"{h}/data/ai/ai.db",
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
        "geo_dir", "chain_quic_dir", "wireguard_dir", "ai_dir",
    ):
        os.makedirs(p[key], exist_ok=True)  # noqa: PTH103
    # P1-02: data_dir 存放 state.json / state.db / audit.log / bootstrap_token, 收紧目录权限至 0700
    with contextlib.suppress(OSError):
        os.chmod(p["data_dir"], 0o700)  # noqa: PTH101



#: `_merge` 允许的最大嵌套层数。DEFAULTS 只有 4 层, 这里给足余量; 设上限是为了
#: 让"递归"这一步永远不会变成无限深 —— 坏掉的 state.json / 备份文件不该能把
#: 面板进程推进 RecursionError。
_MERGE_MAX_DEPTH = 16


def _kind(value: object) -> str:
    """值的"种类" (bool 必须排在 int 前面, 否则 True 会被当成数字)。."""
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
    """这个值是否嵌套过深 (深到 json.dump 自己会 RecursionError)。.

    坏文件里塞一个 8000 层的 `{"a":{"a":…}}`, `_merge` 会把它当成"未知字段"整段
    收进 state —— 之后每次 save_state 都在 json.dump 里炸掉, 面板从此**一次都存
    不了盘**。所以在收下任何值之前先量一下深度, 过深就当它不存在。.
    .
    """
    if budget <= 0:
        return isinstance(value, (dict, list))
    if isinstance(value, dict):
        return any(_too_deep(item, budget - 1) for item in value.values())
    if isinstance(value, list):
        return any(_too_deep(item, budget - 1) for item in value)
    return False

def _merge(base: dict, extra: dict, depth: int = 0) -> None:
    """把 extra 递归合并进 base, **只接受与默认值同种类**的值。.

    state.json 或备份文件被外部改坏时, 直接赋值会让之后每一处 `.get()` 都 500:
      * `"reality": null`      → `None.get(...)`            (NoneType 无 get)
      * `"sessions": "abc"`    → `str.get(...)`             (**每个**已登录请求 500)
      * `"ports": [1,2,3]`     → `list["reality"]`          (TypeError)
      * `"configured": "no"`   → 字符串在布尔判断里恒为真   (门禁失效)
    这里改成"种类不匹配就保留默认值", 坏数据退化成"该字段缺失", 由各接口给出
    400 / 自愈, 而不是把整个面板打挂。.
    .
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
        base[key] = copy.deepcopy(value)  # P3-5 防共享引用串扰

__all__ = [  # noqa: RUF022
    "annotations",
    "contextlib",
    "copy",
    "hashlib",
    "json",
    "os",
    "sqlite3",
    "tempfile",
    "threading",
    "time",
    "fcntl",
    "STATE_VERSION",
    "DB_SCHEMA_VERSION",
    "StateError",
    "DEFAULT_HOME",
    "PANEL_PORT",
    "PANEL_BIND_HOST",
    "PANEL_BIND_PORT",
    "LOCK",
    "_LOCK_DEPTH",
    "SESSION_TTL",
    "MAX_SESSIONS",
    "DEFAULT_REALITY_DEST",
    "DEFAULT_REALITY_SNI",
    "LEGACY_REALITY_DEST",
    "LEGACY_REALITY_SNI",
    "WS_PATH",
    "XHTTP_PATH",
    "DEFAULT_MASQUERADE",
    "GEODATA_TTL",
    "NODES",
    "NODE_IDS",
    "NODE_BY_ID",
    "XRAY_NODE_IDS",
    "DEFAULTS",
    "home",
    "paths",
    "_ensure_dirs",
    "_MERGE_MAX_DEPTH",
    "_kind",
    "_too_deep",
    "_merge",
]
