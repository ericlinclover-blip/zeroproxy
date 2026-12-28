"""W4 防漏译守卫: 前端静态文件严格口径扫描 + 词典不变量 + 后端精选串回归.

口径是 lib/i18n.js lookup 的忠实 Python 移植:
DICT 精确键 → PATTERNS 顺序首条真翻译 (恒等式不算) → FRAGMENTS 词级兜底。
扫描对象: static/app/**/*.js (i18n-dict.js 词典本体豁免; 扫描器字符级跳过
// 与 /* */ 注释), 外加 index.html 的中文文本节点与 placeholder/title/
aria-label/alt 属性值。
模板插口 ${...} 以 "3" 占位呈现 (与 W4 审计扫描器同口径), 因此词典必须
同时覆盖插槽伪影形态 (如「隧道网段3」) —— 这是已知口径, 不是漏洞。

六道闸门:
1. 词典不变量: 规模下限、全 ^...$ 锚定、$n 引用不越捕获组、en 非空、
   DICT 无空值; DETAIL_TEMPLATES 键 ≤48 / 唯一 / zh·en 占位符集合相等。
2. 前端严格口径: 每个中文单元翻译后零 CJK 残留 (ALLOWLIST 逐条豁免)。
3. ALLOWLIST 活性: 豁免条目从扫描结果消失 = 词表腐烂, 红。
4. FRAGMENTS-only 棘轮: 词级兜底只许缩不许涨, 新增须升级为 DICT/PATTERNS。
5. 后端精选串回归: 后端下发的 UI 可达中文串全部可译净。
6. audit 调用点交叉核对: detail_code ↔ DETAIL_TEMPLATES 双射、模板占位符全部有实参。
"""

from __future__ import annotations

import ast
import json
import re
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
STATIC = BACKEND / "static"
APP = STATIC / "app"
INDEX = STATIC / "index.html"

CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
CJK_RUN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
MAX_DEPTH = 4
ATTRS = ("placeholder", "title", "aria-label", "alt")
ESC = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "`": "`"}

# 2026-12-26 W4-3 基线: DICT 2160 / PATTERNS 428 / FRAGMENTS 173。
# 下限留约 7% 回落空间: 词典涨是好事, 缩破线才是异常。
MIN_DICT_ENTRIES = 2000
MIN_PATTERN_ENTRIES = 400
MIN_FRAGMENT_ENTRIES = 160
MIN_CURATED_STRINGS = 420
MIN_DETAIL_TEMPLATES = 27
# audit() 对 detail_code 静默截断的宽度 —— 超长键会无声退化为中文回退。
CODE_MAX_LEN = 48

# 严格口径豁免 (逐条说明): 控制字形而非可译文案。
ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "app/lib/i18n.js",
        "中",
    ): "语言切换按钮字形: EN 模式下按钮显示「中」表切回中文, 非待译文案 (W3 豁免清单已含)",
}

# FRAGMENTS-only 棘轮基线 (2026-12-26 W4-3 修复后实测, 共 8 条)。
# 这些单元目前只靠词级兜底译净。只许缩不许涨 —— 新单元若只靠 FRAGMENTS
# 兜底, 要么升级为 DICT/PATTERNS 精确翻译, 要么在此登记并说明原因。
FRAGMENTS_RATCHET: frozenset[tuple[str, str]] = frozenset(
    {
        ("app/views/chain.js", "链路 3ms"),
        ("app/views/chain.js", "启用 3"),
        (
            "app/views/chain.js",
            "继续使用当前内层 3。 3 不必为了复制配对码而轮换落地端共享凭据，轮换会影响其它入口。",  # noqa: RUF001
        ),
        ("app/views/clients.js", "3 档"),
        ("app/views/status.js", "启用 3"),
        ("app/views/traffic.js", "· 自定义规则尚未保存"),
        ("app/views/traffic.js", "显示 3 / 3 条"),
        ("index.html", "升级完成"),
    },
)

# W4/W4-2 审计提取的后端 UI 可达中文串 (422 条, 全部须译净)。
_BACKEND_STRINGS: list[str] = [
    "Xray 服务",
    "Hysteria 2 服务",
    "Nginx 服务",
    "主代理",
    "AI 专线",
    "国际流媒体",
    "落地出口",
    "1h 握手 100% · 延迟 38ms",
    "规则默认顺位 (待遥测补齐)",
    "最近探测失败, 建议避让",
    "QUIC 弱网与大流媒体吞吐优先",
    "已启用链式落地, 适合高风控与固定出口业务",
    "未配置链式落地, 回退当前最稳主力节点",
    "已将主力首选节点切换为「Trojan」, 订阅代际已刷新 · 目标节点探测通过 (49ms)",
    "已回滚决策 #1, 首选节点恢复为「默认顺序」",
    "GL-MT3600BE · 本机代理响应 通过 · HTTPS 目标 通过 · 2026/12/26 14:00:00 · 已过期",
    "OpenWrt 25.12.5 · arm64 · 192.168.8.1 · 12 秒前同步",
    "dry-run (本地开发环境, 跳过服务检查)",
    "systemd 状态: active",
    "systemd 状态: failed",
    "Xray 配置",
    "配置文件不存在",
    "xray -test 通过",
    "xray -test 失败: config malformed at line 12",
    "入站与节点开关一致",
    "一致",
    "缺少入站: xray-tcp, xray-tls",
    "读取配置失败: OSError: [Errno 2] No such file",
    "GeoIP 数据",
    "配置里有 geo 分流规则但数据文件缺失 — Xray 将无法启动",
    "配置里有 geo 分流规则但数据文件缺失 — Xray 将无法启动 · 上次更新失败: HTTP 403",
    "未启用分流 (下载数据后可开启私有地址防护/广告拦截)",
    "未启用分流 (下载数据后可开启私有地址防护/广告拦截) · 上次更新失败: timeout",
    "未知来源 · 3 天前更新 · 已启用分流",
    "geoip.dat · 3 天前更新 · 数据缺失, 规则未下发",
    "geoip.dat · 3 天前更新 · 已启用分流 · 上次更新失败: timeout",
    "geoip.dat · 5 天前更新 · 数据缺失, 规则未下发 · 上次更新失败: HTTP 500",
    "TLS 证书",
    "尚未申请证书 (Trojan / WS 节点不可用)",
    "letsencrypt · 剩余 5 天 · 文件存在 · ≤7 天: 低于预警线, 请立即续期",
    "letsencrypt · 剩余 10 天 · 文件存在 · ≤14 天: 后台自动续期将接管",
    "selfsigned · 剩余 30 天 · 文件缺失",
    "端口占用",
    "无冲突",
    "被占用: 443 (nginx), 8443",
    "伪装目标可达性",
    "gateway.icloud.com:443 可连接",
    "gateway.icloud.com:443 连接失败: timed out",
    "链式落地端可达性",
    "2 条链式连接全部可达 (已停用的不计)",
    "连不上: a.example:443, b.example:8443 — 客户端连这些节点会失败",
    "链式内层 QUIC",
    "内层 QUIC 进程全部在运行",
    "未运行: chain-quic-1 — 用这条内层的链会不通 (日志在 data/chain-quic/*.log; 点「一键修复」会重新拉起)",
    "WireGuard 入站",
    "未启用",
    "本地开发环境, 跳过接口检查",
    "未安装 wireguard-tools / amneziawg-tools（wg / awg 不存在）",  # noqa: RUF001
    "未安装 iptables / nftables, 无法建立 NAT 转发",
    "wg0 不存在 — zeroproxy-wg=inactive / zeroproxy-wg-userspace=inactive; 可用方式: none wg / wg-quick 未安装",
    "wg0 不存在 — zeroproxy-wg=failed / zeroproxy-wg-userspace=inactive; 可用方式: userspace 强制用户态 (wireguard-go) · 最近日志: Feb 01 wg-quick[123]: ok",
    "wg0 不存在 — zeroproxy-wg=active / zeroproxy-wg-userspace=inactive; 可用方式: kernel AmneziaWG 内核",
    "wg0 在, 但 UDP 51820 没有监听",
    "wg0 与 UDP 51820 都在, 但未见 NAT/MASQUERADE 规则 — 客户端会显示已连接却上不了网",
    "wg0 运行中 · kernel · UDP 51820 · 2 个启用客户端",
    "wg0 运行中 (AmneziaWG 混淆) · UDP 51820 · 0 个启用客户端",
    "wg0 运行中 · UDP 51820 · 3 个启用客户端",
    "wg0 运行中 (AmneziaWG 混淆) · userspace · UDP 51820 · 1 个启用客户端",
    "链式 QUIC 证书固定",
    "自检失败: ValueError: bad state",
    "检查 state.json 的 chain 段; 这属于诊断器自身故障, 不影响代理运行",
    "3 条内层 QUIC 链路来自旧配对码, 没有落地端证书指纹: label (h:1), label2 (h:2)。它们以 insecure 方式连接, 不校验对端身份",
    "到落地端重新生成配对码, 删掉这些条目后按新码重新添加 (新码带证书指纹); 暂时不确定的话先停用这些条目, 避免继续无校验运行",
    "3 条内层 QUIC 链路都固定了落地端证书指纹",
    "本机落地端 QUIC 证书",
    "本机证书指纹可读 (abcdef0123456789ab…); 远端证书由各链路握手独立验证",
    "本机落地端证书不可用: 尚未生成",
    "重新应用配置以检查本机证书；本机证书不能用来判断远端链路的指纹是否匹配",  # noqa: RUF001
    "12/13 项通过",
    "修复后复检: 3/3 项通过",
    "修复后复检: — 项通过",
    "未登录",
    "节点不存在",
    "统计不可用 (需要 Xray 已运行)",
    "检查期间配置已变化，结果已丢弃，请重新检查",  # noqa: RUF001
    "未能找到符合安全要求 (证书<=8KB 且连通) 的可用候选伪装目标",
    "已有更新任务在进行中",
    "GeoIP 数据正在更新中 (后台自动更新或上一次任务还没结束), 请稍等再点",
    "已开始下载",
    "准备下载",
    "核对并更新 GeoIP 数据",
    "Hysteria 2 深度体检条件不足 (伪装目标或端口未配置)",
    "深度体检超时 (23s, QUIC 握手未完成)",
    "深度握手 + 真实出口往返 (gateway.icloud.com:443) 通过",
    "443 · 深度握手 + 真实出口往返 (gateway.icloud.com:443) 通过",
    " · 深度握手 + 真实出口往返 (x) 通过",
    "443 · 经落地 1.2.3.4:8443 · 深度握手 + 真实出口往返 (x) 通过",
    "深度握手失败: 未知错误 (口令/SNI/obfs 或传输层不匹配?)",
    "深度握手失败: handshake timeout (口令/SNI/obfs 或传输层不匹配?)",
    "深度握手未完成 (exit 1): unknown error",
    "隧道 + 到 example.com 的 TLS 往返成功",
    "443 · 经落地 1.2.3.4:8443 · TimeoutError: deadline (落地端不可达 / 凭据失效?)",
    "443 · TimeoutError: deadline (Reality 密钥/SNI/伪装目标 或传输层不匹配)",
    "链式节点已停用",
    "节点已关闭",
    "证书未就绪, 入站未生效",
    "xray 二进制不可用, 无法深度体检",
    "该节点不支持深度体检",
    "临时客户端启动失败 (xray 退出, 详见 journalctl -u xray)",
    "临时客户端 SOCKS 端口未就绪",
    "UDP 443 无法主动探测 (环境不支持)",
    "UDP 443 监听中",
    "UDP 443 未监听",
    "深度体检异常: ConnectionError",
    "探测异常: TimeoutError",
    "3/4 个节点深度握手成功",
    "3/4 个节点握手成功",
    "端口未配置",
    "RTT 123ms · 证书 4096B (正常)",
    "RTT 123ms · 证书 9000B (溢出 (>8KB))",
    "目标为空",
    "连接失败: timeout",
    "连不上落地端 1.2.3.4:443 — connection refused (落地端安全组/防火墙是否放行该端口?)",
    "TCP 可达 (45ms), 但本机没有 xray 二进制, 无法做链路测试",
    "没有可用的出口 IP 回显服务",
    "1.2.3.4: 回显内容不是合法 IP 地址",
    "HTTP 往返成功",
    "端口需在 1-65535 之间",
    "端口 8446 已被本机其它节点/链式条目占用, 换一个",
    "端口 8446/tcp 已被系统里其它进程占用, 换一个",
    "找不到空闲端口, 请手动指定",
    "AmneziaWG 需要 awg / awg-quick，标准 WireGuard 工具不能代替",  # noqa: RUF001
    "AmneziaWG 内核",
    "AmneziaWG 内核不可用: exec format error",
    "AmneziaWG 用户态 (amneziawg-go)",
    "AmneziaWG 内核不可用或指定用户态，但缺少 amneziawg-go / TUN",  # noqa: RUF001
    "强制内核模式, 但 wg / wg-quick 未安装",
    "强制内核模式, 但内核无法创建 WireGuard 接口: err",
    "强制用户态 (wireguard-go)",
    "强制用户态, 但缺少 wireguard-go 或 /dev/net/tun (容器需要 --device /dev/net/tun 并允许 TUN)",
    "内核不可用 (err); 自动改用 wireguard-go",
    "内核不支持 WireGuard (err); 且没有可用的 wireguard-go / TUN。这是容器或受限内核最常见的失败原因。",
    "wg / wg-quick 未安装",
    "用户名需为 2-32 位字母/数字/_-.",
    "密码长度需 12-128 位",
    "新密码不能和当前密码相同",
    "用户名改为 admin2",
    "密码已更新",
    "没有需要修改的内容",
    "请先升级路由器客户端至支持分阶段诊断的版本",
    "没有匹配的记录 (换个分类或关键字试试)",
    "下一步：",  # noqa: RUF001
    "预览修复计划，执行后复检",  # noqa: RUF001
    "检查对应网络或服务后重新诊断",
    "修复完成, 全部检查通过",
    "已重新生成配置, 仍有项目需要人工检查",
    "WireGuard 配置",
    "添加 WireGuard 客户端",
    "更新 WireGuard 客户端",
    "移除 WireGuard 客户端",
    "轮换 WireGuard 密钥",
    "客户端不存在",
    "请先启用 WireGuard",
    "有效期需在 0-3650 天之间 (0 = 永久)",
    "链接无效、已使用或已过期",
    "Jmin 不能大于 Jmax",
    "Jc (垃圾包数)",
    "Jmin (垃圾包下限)",
    "Jmax (垃圾包上限)",
    "S1 (握手发起填充)",
    "S2 (握手响应填充)",
    "H1 (握手发起 Header)",
    "H2 (握手响应 Header)",
    "H4 (数据传输 Header)",
    "已有 WireGuard 客户端时不能改隧道网段 — 客户端地址会全部失效",
    "Endpoint 需为域名或 IP (留空表示使用面板域名)",
    "轮换 WireGuard 密钥 · 旧配置已失效",
    "更新 WireGuard 客户端 · 运行配置已恢复",
    "更新 WireGuard 客户端 · 运行配置恢复失败，请执行修复: boom",  # noqa: RUF001
    "更新 WireGuard 客户端 · 失败已回滚",
    "异常: ValueError: bad",
    "UDP 51820 已被 Hysteria 2 占用, 请换一个端口",
    "密钥长度应为 32 字节",
    "Jc 必须是整数",
    "Jc 取值必须在 0 ~ 1000 之间",
    "AllowedIPs 不是合法网段: abc",
    "DNS 不是合法 IP: x",
    "客户端数量已达上限 (64)",
    "已生成 (AmneziaWG 混淆) · 2/6 个客户端启用 · 1.2.3.4:51820",
    "已生成 · 2/6 个客户端启用 · (尚未确定地址)",
    "已生成SAMPLE · SAMPLE/SAMPLE 个客户端启用 · SAMPLE",
    "WireGuard 工具安装失败: apt 不可用",
    "本机没有 apt-get, 请手动安装: wireguard-tools",
    "wg0 已存在且不是本面板管理的接口, 未做改动 (公钥 abc123…)",
    "wg0 无法拆除: busy",
    "停用 wg0 失败: err",
    "切换运行方式时停止 wg0 失败: err",
    "切换 WireGuard/AWG 协议失败: err",
    "nginx 重启失败: err",
    "nginx 重载失败: err",
    "nginx 启动失败: err",
    "nginx 重启后 wg0 仍未建立",
    "WireGuard 重启成功 (AmneziaWG 混淆) · 2 个客户端 · OK",
    "WireGuard 重载成功 · 1 个客户端 · OK",
    "WireGuard 启动成功 (AmneziaWG 混淆) · userspace · 3 个客户端 · OK",
    "服务未运行（wireguard inactive）",  # noqa: RUF001
    "WireGuard 配置正在应用，请稍后重试",  # noqa: RUF001
    "密钥不是字符串",
    "密钥为空",
    "密钥不是合法 base64",
    "端口必须在 1-65535 之间",
    "WireGuard 隧道网段目前只支持 IPv4",
    "网段前缀需在 /16 - /29 之间",
    "网段格式无效 (示例: 10.66.66.0/24)",
    "这里需要 IPv6 网段",
    "IPv6 网段前缀需在 /64 - /120 之间",
    "IPv6 网段格式无效 (示例: fd66:66:66::/64)",
    "MTU 需在 1280-1500 之间 (WireGuard 默认 1420)",
    "Keepalive 需在 0-65535 秒之间",
    "运行方式只能是 auto / kernel / userspace",
    "AllowedIPs 不能为空",
    "客户端协议与服务端不一致：AWG 混淆开启时请使用 AWG 配置；标准 WireGuard/GL.iNet 兼容模式需先关闭服务端混淆",  # noqa: RUF001
    "AWG 的 H1~H4 必须是互不相同的正整数",
    "已有启用的标准 WireGuard 兼容设备，请先停用兼容设备或关闭 AWG 混淆",  # noqa: RUF001
    "隧道地址池已满，请换一个更大的网段",  # noqa: RUF001
    "IPv6 隧道地址池已满",
    "已停用 WireGuard (wg0 已拆除)",
    "本地开发环境: 配置已生成, 不启动内核接口",
    "未安装 wireguard-tools / amneziawg-tools（启用时会自动尝试安装）",  # noqa: RUF001
    "本地开发环境没有 wg / wg-quick（生产机会自动安装）",  # noqa: RUF001
    "wireguard-tools 已就绪",
    "amneziawg-tools 已就绪",
    "wireguard-go 可用",
    "wireguard-go 未安装",
    "amneziawg-go 可用",
    "用户态 WireGuard 需要 wireguard-go 与 /dev/net/tun; 容器请确认已映射 /dev/net/tun 并允许 TUN",
    "ip link add 失败",
    "(AmneziaWG 混淆)",
    "(尚未确定地址)",
    "本机还没有域名 / IP, 无法生成配对码",
    "本机地址 1.2.3.4 不是域名或 IPv4 —— 配对码里放不下 IPv6 地址, 请给落地端一个域名 (或在面板里改用 IPv4 重新初始化)",
    "配对码为空: 请到落地服务器面板「链式代理 → 作为落地端」复制配对码",
    "配对码格式不对 (应以 ZPC1~ 开头); 请整段复制, 别只复制一部分",
    "配对码校验和不匹配 (复制时被截断或改动了), 请重新复制",
    "配对码内容损坏 (不是一份参数), 请重新复制",
    "配对码内容损坏 (base64 解不开), 请重新复制一次",
    "配对码内容损坏 (不是合法 JSON), 请重新复制",
    "配对码内容损坏 (缺少落地参数), 请重新复制",
    "配对码版本不认识 (可能来自更新版本的面板), 请升级本机程序后重试",
    "配对码版本字段不合法 (可能来自更新版本的面板), 请升级本机程序后重试",
    "配对码里的 UUID 不合法 (需要标准 UUID 格式)",
    "配对码里的 shortId 不合法 (应为不超过 16 位、长度为偶数的十六进制)",
    "配对码里的 Reality 公钥长度不对 (应为 32 字节 X25519 公钥)",
    "配对码里的 Reality 公钥不合法 (base64url 解不开)",
    "配对码里的 QUIC 密码为空, 请重新复制",
    "配对码里的 QUIC 证书指纹不合法 (需要 64 位十六进制 SHA-256)",
    "配对码里的端口不合法",
    "配对码里的 QUIC 端口不合法",
    "配对码里的落地地址不合法: (空)",
    "配对码里的端口不合法: abc",
    "配对码里的伪装 SNI 不合法: x",
    "配对码里的 flow 不支持: x",
    "配对码里的 QUIC 端口不合法: x",
    "配对码里的 QUIC SNI 不合法: x",
    "这条链缺 QUIC 凭据 (落地端的配对码是旧格式), 重新复制一次配对码即可",
    "本机没有 hysteria 二进制, 无法测试 QUIC 内层",
    "无需预热 (本机没有开着的 Reality 入口)",
    "本机没有 xray 二进制, 跳过预热",
    "临时 QUIC 客户端启动失败",
    "链路不通 (Reality 公钥 / shortId / SNI 任一不匹配都会这样): err",
    "内层 QUIC 客户端的 SOCKS 端口没就绪 (落地端没开 QUIC 内层 / 配对码已作废 / UDP 端口没放行?)",
    "内层 QUIC 客户端启动失败 (缺少 hysteria 二进制? 端口被占?) (落地端没开 QUIC 内层 / 配对码已作废 / UDP 端口没放行?)",
    "QUIC 内层通了但读不到出口 IP (落地端 UDP 端口 / 密码不匹配?): err",
    "入口没在监听 (0.0.0.0:1234)",
    "预热异常: err",
    "链路通, 落地出口 IP 1.2.3.4",
    "QUIC 内层通, 落地出口 IP 1.2.3.4",
    "读到出口 IP 1.2.3.4",
    "chain-1 ↘ 预算用尽",
    "端口 SAMPLE 已被本机其它节点/链式条目占用, 换一个",
    "SAMPLE 条链式连接全部可达 (已停用的不计)",
    "不支持的内层传输: x",
    "不支持的操作: x",
    "这份配对码里没有 QUIC 凭据，请到落地端开启内层 QUIC 后复制新码",  # noqa: RUF001
    "配对码缺少有效 QUIC 证书指纹，请升级落地端后复制带证书指纹的新码",  # noqa: RUF001
    "本机没有 hysteria 二进制，用不了 QUIC 内层",  # noqa: RUF001
    "本机没有 hysteria 二进制, 用不了 QUIC 内层",
    "请先完成初始化",
    "本机 Reality 密钥未就绪, 请先在「高级设置 → 保存并应用」生成",
    "关闭落地端 (入站已下线, 配对码作废且不会复用)",
    "配对码指向的是本机自己的端口, 落地端应当是另一台服务器",
    "配对码指向本机自己的端口，落地端应为另一台服务器",  # noqa: RUF001
    "这个落地端已被另一项操作添加，请刷新列表后使用现有条目",  # noqa: RUF001
    "链式条目不存在",
    "这个落地端已经由其它条目使用",
    "链式条目已被删除",
    "验证期间条目配置已变化，请刷新后重新配对",  # noqa: RUF001
    "这个落地端已被其它操作添加，原条目保留",  # noqa: RUF001
    "恢复原配对参数",
    "探测期间链路配置已变化，结果已丢弃，请重新验证",  # noqa: RUF001
    "落地端当前就是关闭的",
    "落地端已是最新状态",
    "放行落地端端口",
    "放行落地端 QUIC 端口 (UDP)",
    "链路测试没通过",
    "指定的本机端口在探测期间已被占用，请选择其它端口",  # noqa: RUF001
    "放行中转入站端口",
    "该链式节点已停用, 先启用再设为默认出口",
    "配对应用失败，恢复原凭据",  # noqa: RUF001
    "已恢复原配对参数并重新应用",
    "原配对参数已恢复，但服务恢复失败，请查看诊断",  # noqa: RUF001
    "生成新的专用凭据",
    "轮换凭据 (旧配对码立即作废)",
    "开放内层 QUIC (Hysteria 2)",
    "关闭内层 QUIC",
    "QUIC 专用密码已生成",
    "QUIC 密码已轮换",
    "QUIC 端口",
    "落地端端口",
    "内层 QUIC",
    "内层 Reality",
    "设为默认出口 (本机 Xray 节点与 Hysteria 2 改走它)",
    "取消默认出口",
    "内层改为 QUIC (Hysteria 2)",
    "内层改回 Reality",
    "Brutal 已关闭 (回到 BBR)",
    "链路不通",
    "强制添加链路 (出网未验证)",
    "链路测试 (真实出口往返)",
    "QUIC 端口需在 1-65535 之间",
    "这条链来自旧版 QUIC 配对码, 没有落地端证书指纹 (无法校验对端身份); 请让落地端升级后重新生成配对码, 删掉这条再按新码接一次",
    "这条链的配对码里没有 QUIC 凭据 (落地端当时没开内层 QUIC); 请让落地端打开后用新配对码重新接一次",
    "这条链来自旧版 QUIC 配对码, 缺少证书指纹; 请让落地端升级并重新生成配对码后再接一次",
    "条目已被其它操作修改，未覆盖并发更改，请核对实际配置",  # noqa: RUF001
    "原落地已被其它条目使用，请核对实际配置",  # noqa: RUF001
    "更新配对参数",
    "链路测速",
    "名称改为「test」",
    "落地端端口 8443",
    "QUIC 端口 443",
    "这个落地端已经连过了 (1.2.3.4:443); 要换凭据请使用该条目的「更新配对码」",
    "本机找不到空闲的回环端口给 QUIC 客户端: none",
    "更新配对参数 · 恢复原配对参数",
    "链路测速 · 1.2.3.4",
    "新配对码验证失败，原条目保留: err",  # noqa: RUF001
    "原配对参数已恢复，但服务恢复异常: err",  # noqa: RUF001
    "QUIC 内层证书生成失败: err",
    "Brutal 带宽 100 Mbps (重启内核生效)",
    "端口 8443/udp 已被系统里其它进程占用, 换一个",
    "已重载 (80 端口 ACME 校验路径已就绪)",
    "安装命令里不能出现引号 / 反引号 / 美元 / 换行",
    "核心升级进行中，请在任务结束后修改配置",  # noqa: RUF001
    "不支持的确认时限，请刷新页面后重试",  # noqa: RUF001
    "配置已被其他操作修改，请刷新并核对后重试",  # noqa: RUF001
    "配置任务启动失败",
    "任务不存在或已过期",
    "面板进程已重启，任务结果待确认；请核对实际状态，不会自动重复执行",  # noqa: RUF001
    "Let's Encrypt 申请失败 (域名未解析? 80 端口未开放?)。域名部署需要受信任证书，请留在当前初始化页重试",  # noqa: RUF001
    "Let's Encrypt 申请失败：Certbot 未安装，请安装 certbot 后重试。域名部署需要受信任证书，请留在当前初始化页重试",  # noqa: RUF001
    "Let's Encrypt 申请失败：timeout。日志：/var/log/letsencrypt/letsencrypt.log。域名部署需要受信任证书，请留在当前初始化页重试",  # noqa: RUF001
    "Let's Encrypt 申请失败：timeout。日志：/var/log/letsencrypt/letsencrypt.log",  # noqa: RUF001
    "nginx 重载失败: err",
    "WireGuard 事务异常: err",
    "补偿异常: err",
    "设备数已达上限 (64), 请先移除不用的客户端",
    "优选伪装: gateway.icloud.com (443)",
    "配置里有 geo 分流规则但数据文件缺失 — Xray 将无法启动· 上次更新失败: HTTP 403",
    "未启用分流 (下载数据后可开启私有地址防护/广告拦截)· 上次更新失败: timeout",
    "密码长度需 SAMPLE-SAMPLE 位",
    "SAMPLE/SAMPLE 项通过",
    "SAMPLE/SAMPLE 个节点深度握手成功",
    "SAMPLE/SAMPLE 个节点成功",
    "SAMPLE/SAMPLE 个节点握手成功",
    "UDP SAMPLE 无法主动探测 (环境不支持)",
    "letsencrypt · 剩余 SAMPLE 天 · 文件存在",
    "selfsigned · 剩余 SAMPLE 天 · 文件缺失",
    "SAMPLE 条内层 QUIC 链路都固定了落地端证书指纹",
    "端口 SAMPLE/tcp 已被系统里其它进程占用, 换一个",
    "安装请求标识无效",
    "设备凭据已变更，请重新生成安装命令",  # noqa: RUF001
    "配对码无效或已过期, 请回面板重新生成安装命令",
    "未知操作",
    "异常:",
    "· 运行配置恢复失败，请执行修复:",  # noqa: RUF001
    "已被 Hysteria 2 占用, 请换一个端口",
    "。域名部署需要受信任证书，请留在当前初始化页重试",  # noqa: RUF001
    "nginx 重载失败:",
    "WireGuard 事务异常:",
    "补偿异常:",
    "优选伪装:",
    "项通过",
    "天前更新 ·",
    "条链式连接全部可达 (已停用的不计)",
    "· 上次更新失败:",
    "数据缺失, 规则未下发",
    "设备数已达上限 (",
    "), 请先移除不用的客户端",
    "QUIC 端口 443 已被本机其它节点/链式条目占用, 换一个",
    "mychain 设为默认出口 (本机 Xray 节点与 Hysteria 2 改走它)",
    "mychain 取消默认出口",
    "WireGuard 配置 · WireGuard 未启用 (本地开发跳过服务操作)",
    "WireGuard 配置 · 本地开发跳过服务操作",
    "zeroproxy-wg 重启后 wg0 仍未建立",
    "zeroproxy-wg 重载后 wg0 仍未建立",
    "zeroproxy-wg-userspace 启动后 wg0 仍未建立",
    "重启",
    "启动",
    "重载",
    "切换 WireGuard/AWG 协议失败:",
    "(落地端没开 QUIC 内层 / 配对码已作废 / UDP 端口没放行?)",
    "· 最近日志:",
    "配对码里的落地地址不合法:",
    "配对码里的端口不合法:",
    "配对码里的伪装 SNI 不合法:",
    "配对码里的 flow 不支持:",
    "配对码里的 QUIC 端口不合法:",
    "配对码里的 QUIC SNI 不合法:",
    "更新配对参数 ·",
    "链路测速 ·",
    "连不上落地端",
    "新配对码验证失败，原条目保留:",  # noqa: RUF001
    "原配对参数已恢复，但服务恢复异常:",  # noqa: RUF001
    "不支持的内层传输:",
    "不支持的操作:",
    "QUIC 内层证书生成失败:",
    "本机找不到空闲的回环端口给 QUIC 客户端:",
    "链路不通 (Reality 公钥 / shortId / SNI 任一不匹配都会这样):",
    "QUIC 内层通了但读不到出口 IP (落地端 UDP 端口 / 密码不匹配?):",
    "本机落地端证书不可用:",
    "链路通, 落地出口 IP",
    "QUIC 内层通, 落地出口 IP",
    "读到出口 IP",
    "预热异常:",
    "↘ 预算用尽",
    "wireguard-tools 已就绪 · amneziawg-tools 已就绪 · wireguard-go 可用 · amneziawg-go 可用",
    "wireguard-tools 已就绪 · wireguard-go 未安装",
    "SAMPLE 设为默认出口 (本机 Xray 节点与 Hysteria 2 改走它)",
    "SAMPLE 取消默认出口",
    "SAMPLE SAMPLE后 wg0 仍未建立",
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _strip_js_comments(blob: str) -> str:
    return "\n".join(line for line in blob.splitlines() if not line.lstrip().startswith("//"))


@cache
def _load_dict_parts() -> tuple[
    dict[str, str],
    list[dict[str, str]],
    dict[str, str],
    list[tuple[re.Pattern[str], str]],
]:
    """解析 i18n-dict.js 的 DICT / PATTERNS / FRAGMENTS 三段并预编译正则。."""
    src = (APP / "lib" / "i18n-dict.js").read_text(encoding="utf-8")

    def blob(a: str, b: str) -> str:
        return src.split(a, 1)[1].split(b, 1)[0]

    dct = json.loads(
        _strip_js_comments(blob("export const DICT = Object.freeze(", "\n});"))
        .strip()
        .rstrip(",")
        + "}",
    )
    pats = json.loads(
        "["
        + _strip_js_comments(blob("export const PATTERNS = Object.freeze([", "\n]);"))
        .strip()
        .rstrip(",")
        + "]",
    )
    frags = json.loads(
        _strip_js_comments(blob("export const FRAGMENTS = Object.freeze(", "\n});"))
        .strip()
        .rstrip(",")
        + "}",
    )
    compiled = [(re.compile(p["src"]), p["en"]) for p in pats]
    return dct, pats, frags, compiled


@cache
def _load_detail_templates() -> list[tuple[str, str, str]]:
    """解析 DETAIL_TEMPLATES 条目表: (key, zh, en)。条目一行一个; 格式变化即红。."""
    src = (APP / "lib" / "i18n-dict.js").read_text(encoding="utf-8")
    blob = src.split("export const DETAIL_TEMPLATES = Object.freeze({", 1)[1].split("\n});", 1)[0]
    entry = re.compile(r'^\s{2}(\w+): \{ zh: "(.*?)", en: "(.*?)" \},?$')
    out: list[tuple[str, str, str]] = []
    for line in blob.splitlines():
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        m = entry.match(line)
        if m is None:
            msg = f"DETAIL_TEMPLATES 条目格式变化 (多行?): {line[:60]!r}"
            raise ValueError(msg)
        out.append((m.group(1), m.group(2), m.group(3)))
    return out


def _expand(tmpl: str, m: re.Match[str], depth: int) -> str:
    """把 PATTERNS 模板里的 $n 换成捕获组内容; 捕获组递归 lookup (MAX_DEPTH 封顶)。."""

    def repl(match: re.Match[str]) -> str:
        idx = int(match.group(1))
        try:
            cap = m.group(idx)
        except IndexError:
            cap = None
        if not cap:
            return ""
        if depth >= MAX_DEPTH:
            return cap
        r = _lookup(cap, depth + 1)
        return cap if r is None else r[1]

    return re.sub(r"\$(\d)", repl, tmpl)


def _lookup(n: str, depth: int = 0) -> tuple[str, str] | None:
    """i18n.js lookup 的忠实移植: 返回 (种类, 译果) 或 None。.

    种类: dict / pattern / pattern-identity / fragments。
    """
    dct, _pats, frags, compiled = _load_dict_parts()
    if n in dct:
        return ("dict", dct[n])
    fallback: tuple[str, str] | None = None
    for rx, tmpl in compiled:
        m = rx.search(n)
        if not m:
            continue
        out = _expand(tmpl, m, depth)
        if out != n:
            return ("pattern", out)
        if fallback is None:
            fallback = ("pattern-identity", out)
    fb = CJK_RUN.sub(lambda mo: frags.get(mo.group(0), mo.group(0)), n)
    if fb != n:
        return ("fragments", fb)
    return fallback


class _TextCollector(HTMLParser):
    """index.html 中文文本节点与属性收集器 (script/style 内容跳过)。."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.units: list[str] = []
        self.attrs: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        for key, value in attrs:
            if value and CJK.search(value) and key in ATTRS:
                self.attrs.append(value)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and CJK.search(data):
            self.units.append(data)


def _extract_literals(src: str) -> list[tuple[str, str, int]]:  # noqa: C901, PLR0912, PLR0915
    """扫描 JS 源, 提取含 CJK 的字符串/模板字面量: (kind, text, line)。.

    kind="str" 为引号串, "tpl" 为模板串 (${"..."} 插口以 NUL 分隔)。
    跳过 // 与 /* */ 注释; 按前导符号启发式跳过正则字面量。
    """
    out: list[tuple[str, str, int]] = []
    i, n = 0, len(src)
    line = 1
    last_sig = ""
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    line += 1
                i += 1
            i += 2
            continue
        if c == "/" and last_sig in "(,=:[!&|?{};+-*%~^<>\n":
            j, in_class, ok = i + 1, False, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    ok = True
                    break
                j += 1
            if ok:
                i = j + 1
                last_sig = "/"
                continue
        if c in "\"'":
            q, j, buf = c, i + 1, []
            while j < n:
                if src[j] == "\\":
                    nxt = src[j + 1] if j + 1 < n else ""
                    buf.append(ESC.get(nxt, nxt))
                    j += 2
                    continue
                if src[j] == q:
                    break
                if src[j] == "\n":
                    buf.append(" ")
                    line += 1
                else:
                    buf.append(src[j])
                j += 1
            if CJK.search("".join(buf)):
                out.append(("str", "".join(buf), line))
            i = j + 1
            last_sig = q
            continue
        if c == "`":
            j, buf, segs = i + 1, [], []
            while j < n:
                if src[j] == "\\":
                    nxt = src[j + 1] if j + 1 < n else ""
                    buf.append(ESC.get(nxt, nxt))
                    j += 2
                    continue
                if src[j] == "\n":
                    line += 1
                    buf.append(" ")
                    j += 1
                    continue
                if src[j] == "$" and j + 1 < n and src[j + 1] == "{":
                    segs.append("".join(buf))
                    buf = []
                    k, brace = j + 2, 1
                    while k < n and brace:
                        if src[k] == "{":
                            brace += 1
                        elif src[k] == "}":
                            brace -= 1
                        elif src[k] == "\n":
                            line += 1
                        elif src[k] in "\"'`":
                            qq = src[k]
                            k += 1
                            while k < n and src[k] != qq:
                                if src[k] == "\\":
                                    k += 1
                                k += 1
                        k += 1
                    j = k
                    continue
                if src[j] == "`":
                    break
                buf.append(src[j])
                j += 1
            segs.append("".join(buf))
            text = "\x00".join(segs)
            if CJK.search(text):
                out.append(("tpl", text, line))
            i = j + 1
            last_sig = "`"
            continue
        last_sig = c
        i += 1
    return out


def _units_of(kind: str, text: str) -> list[str]:
    """把一个含 CJK 的字面量拆成归一化后的可译单元 (模板插口以 "3" 占位)。."""
    shaped = text.replace("\x00", "3") if kind == "tpl" else text
    if "<" in shaped:
        cc = _TextCollector()
        try:
            cc.feed(shaped)
        except Exception:  # noqa: BLE001  # 畸形标签退回整串判定
            cc.units = [shaped] if CJK.search(shaped) else []
        units = cc.units + cc.attrs
    elif CJK.search(shaped):
        units = [shaped]
    else:
        units = []
    return [_norm(u) for u in units if _norm(u) and CJK.search(u)]


@cache
def _scan_frontend() -> list[tuple[str, int, str, str | None, str | None]]:
    """全量扫描前端单元并逐条 lookup。.

    返回 (相对路径, 行号, 单元, 解析种类, 译果); 种类/译果为 None 表示未解析。
    """
    rows: list[tuple[str, int, str, str | None, str | None]] = []
    for f in sorted(APP.rglob("*.js")):
        if f.name == "i18n-dict.js":
            continue
        rel = f.relative_to(STATIC).as_posix()
        for kind, text, line in _extract_literals(f.read_text(encoding="utf-8")):
            for u in _units_of(kind, text):
                r = _lookup(u)
                rows.append((rel, line, u, r[0] if r else None, r[1] if r else None))
    cc = _TextCollector()
    cc.feed(INDEX.read_text(encoding="utf-8"))
    for u in sorted(set(cc.units + cc.attrs)):
        u2 = _norm(u)
        if not u2 or not CJK.search(u2):
            continue
        r = _lookup(u2)
        rows.append(("index.html", 0, u2, r[0] if r else None, r[1] if r else None))
    return rows


def test_dict_patterns_invariants() -> None:  # noqa: D103
    dct, pats, frags, compiled = _load_dict_parts()
    assert len(dct) >= MIN_DICT_ENTRIES  # noqa: S101
    assert len(pats) >= MIN_PATTERN_ENTRIES  # noqa: S101
    assert len(frags) >= MIN_FRAGMENT_ENTRIES  # noqa: S101
    assert len(compiled) == len(pats)  # noqa: S101
    for p in pats:
        src = p["src"]
        # 全串锚定是 lookup 等价性的前提 (JS match vs Python search 不分歧)。
        assert src.startswith("^")  # noqa: S101
        assert src.endswith("$")  # noqa: S101
        groups = re.compile(src).groups
        refs = {int(m) for m in re.findall(r"\$(\d)", p["en"])}
        assert refs <= set(range(1, groups + 1))  # noqa: S101
        assert p["en"].strip()  # noqa: S101
    # lookup 的 DICT `in` 语义依赖非空值; 空值键会让两侧口径分歧。
    assert all(v for v in dct.values())  # noqa: S101
    tpls = _load_detail_templates()
    keys = [t[0] for t in tpls]
    assert len(tpls) >= MIN_DETAIL_TEMPLATES  # noqa: S101
    # JS 对象字面量重复键会静默吞掉先写的 —— 条目必须唯一。
    assert len(keys) == len(set(keys))  # noqa: S101
    for key, zh, en in tpls:
        assert len(key) <= CODE_MAX_LEN  # noqa: S101
        assert zh.strip()  # noqa: S101
        assert en.strip()  # noqa: S101
        # 双语占位符集合不一致 = 一侧必然渲染出字面量 {x}。
        zh_ph = set(re.findall(r"\{(\w+)\}", zh))
        en_ph = set(re.findall(r"\{(\w+)\}", en))
        assert zh_ph == en_ph  # noqa: S101


def test_frontend_units_strict_english() -> None:  # noqa: D103
    bad: list[str] = []
    for rel, line, u, kind, val in _scan_frontend():
        if (rel, u) in ALLOWLIST:
            continue
        if kind is None or val is None or CJK.search(val):
            bad.append(f"{rel}:{line} {u!r} [{kind}→{(val or '')[:60]}]")
    assert not bad, f"{len(bad)} 处未译净:\n" + "\n".join(bad[:40])  # noqa: S101


def test_allowlist_entries_still_present() -> None:  # noqa: D103
    seen = {(rel, u) for rel, _line, u, _kind, _val in _scan_frontend()}
    stale = [key for key in ALLOWLIST if key not in seen]
    assert not stale, f"豁免条目从扫描结果消失 (词表腐烂?): {stale}"  # noqa: S101


def test_fragments_only_ratchet() -> None:  # noqa: D103
    cur = {(rel, u) for rel, _line, u, kind, _val in _scan_frontend() if kind == "fragments"}
    grown = cur - FRAGMENTS_RATCHET
    assert not grown, (  # noqa: S101
        "FRAGMENTS-only 增长 (应升级为 DICT/PATTERNS 或登记棘轮): "
        + str(sorted(grown))
    )


def test_backend_curated_strings_translated() -> None:  # noqa: D103
    assert len(_BACKEND_STRINGS) >= MIN_CURATED_STRINGS  # noqa: S101
    bad: list[str] = []
    for s in _BACKEND_STRINGS:
        r = _lookup(s)
        if r is None or CJK.search(r[1]):
            bad.append(f"{s!r} → {(r[1] if r else None)!r}")
    assert not bad, f"{len(bad)} 条后端串未译净:\n" + "\n".join(bad[:40])  # noqa: S101
class _AuditSiteCollector(ast.NodeVisitor):
    """audit() 结构化调用点收集器: code 字面量/三元、params 实参键; ** 展开经同文件 Name→dict 赋值归并。."""

    def __init__(self) -> None:
        self.sites: list[tuple[int, str, set[str] | None]] = []
        self.unresolved: list[str] = []
        self.assigns: dict[str, ast.expr] = {}
    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:
            if isinstance(t, ast.Name):
                self.assigns[t.id] = node.value
        self.generic_visit(node)
    def _const_strs(self, node: ast.expr) -> list[str] | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.IfExp):
            a = self._const_strs(node.body)
            b = self._const_strs(node.orelse)
            if a is not None and b is not None:
                return a + b
        return None
    def _dict_keys(self, node: ast.expr) -> set[str] | None:
        if not isinstance(node, ast.Dict):
            return None
        out: set[str] = set()
        for k in node.keys:
            if k is None:
                return None
            cs = self._const_strs(k)
            if cs is None:
                return None
            out.update(cs)
        return out
    def visit_Call(self, node: ast.Call) -> None:  # noqa: C901, PLR0912
        fn = node.func
        if (isinstance(fn, ast.Attribute) and fn.attr == "audit") or (
            isinstance(fn, ast.Name) and fn.id == "audit"
        ):
            codes: list[str] = []
            params: set[str] | None = None
            for kw in node.keywords:
                if kw.arg == "detail_code":
                    cs = self._const_strs(kw.value)
                    if cs is None:
                        self.unresolved.append(f"{node.lineno}: detail_code 非字面量")
                    else:
                        codes.extend(cs)
                elif kw.arg == "detail_params":
                    params = self._dict_keys(kw.value)
                    if params is None and isinstance(kw.value, ast.Name):
                        val = self.assigns.get(kw.value.id)
                        if isinstance(val, ast.Dict):
                            params = self._dict_keys(val)
                    if params is None:
                        self.unresolved.append(f"{node.lineno}: detail_params 非字面量")
                elif kw.arg is None:
                    name = kw.value.id if isinstance(kw.value, ast.Name) else None
                    val = self.assigns.get(name) if name else None
                    if not isinstance(val, ast.Dict):
                        self.unresolved.append(f"{node.lineno}: **{name or '?'} 无法静态解析")
                        continue
                    for k, v in zip(val.keys, val.values, strict=True):
                        if k is None:
                            # 嵌套 ** 展开: 键集不可静态确定, 记盲点而非静默跳过。
                            self.unresolved.append(
                                f"{node.lineno}: **{name or '?'} 内嵌套 ** 展开",
                            )
                            continue
                        kc = self._const_strs(k)
                        if kc is None:
                            self.unresolved.append(
                                f"{node.lineno}: **{name or '?'} 的键非字面量",
                            )
                            continue
                        if kc[0] == "detail_code":
                            cs = self._const_strs(v)
                            if cs is None:
                                self.unresolved.append(f"{node.lineno}: spread detail_code 非字面量")
                            else:
                                codes.extend(cs)
                        elif kc[0] == "detail_params":
                            pk = self._dict_keys(v)
                            if pk is not None:
                                params = pk if params is None else params | pk
            for c in codes:
                self.sites.append((node.lineno, c, params))
        self.generic_visit(node)
def test_audit_codes_match_detail_templates() -> None:  # noqa: D103
    tpl_ph: dict[str, set[str]] = {}
    for key, zh, en in _load_detail_templates():
        tpl_ph[key] = set(re.findall(r"\{(\w+)\}", zh)) | set(re.findall(r"\{(\w+)\}", en))
    codes: set[str] = set()
    sites: list[tuple[str, int, str, set[str] | None]] = []
    unresolved: list[str] = []
    for f in sorted((BACKEND / "zeroproxy").rglob("*.py")):
        collector = _AuditSiteCollector()
        collector.visit(ast.parse(f.read_text(encoding="utf-8"), filename=str(f)))
        for line, code, params in collector.sites:
            sites.append((f.name, line, code, params))
        unresolved.extend(f"{f.name}: {u}" for u in collector.unresolved)
        codes.update(code for _l, code, _p in collector.sites)
    # 双射: 孤儿 code = 无模板裸 code (前端回退中文); 孤儿模板键 = 死模板。
    assert codes == set(tpl_ph), (  # noqa: S101
        f"孤儿 code={sorted(codes - set(tpl_ph))} 孤儿模板={sorted(set(tpl_ph) - codes)}"
    )
    # 缺参 = UI 渲染出字面量 {x}; 未解析 = 静态分析盲点 (新调用形态须登记)。
    missing = [
        f"{rel}:{line} {code} 缺 {sorted(tpl_ph[code] - (params or set()))}"
        for rel, line, code, params in sites
        if tpl_ph.get(code, set()) - (params or set())
    ]
    assert not missing, "模板占位符无实参 (UI 渲染出字面量 {x}):\n" + "\n".join(missing)  # noqa: S101
    assert not unresolved, "静态解析盲点 (新调用形态须登记):\n" + "\n".join(unresolved)  # noqa: S101
