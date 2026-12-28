"""客户端分享链接与订阅服务 (技术文档 §6 各协议客户端配置)。. # noqa: CPY001, EXE002.

单节点链接均为各客户端 App 可直接导入的标准 URI:
  - vless://     VLESS Reality / XHTTP Reality / WebSocket
  - trojan://    Trojan
  - hysteria2:// Hysteria 2 (含端口跳跃)

订阅输出三种格式 (同一 URL, `?format=` 切换):
  - base64 (默认): 换行拼接后整体 Base64, 通用格式
  - clash         : mihomo / Clash.Meta 可直接加载的完整 YAML 配置
  - singbox       : sing-box 可直接加载的 JSON 配置

分流模板 (同一 URL, `?rules=smart|global|direct` 或面板「高级设置」切换):
   - smart  : 国内直连 + 广告拦截, 其余走代理 (默认)
   - global : 除局域网外全部走代理, 仅保留广告拦截
   - direct : 全部直连, 不下载任何 geo 数据 (完全离线可用)

字段级依据 (均为上游一手来源):
  - hysteria2 URI: `app/cmd/client.go` 的 parseURI() — `user:pass@` 会把整串
    "user:pass" 当作 auth 发给服务端, 而 `extras/auth/password.go` 是整串比较,
    因此这里**只写密码**。URI authority 只写主端口, 端口跳跃列表放在 `mport`;
    逗号端口放进 authority 会被 Shadowrocket 和标准 URI 解析器拒绝。
  - 订阅 URL 恒定不变 — 配置变化时仅内容更新, 客户端 App 自动拉取。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import ipaddress
import json
import re
from urllib.parse import quote, urlsplit

import yaml

from . import config, hysteria_config
from .cidrs import PREVIEW_LOCAL_NETS as _PREVIEW_LOCAL_NETS
from .config import WS_PATH, XHTTP_PATH


class _ClashDumper(yaml.SafeDumper):
    def represent_mapping(self, tag: Any, mapping: Any, flow_style: Any=None) -> Any:  # noqa: ANN401
        """represent_mapping。."""
        node = super().represent_mapping(tag, mapping, flow_style)
        # YAML implementations disagree on unquoted hex strings like 12345e67.
        # Preserve the original short ID instead of letting Go decode a float.
        for key, value in node.value:
            if key.value == "short-id":
                value.style = "'"
        return node

#: 客户端分流数据库镜像 (mihomo geox-url)。GitHub Release 在受限网络下不可达,
#: 客户端首次导入订阅若拉不到 geoip.metadb 会直接报配置失败, 因此换成可用镜像。
#:
#: 手机/电脑端只有这一条路。**路由器端不走这里**: 它由面板自己分发 (见
#: router_client.GEO_FILES 与 /c/geo/…) —— 装机时它还没有任何代理可用, 让它去
#: GitHub 拉 4 MB 的 geox 数据就是"安装卡在写入运行文件"的那个 bug。
GEOX_BASE = "https://fastly.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@release/"

#: 面板自己的分流数据接口 (路由器端 geox-url 指向这里)。
GEO_PATH = "/c/geo/"

#: sing-box 1.12 起内置 geoip/geosite 字段被彻底移除 (实测报错
#: "geosite database is deprecated in sing-box 1.8.0 and removed in 1.12.0"),
#: 分流只能用远程 rule-set, 同样换成可用镜像。
SRS_BASE = "https://fastly.jsdelivr.net/gh/SagerNet/"

#: sing-box 远程 rule-set 的"下载出口"字段分两代 (均为上游源码 + 真实二进制实测):
#:   - 1.8 ~ 1.13: 只能写 `route.rule_set[].download_detour`
#:   - 1.14 起: 新增顶层 `http_clients` + `route.default_http_client`,
#:     `download_detour` 标记废弃并在 1.16 移除
#: 关键风险 (实测): 不指定下载出口时, rule-set 会**走默认出站 (节点组)** 下载。
#: 节点不可达时 sing-box 直接 FATAL 起不来 —— 这就是引导期死锁。
#: 因此默认格式统一写成 `download_detour: "direct"` (1.13.21 / 1.14.2 实测均可用,
#: 且在 1.13 上无需任何额外字段), 另有 `?format=singbox-next` 给 1.14+ 客户端
#: 生成零废弃警告的 http_clients 写法。

#: smart 模板的"基础"rule-set: 广告拦截 + 国内 IP 段。
#: 国内**域名**那几类由 CN_RULE_SETS 提供, "必须走落地"那几类由 LANDING_RULE_SETS
#: 提供 —— 三者合起来才是完整的 smart 规则集 (见 smart_rule_sets())。
SMART_RULE_SETS = (
    ("ads", "sing-geosite@rule-set/geosite-category-ads-all.srs"),
    ("cn-ip", "sing-geoip@rule-set/geoip-cn.srs"),
)
ADS_RULE_SET = ("ads", "sing-geosite@rule-set/geosite-category-ads-all.srs")

#: 新版写法里默认 HTTP 客户端的标签。留空 detour = 直连下载。
#: (不能写 detour: "direct": 实测报 "detour to an empty direct outbound makes no sense")
DEFAULT_HTTP_CLIENT = "bootstrap-direct"

#: 分流模板。smart = 经典智能分流; precision = 业务精细分流; global = 全部走代理; direct = 全部直连
TEMPLATES = ("smart", "precision", "global", "direct")
DEFAULT_TEMPLATE = "smart"

#: 策略组名 (Clash 与 sing-box 共用, 保证两种格式语义一致)
G_SELECT = "🚀 节点选择"
G_ENTRY = "🚪 入口服务器"
G_AUTO = "♻️ 自动选择"
G_AI = "🤖 AI 服务"
G_STREAMING = "🎬 国际流媒体"
G_LANDING = "🌍 落地节点"
G_DIRECT = "🎯 全球直连"
G_ADS = "🛑 广告拦截"
G_FINAL = "🐟 漏网之鱼"

#: AI 核心服务域名
AI_DOMAINS = (
    "openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com",
    "anthropic.com", "claude.ai", "claude.com",
    "gemini.google.com", "bard.google.com", "aistudio.google.com",
    "generativelanguage.googleapis.com",
    # Google 登录、授权、Gemini 后端与共享静态资源必须和 AI 页面同出口。
    # 不把整个 google.com 归入 AI，避免连带改变搜索/地图等业务的策略。  # noqa: RUF003
    "accounts.google.com", "accounts.youtube.com", "oauth2.googleapis.com",
    "aisandbox-pa.googleapis.com", "alkalimakersuite-pa.clients6.google.com",
    "waa-pa.clients6.google.com", "waa-pa.googleapis.com",
    "www.gstatic.com", "ssl.gstatic.com", "fonts.gstatic.com",
    "lh3.googleusercontent.com", "lh4.googleusercontent.com",
    "recaptcha.net", "recaptcha.google.com", "www.google.com",
    "perplexity.ai", "x.ai", "grok.com", "midjourney.com",
    "poe.com", "character.ai", "sora.com", "cursor.com", "cursor.sh",
)

#: 国际流媒体服务域名
STREAMING_DOMAINS = (
    "primevideo.com", "hulu.com", "max.com", "hbomax.com",
    "disneyplus.com", "spotify.com", "soundcloud.com", "deezer.com",
    "pandora.com", "crunchyroll.com", "paramountplus.com", "peacocktv.com",
    "netflix.com", "netflix.net", "nflxvideo.net", "nflximg.net",
    "youtube.com", "ytimg.com", "googlevideo.com",
)

STREAMING_GEOSITES = ("netflix", "disney", "hbo", "primevideo", "youtube")

#: 纯净度检测 / 边缘风控 / 人机验证 / 国际支付平台 (必须走纯净落地 IP)
PURITY_LANDING_DOMAINS = (
    # 人机验证 / 边缘风控 (Cloudflare Turnstile, Arkose 等)
    "challenges.cloudflare.com", "turnstile.cloudflare.com",
    "arkoselabs.com", "hcaptcha.com",
    # IP 纯净度 / 欺诈分 / 泄漏检测平台 (常规快捷查 IP 站如 ip.sb / ip-api.com 跟随 🚀 节点选择,
    # 保证用户在客户端切回入口网络时所见即所得; 仅严格欺诈分与风控检测站走落地)
    "scamalytics.com", "iphey.com", "browserleaks.com", "whoer.net",
    "ipinfo.io", "ipqualityscore.com", "maxmind.com",
    # 国际支付与风控
    "stripe.com", "paypal.com", "paypalobjects.com",
)

#: 保持 LANDING_DOMAINS 与 LANDING_GEOSITES 向后兼容
LANDING_DOMAINS = AI_DOMAINS + PURITY_LANDING_DOMAINS + STREAMING_DOMAINS
LANDING_GEOSITES = STREAMING_GEOSITES

#: 商业广告与开屏广告核心域名 (国内主流 App 商业广告 SDK 及知名广告网络)
COMMERCIAL_ADS_DOMAINS = (
    # 字节跳动 / 穿山甲独立商业化域名
    "pangolin-sdk.com", "tobabt.com", "bytegoofy.com", "pangle.io",
    # 阿里广告联盟
    "atanx.alicdn.com", "strip.alicdn.com",
    # 百度移动联盟
    "cpro.baidustatic.com",
    # 快手快手联盟
    "adkwai.com", "kuaishouzt.com",
    # 谷歌与海外主流广告网络
    "pagead2.googlesyndication.com", "admob.com", "googleads.g.doubleclick.net",
    "doubleclick.net", "googlesyndication.com", "unityads.unity3d.com",
    "applovin.com", "vungle.com", "ironsrc.com",
)

#: 隐私遥测与行为追踪域名 (保护设备指纹、用户轨迹与减少后台电量/流量消耗)
TRACKING_DOMAINS = (
    # 国内主流统计追踪 SDK
    "umeng.com", "umengcloud.com", "umsns.com",
    "jiguang.cn", "jpush.cn",
    "sensorsdata.cn",
    "talkingdata.com", "tendcloud.com",
    # 国际主流移动归因与埋点追踪
    "adjust.com", "adjust.net",
    "appsflyer.com", "appsflyersdk.com",
    "branch.io", "app.link",
    "kochava.com", "singular.net",
    # 操作系统级遥测收集
    "telemetry.microsoft.com", "vortex.data.microsoft.com", "watson.telemetry.microsoft.com",
    "metrics.apple.com", "notes-analytics-events.apple.com",
    # 网站与应用分析统计
    "google-analytics.com", "app-measurement.com", "firebaseinstallations.googleapis.com",
)

#: 恶意软件、挖矿脚本与高风险钓鱼域名
MALICIOUS_DOMAINS = (
    "coinhive.com", "coin-hive.com", "crypto-loot.com",
    "jsecoin.com", "authedmine.com", "webminepool.com",
    "minr.pw", "coin-have.com",
)


def ad_allowlist_of(state: dict | None) -> list[str]:
    """读取并清洗广告放行白名单 (防误杀域名列表)。."""
    if not isinstance(state, dict):
        return []
    raw = (state.get("geodata") or {}).get("ad_allowlist") or []
    cleaned: list[str] = []
    for x in raw:
        n = normalize_target(x)
        if n and not _is_ip_or_cidr(n) and n not in cleaned:
            cleaned.append(n)
    return cleaned


def ad_settings_of(state: dict | None) -> dict:
    """读取广告拦截三维防护配置。."""
    geo = (state.get("geodata") or {}) if isinstance(state, dict) else {}
    return {
        "block_ads": bool(geo.get("block_ads", True)),
        "block_tracking": bool(geo.get("block_tracking", True)),
        "block_malicious": bool(geo.get("block_malicious", True)),
        "ad_allowlist": ad_allowlist_of(state),
    }


def _landing_rules(geo: bool = True) -> list[str]:  # noqa: FBT001, FBT002
    """"必须走落地"的规则 (兼容旧接口, 包含 AI + 流媒体 + 纯净度/风控)。."""
    rules = [f"DOMAIN-SUFFIX,{d},{G_LANDING}" for d in LANDING_DOMAINS]
    if geo:
        rules += [f"GEOSITE,{g},{G_LANDING}" for g in LANDING_GEOSITES]
    return rules


def _is_ip_or_cidr(val: str) -> bool:
    try:
        ipaddress.ip_network(val, strict=False)
        return True  # noqa: TRY300
    except ValueError:
        return False


def normalize_target(raw: str) -> str:  # noqa: C901, PLR0911, PLR0912
    """规范化域名/IP/CIDR；非法配置字符不进入任何后端渲染器。."""
    t = str(raw or "").strip().lower()
    if not t or any(ch.isspace() or ord(ch) < 32 for ch in t):  # noqa: PLR2004
        return ""
    try:
        return str(ipaddress.ip_network(t, strict=False)) if "/" in t else str(ipaddress.ip_address(t))
    except ValueError:
        pass
    if "/" in t and "://" not in t:
        try:
            ipaddress.ip_address(t.split("/", 1)[0])
        except ValueError:
            pass
        else:
            return ""  # 地址加非法前缀，不能按 URL 路径静默丢掉前缀  # noqa: RUF003
    if "://" in t:
        try:
            parsed = urlsplit(t)
            if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
                return ""
            _ = parsed.port
            t = parsed.hostname or ""
        except ValueError:
            return ""
    else:
        # 裸 IPv6/CIDR 已在上面处理。URL 路径允许省略协议。
        if t.count(":") > 1 and not t.startswith("["):
            return ""
        try:
            parsed = urlsplit("//" + t)
            if parsed.username or parsed.password:
                return ""
            _ = parsed.port
            t = parsed.hostname or ""
        except ValueError:
            return ""
    t = t.removeprefix("*.").removeprefix(".").rstrip(".")
    try:
        return str(ipaddress.ip_address(t))
    except ValueError:
        pass
    if t.replace(".", "").isdigit():
        return ""
    try:
        t = t.encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    if len(t) > 253 or not all(  # noqa: PLR2004
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in t.split(".")
    ):
        return ""
    return t


def custom_rules_of(state: dict) -> dict[str, list[str]]:
    """读取并清洗用户自定义分流规则."""
    raw = (state.get("routing") or {}).get("custom_rules") or {}
    res: dict[str, list[str]] = {
        "direct": [], "proxy": [], "ai": [], "streaming": [], "landing": [], "block": [],
    }
    for k in res:
        items = raw.get(k) or []
        cleaned: list[str] = []
        for x in items:
            n = normalize_target(x)
            if n and n not in cleaned:
                cleaned.append(n)
        res[k] = cleaned
    return res


def _custom_clash_rules(custom: dict[str, list[str]]) -> list[str]:
    """Clash 格式的自定义分流规则 (优先级高于广告/落地/国内直连)."""
    rules: list[str] = []
    order = [
        ("block", G_ADS),
        ("landing", G_LANDING),
        ("ai", G_AI),
        ("streaming", G_STREAMING),
        ("proxy", G_SELECT),
        ("direct", G_DIRECT),
    ]
    for key, group in order:
        for item in custom.get(key, []):
            if _is_ip_or_cidr(item):
                net = ipaddress.ip_network(item, strict=False)
                kind = "IP-CIDR6" if net.version == 6 else "IP-CIDR"  # noqa: PLR2004
                rules.append(f"{kind},{net},{group},no-resolve")
            else:
                rules.append(f"DOMAIN-SUFFIX,{item},{group}")
    return rules


def _custom_singbox_rules(custom: dict[str, list[str]]) -> list[dict]:
    """sing-box 格式的自定义分流规则."""
    rules: list[dict] = []
    order = [
        ("block", "reject", None),
        ("landing", "route", G_LANDING),
        ("ai", "route", G_AI),
        ("streaming", "route", G_STREAMING),
        ("proxy", "route", G_SELECT),
        ("direct", "route", G_DIRECT),
    ]
    for key, action, group in order:
        ips: list[str] = []
        domains: list[str] = []
        for item in custom.get(key, []):
            if _is_ip_or_cidr(item):
                ips.append(str(ipaddress.ip_network(item, strict=False)))
            else:
                domains.append(item)
        if ips:
            rule_entry: dict = {"ip_cidr": ips, "action": action}
            if group:
                rule_entry["outbound"] = group
            rules.append(rule_entry)
        if domains:
            rule_entry = {"domain_suffix": domains, "action": action}
            if group:
                rule_entry["outbound"] = group
            rules.append(rule_entry)
    return rules


def simulate_match(target: str, state: dict, override_template: str | None = None,  # noqa: C901, PLR0912, PLR0913
                   base: str = "", *, geo: bool = True, rules: list[str] | None = None) -> dict:
    """按实际 Clash 规则顺序预估；不伪造 Geo 数据库或 DNS 的匹配结果。."""
    norm = normalize_target(target)
    if not norm:
        msg = "请输入合法域名或 IP 地址"
        raise ValueError(msg)
    tpl = template_of(state, override_template)
    try:
        addr = ipaddress.ip_address(norm)
    except ValueError:
        addr = None
    unknown: list[str] = []
    custom = custom_rules_of(state)
    reasons = {
        "block": "自定义拦截黑名单", "landing": "自定义落地专线",
        "ai": "自定义 AI 服务", "streaming": "自定义国际流媒体",
        "proxy": "自定义强制代理", "direct": "自定义强制直连白名单",
    }
    management_count = len(management_direct_rules(base))
    ordered = rules if rules is not None else clash_rules(state, tpl, base=base, geo=geo)
    for index, rule in enumerate(ordered):
        fields = rule.split(",")
        kind, value = fields[:2]
        group = fields[1] if kind == "MATCH" else fields[2]
        matched = kind == "MATCH"
        if kind == "DOMAIN-SUFFIX":
            matched = addr is None and (norm == value or norm.endswith("." + value))
        elif kind in ("IP-CIDR", "IP-CIDR6"):
            if addr is not None:
                matched = addr in ipaddress.ip_network(value, strict=False)
        elif kind == "GEOIP" and value == "LAN":
            matched = addr is not None and any(addr in net for net in _PREVIEW_LOCAL_NETS)
        elif kind in ("GEOSITE", "GEOIP"):
            if kind == "GEOSITE" and addr is not None:
                continue
            unknown.append(",".join(fields[:2]))
            continue
        if not matched:
            continue
        action = "direct" if group in (G_DIRECT, "DIRECT") or (kind == "MATCH" and tpl == "direct") else (
            "reject" if group == G_ADS else "proxy")
        reason = "按当前模板的有序规则预估"
        for key in ("block", "landing", "ai", "streaming", "proxy", "direct"):
            values = [str(ipaddress.ip_network(item, strict=False)) if _is_ip_or_cidr(item) else item
                      for item in custom[key]]
            if value in values and kind in ("DOMAIN-SUFFIX", "IP-CIDR", "IP-CIDR6"):
                reason = reasons[key]
                break
        else:
            if value in ad_allowlist_of(state):
                reason = "广告拦截放行白名单"
            elif group == G_ADS:
                reason = "商业广告拦截" if value in COMMERCIAL_ADS_DOMAINS else (
                    "隐私防追踪" if value in TRACKING_DOMAINS else "恶意软件与挖矿拦截")
        if index < management_count:
            reason = "路由器面板管理地址直连"
        if unknown:
            reason += "；前序 Geo 规则未验证，实际命中可能不同"  # noqa: RUF001
        return {"target": target, "normalized": norm, "template": tpl, "group": group,
                "action": action, "matched_rule": ",".join(fields[:1] if kind == "MATCH" else fields[:2]),
                "rule_index": index + 1,
                "reason": reason, "backend": "clash", "certainty": "estimated" if unknown else "rule",
                "unresolved_rules": unknown,
                "note": "仅预估规则策略组，不代表实际出口；客户端模式与手动选组会影响结果"}  # noqa: RUF001
    msg = "无可用分流规则"
    raise ValueError(msg)


def simulate_singbox_match(target: str, template: str, route: dict) -> dict:  # noqa: C901, PLR0912
    """Preview the generated route using the supplied destination only."""
    try:
        addr = ipaddress.ip_address(target)
    except ValueError:
        addr = None
    unresolved = []
    matched_rule = "final"
    index = len(route["rules"]) + 1
    group = route["final"]
    for number, rule in enumerate(route["rules"], 1):
        action = rule.get("action")
        if action not in ("route", "reject"):
            continue
        if rule.get("rule_set"):
            for tag in rule["rule_set"]:
                if addr is None or tag == "cn-ip":
                    unresolved.append(f"rule-set:{tag}")  # noqa: PERF401
            continue
        if "ip_is_private" in rule:
            if addr is not None and any(addr in net for net in _PREVIEW_LOCAL_NETS):
                matched_rule, index, group = "ip_is_private", number, rule["outbound"]
                break
            if addr is not None and not addr.is_global:
                unresolved.append("ip_is_private")
            continue
        for field, values in (("domain_suffix", rule.get("domain_suffix", [])),
                              ("ip_cidr", rule.get("ip_cidr", []))):
            for value in values:
                if field == "domain_suffix":
                    matched = addr is None and (target == value or target.endswith("." + value))
                else:
                    matched = addr is not None and addr in ipaddress.ip_network(value, strict=False)
                if matched:
                    matched_rule = f"{field}:{value}"
                    break
            else:
                continue
            break
        else:
            continue
        index = number
        group = G_ADS if action == "reject" else rule["outbound"]
        break
    kind = "reject" if group == G_ADS else "direct" if group in ("direct", G_DIRECT) or (
        group == G_FINAL and template == "direct"
    ) else "proxy"
    return {"normalized": target, "template": template, "backend": "sing-box", "group": group,
            "action": kind, "matched_rule": matched_rule, "rule_index": index,
            "certainty": "estimated" if unresolved else "rule", "unresolved_rules": unresolved,
            "reason": "按生成配置的路由规则预估"}


#: 「必须走直连」的国内应用生态域名 —— **纯域名规则, 不依赖分流数据库**。
#:
#: 为什么单列一层, 而不是只靠 `geosite:cn` —— 两条独立理由, 都不是锦上添花:
#:
#:   1. **降级路径 (真机踩过)**: 路由器拿不到分流数据库时, 面板给的是一份不含任何
#:      geo 规则的配置 (见 share_links.clash_profile 的 `geo` 参数)。那一份里原本
#:      **一条国内直连规则都没有** —— 全屋流量, 包括微信 / 支付宝 / 公众号 / 小程序,
#:      全部走节点。真机上的表现正是"国内网站、公众号、小程序都打不开或者很慢"。
#:      这一层是域名规则, 不需要数据库, 所以降级配置里也照发。
#:   2. **覆盖缺口 (实测)**: `geosite:cn` 有 11.1 万条, 覆盖了绝大多数国内域名, 但
#:      **不是全部**。拿 MetaCubeX 的实际 geosite.dat 逐条核对后, 下面这些确定的国内
#:      域名并不在 `cn` 分类里 (见 docs/RESEARCH.md #19):
#:        alipaylog.com · aliapp.org · mmstat.com · alimama.com · amap.net ·
#:        snssdk.com · baidustatic.com · hao222.com · duapp.com · duapps.com ·
#:        quyaoya.com · cup62.cn · chinaunionpay.com.cn · alipay.cn · alipay.com.cn
#:      对"必须能通"的服务用显式域名兜底 —— 与落地组 (LANDING_DOMAINS) 是同一种做法。
#:
#: 顺序: 放在广告拦截与落地组之后、geo 直连之前 —— 显式域名优先于分类匹配。
#: 生态分组只是给人看的, 匹配语义与顺序无关 (mihomo 对 DOMAIN-SUFFIX 用域名树)。
CN_DIRECT_DOMAINS = (
    # ---- 微信 / Weixin (公众号 mp.weixin.qq.com、小程序运行环境 servicewechat.com、
    #      图片与静态资源 qpic/qlogo/gtimg、登录与长连接全在 qq.com 之下、支付 tenpay) ----
    "qq.com", "qq.com.cn", "weixin.com", "weixinbridge.com", "weixinsxy.com",
    "wechat.com", "wechatpay.com", "servicewechat.com",
    "tenpay.com", "globaltenpay.com",
    "qpic.cn", "qlogo.cn", "gtimg.cn", "gtimg.com", "gtimg.com.cn",
    "qcloud.com", "myqcloud.com", "tencent.com", "tencent-cloud.net",
    "tencentcloudapi.com", "tencentcos.cn", "wegame.com",
    # ---- 支付宝 / 阿里 (含支付宝小程序 alipayobjects、云闪付之外的自有域名) ----
    "alipay.com", "alipay.cn", "alipay.com.cn", "alipayobjects.com", "alipaydev.com",
    "alipaylog.com", "alipaydns.com", "alipay-eco.com", "aliapp.org", "mybank.cn",
    "antgroup.com", "antfin.com", "antgroup-inc.cn",
    "alibaba.com", "alibaba-inc.com", "alibabacloud.com", "alibabacorp.com",
    "alicdn.com", "aliyun.com", "aliyuncs.com", "aliyun-inc.com",
    "taobao.com", "tmall.com", "tbcdn.cn", "tbcache.com", "mmstat.com", "taobaocdn.com",
    "1688.com", "alimama.com", "alimama.cn",
    "amap.com", "amap.net", "gaode.com", "autonavi.com",
    "dingtalk.com", "dingtalk.cn", "ele.me", "elemecdn.com",
    "uc.cn", "ucweb.com", "quark.cn", "sm.cn", "youku.com",
    # ---- 字节 (抖音 / 头条 / 飞书) ----
    "bytedance.com", "bytedance.cn", "byteimg.com", "bytednsdoc.com", "bytecdn.cn",
    "douyin.com", "douyinpic.com", "douyinstatic.com", "douyinvod.com",
    "feishu.cn", "larkoffice.com", "snssdk.com", "toutiao.com",
    "ixigua.com", "ixiguavideo.com", "volces.com", "volcengine.com", "zijieapi.com",
    # ---- 百度 (含 .com 短域名, 这几个都不在 geosite:cn 里) ----
    "baidu.com", "baidu.cn", "baidu.com.cn", "baidustatic.com", "bdstatic.com", "bdimg.com",
    "bcebos.com", "baidubce.com", "bce-cdn.cn", "bdycdn.cn", "bdydns.cn", "baiduyuncdn.cn",
    "hao123.com", "hao222.com", "duapp.com", "duapps.com", "duurl.cn", "dwz.cn",
    "quyaoya.com", "jomocdn.cn", "jomodns.cn",
    # ---- 支付 / 银联 / 银行 (银联的国内域名几乎都不在 cn 分类里) ----
    "unionpay.com", "unionpayintl.cn", "unionpaysecure.com", "chinaunionpay.com.cn",
    "cup.com.cn", "cup62.cn", "95516.com",
    "icbc.com.cn", "ccb.com", "abchina.com", "boc.cn", "bankofchina.com", "bankcomm.com",
    "cmbchina.com", "cmbchina.cn", "spdb.com.cn", "citicbank.com", "cebbank.com",
    "cgbchina.com.cn", "pingan.com", "pingancdn.com", "psbc.com",
    # ---- 电商 / 生活服务 / 出行 ----
    "jd.com", "360buyimg.com", "pinduoduo.com", "yangkeduo.com", "pddpic.com",
    "meituan.com", "meituan.net", "dianping.com", "sankuai.com",
    "xiaojukeji.com", "didichuxing.com", "didistatic.com",
    "ctrip.com", "qunar.com", "ly.com", "hellobike.com", "mobike.com",
    # ---- 社交 / 内容 / 视频 / 音乐 ----
    "weibo.com", "weibo.cn", "sina.com.cn", "sinaimg.cn", "sinajs.cn",
    "zhihu.com", "zhimg.com", "xiaohongshu.com", "xhscdn.com",
    "douban.com", "doubanio.com",
    "bilibili.com", "hdslb.com", "acfun.cn", "kuaishou.com",
    "douyu.com", "huya.com", "yystatic.com",
    "163.com", "126.net", "127.net", "netease.com",
    "kugou.com", "kglink.cn", "kuwo.cn",
    "iqiyi.com", "qiyi.com", "iqiyipic.com", "mgtv.com", "hunantv.com",
    "sohu.com", "letv.com", "le.com", "ximalaya.com", "xmcdn.com",
    # ---- 办公 / 开发 ----
    "wps.cn", "wps.com", "kingsoft.com", "kdocs.cn", "yuque.com",
    "coding.net", "gitee.com", "oschina.net", "csdn.net", "cnblogs.com",
    "juejin.cn", "teambition.com",
    # ---- 手机 / 硬件 / 家电 ----
    "mi.com", "miui.com", "xiaomi.com", "mijia.tech", "xiaomiyoupin.com",
    "huawei.com", "hicloud.com", "huaweicloud.com",
    "oppo.com", "vivo.com", "heytap.com", "coloros.com", "meizu.com", "tcl.com",
    # ---- 安全 / 搜索 / 教育 / 快递 / 游戏 / 运营商 ----
    "360.cn", "360.com", "360safe.com", "qihoo.com", "qhimg.com", "qhimgs.com",
    "sogou.com", "sogoucdn.com", "liebao.cn",
    "xueersi.com", "zybang.com", "17zuoye.com", "chaoxing.com", "kaikeba.com",
    "sf-express.com", "yundaex.com",
    "mihoyo.com", "yuanshen.com",
    "chinatelecom.com.cn", "chinamobile.com", "chinaunicom.com.cn", "10010.com",
)

#: 「国内直连」的分类 geo 规则 (需要分流数据库, 因此只在 `geo=True` 时下发)。
#:
#: 全部来自客户端实际下载的 MetaCubeX geosite.dat —— **分类名拼错会让整个配置加载失败**
#: (实测 v1.19.32: `GEOSITE,不存在的分类` → `list … not found in geosite.dat` →
#: `configuration file test failed`), 所以这张表只收已经在两份上游数据里都核对过的分类,
#: 并由 tests/test_panel.py 的白名单断言守着。
#:
#:   cn              国内主表 (11.1 万条, 含 .cn TLD)
#:   geolocation-cn  v2fly 的"中国地理位置"表 —— 补 cn 没收的那 1300 多条
#:   tencent/alibaba/aliyun/bytedance/baidu/unionpay
#:                   公司级分类; 实测这些分类里各有几十~几百条域名不在 cn 里
#:                   (其中不少是各自 App 的 App 内接口, 正是"App 用不了"的来源)
CN_DIRECT_GEOSITES = (
    "cn",
    "geolocation-cn",
    "tencent",
    "alibaba",
    "aliyun",
    "bytedance",
    "baidu",
    "unionpay",
)


def _cn_direct_rules(geo: bool = True) -> list[str]:  # noqa: FBT001, FBT002
    """"必须走直连"的国内规则 (放在 geo 通用直连之前)。.

    域名那批**永远在** (降级配置里也留) —— 这是"国内 App 一定直连"的保证;
    分类规则需要数据库, 只在 `geo=True` 时追加。.
    .
    """
    rules = [f"DOMAIN-SUFFIX,{d},{G_DIRECT}" for d in CN_DIRECT_DOMAINS]
    if geo:
        rules += [f"GEOSITE,{g},{G_DIRECT}" for g in CN_DIRECT_GEOSITES]
    return rules


#: sing-box 侧的远程 rule-set —— 与 Clash 侧的两层规则一一对应:
#:   LANDING_RULE_SETS  ← LANDING_GEOSITES
#:   CN_RULE_SETS       ← CN_DIRECT_GEOSITES
#: 名字都在 SagerNet/sing-geosite 的 rule-set 分支里 (实测可直接下载)。
LANDING_RULE_SETS = tuple(
    (g, f"sing-geosite@rule-set/geosite-{g}.srs") for g in LANDING_GEOSITES
)
STREAMING_RULE_SETS = LANDING_RULE_SETS
CN_RULE_SETS = tuple((g, f"sing-geosite@rule-set/geosite-{g}.srs") for g in CN_DIRECT_GEOSITES)


def smart_rule_sets() -> tuple[tuple[str, str], ...]:
    """Smart 模板的全部远程 rule-set。.

    tag 唯一是硬要求 —— sing-box 对重复的 rule-set tag 直接拒绝启动。三个来源的
    tag 集合互不相交 (ads / cn-ip / cn / geolocation-cn / 各公司分类 / 各落地分类)。.
    .
    """
    return tuple(SMART_RULE_SETS + CN_RULE_SETS + LANDING_RULE_SETS)


#: 健康检查目标 (url-test 用它判断哪个节点/哪台服务器可用)
HEALTH_URL = "http://www.gstatic.com/generate_204"

#: 路由器端配置文件 (profile=router)。手机/电脑端导入订阅就完事, 路由器端不一样:
#: 它要接管**全屋**流量, 配置里少一个字段就是"某类 App 用不了"的工单。这里逐项说明
#: 为什么这么写 —— 这些都是"上网体验不受影响"的关键, 不是随手加的调优参数。
#
#:   dns + fake-ip        路由器上必须由内核接管 DNS。fake-ip 让域名在连接前就拿到一个
#:                        可路由的假 IP, 分流规则按域名判定 → 国内站点不会被误判成
#:                        "未知 IP 走代理"。dnsmasq 完全不用改 (见下面 dns-hijack)。
#:   nameserver-policy    国内域名用国内 DNS 解析 (拿到最近的 CDN 节点), 国外域名走
#:                        DoH 且经代理出去 —— 这是"全屋走代理"但不拖慢国内站点的核心。
#:   proxy-server-nameserver
#:                        解析节点自己的域名必须直连。若它跟着规则走了代理, 就成了
#:                        "要先连上代理才能解析代理地址"的死锁, 表现是开机后一直转圈。
#:   sniffer              有些 App 直接连 IP, 规则只能看到 IP。开 SNI 嗅探后仍按域名
#:                        分流, 国内直连的准确率明显变好 (尤其是 App 内的 CDN 回源)。
#:   fake-ip-filter       这些域名必须拿到真实 IP: 局域网设备发现 (mDNS/SSDP)、路由器
#:                        自己的管理域名、NTP、微信本地回环登录 —— 给成假 IP 会直接
#:                        让"打印机找不到""智能音箱配不上网""时间同步失败"。
#:   find-process-mode    路由器上没有进程匹配能力, 关掉省 CPU 和内存。
#:   tun + auto-route     全屋透明的实现方式。用 tun 而不是自写 nftables 规则, 是因为
#:                        tun 由内核接管路由且**可逆**: 内核一停, 网络立刻回到原样。
#:   tun.dns-hijack       dnsmasq 的查询也要进内核, 否则局域网设备拿到的还是真实 IP。
#:                        有了它就不用改 /etc/config/dhcp, 卸载/关开关都不留残留。
#:   log-level: warning   路由器闪存写日志是慢性损耗, 正常运行不该刷 info。
ROUTER_FAKE_IP_FILTER = [
    "*.lan",
    "*.local",
    "*.localdomain",
    "*.home.arpa",
    "localhost.ptlogin2.qq.com",
    "localhost.*.wechat.com",
    "*.msftconnecttest.com",
    "*.msftncsi.com",
    "time.*.com",
    "time.*.gov",
    "ntp.*.com",
    "*.pool.ntp.org",
    "*.ntp.org.cn",
    "+.market.xiaomi.com",
    # 注意: STUN / WebRTC (*.stun.*, *.webrtc.*) 绝不能写进 fake-ip-filter!
    # 之前放进 filter 会导致浏览器向国内 DNS 直查 STUN 服务器真实 IP,
    # 并在 WebRTC 建联中泄漏真实国内公网 IP, 导致严格风控检测平台 (Scamalytics /
    # BrowserLeaks / Turnstile) 判定为 WebRTC 泄漏而拒绝连接。
]

#: 路由器端 `dns` 段。国内域名走国内 DNS (快、拿到就近 CDN), 国外域名走 DoH 且经代理
#: 出口 (不被污染)。DoH 的域名解析走 default-nameserver (纯 IP, 国内), 所以引导期
#: 不会绕回代理 —— 整条链路上没有死循环。
ROUTER_DNS = {
    "enable": True,
    # 0.0.0.0 而不是 127.0.0.1: tproxy 回退模式下 nft 会把局域网 DNS 重定向到这个
    # 端口, 只监听回环就收不到。tun 模式下用不到它 (走 dns-hijack)。
    "listen": "0.0.0.0:7874",
    "ipv6": False,
    "enhanced-mode": "fake-ip",
    "fake-ip-range": "198.18.0.1/16",
    "fake-ip-filter": ROUTER_FAKE_IP_FILTER,
    # 只用来解析下面这些 DoH 服务器的主机名 (它们是 IP, 通常用不到, 但要有)
    "default-nameserver": ["223.5.5.5", "119.29.29.29"],
    "nameserver": ["223.5.5.5", "119.29.29.29"],
    "proxy-server-nameserver": ["223.5.5.5", "119.29.29.29"],
    "direct-nameserver": ["223.5.5.5", "119.29.29.29"],
    # 国内/私有域名保留就近解析。router_dns 为非 direct 模板补上代理 DoH，  # noqa: RUF003
    # fake-ip 的 A 查询仍直接使用映射，仅需要真实解析的查询才访问上游。  # noqa: RUF003
    "nameserver-policy": {
        "geosite:private,cn": ["223.5.5.5", "119.29.29.29"],
    },
}

#: 路由器端 `tun` 段 (全屋透明的实现)。gvisor 栈兼容性最好; mtu 压到 1500 是因为
#: 部分宽带/光猫对巨帧不友好, 表现为"能连上但大文件卡死"。
ROUTER_TUN = {
    "enable": True,
    # stack: system —— 用内核的 tun 收发, 而不是 gvisor 的用户态协议栈。
    # gvisor 兼容性最好但**每一个包都要过用户态**, 在 MT7981 这种双核 A53 上就是
    # 吞吐天花板 (真机反馈: 比电脑上直接跑代理慢一截)。system 走内核路径, 同样的
    # 硬件通常能快出成倍。万一某台设备的 system 栈有问题, 把它改回 "gvisor" 即可。
    "stack": "system",
    "device": "zp-tun",
    "auto-route": True,
    "auto-redirect": True,
    "auto-detect-interface": True,
    "mtu": 1500,
    "dns-hijack": ["any:53"],
}


def router_tun(tproxy: bool = True, mtu: int = 1500) -> dict:  # noqa: FBT001, FBT002
    """路由器端的 `tun` 段 (按设备的实际能力裁剪)。.

    `auto-redirect` 会往内核里写 nftables 规则 (sing-tun 在 OpenWrt 上还会写
    `/etc/nftables.d/0-*-auto-redirect.nft` 再 `fw4 reload`) —— 设备不支持时, **tun 会
    因为这一步失败而建不出来**: 现象是装完之后 `zp-tun` 一直不出现, 于是脚本退回
    tproxy, 而那台设备的 tproxy 往往是同一个原因不可用, 最后"全屋透明代理"名存实亡
    (真机: GL.iNet 原厂 OpenWrt 21.02-SNAPSHOT / 内核 5.4.281, 见 README 8.45)。

    ⚠ 去掉 `auto-redirect` **不是**"不影响功能": `auto-route` 确实会把局域网转发也拖进 tun
    (它那条 ip rule 是 `not iif lo`), 但 `auto-redirect` 在 OpenWrt 上还负责往
    `/etc/nftables.d/` 写两条**放行转发进/出 tun** 的防火墙规则 (见上游
    `redirect_nftables_rules_openwrt.go`)。只去掉它, 包进得来、出不去 —— 局域网被整个丢掉,
    而路由器自身走另一条链, 于是自检全绿、面板显示已连接, 家里却全断 (8.74 真机)。
    这一半现在由客户端的 `tunfw.sh` 补上, 且安装时必须验证到位才敢说这一级生效。

    设备在装机时探一次自己有没有 nft/tproxy, 用 `?tproxy=0` 告诉面板 —— 有就用,
    没有就别写, 别让它把 tun 拖垮。.
    .
    """
    tun = dict(ROUTER_TUN)
    # MTU 由设备按 WAN 的实际 MTU 算出来带过来 (面板不知道外面是 PPPoE 还是以太网)。
    # 只在合理区间内采纳; 越界说明对面给的值不对, 宁可退回默认。
    if isinstance(mtu, int) and 1280 <= mtu <= 1500:  # noqa: PLR2004
        tun["mtu"] = mtu
    if not tproxy:
        tun.pop("auto-redirect", None)
    return tun


def router_dns(geo: bool = True, ipv6: bool = False, template: str = "smart") -> dict:  # noqa: FBT001, FBT002
    """路由器端 `dns` 段。.

    `geo=False` 是降级: nameserver-policy 的键是 `geosite:private,cn`, 它自己也要
    geosite.dat 才成立 (mihomo 会为它去加载数据库)。数据库实在取不到时, 宁可少一条
    "国内域名走国内 DNS"的优化, 也不能让配置加载失败。

    `ipv6=True` 时把 DNS 也放开到 v6 —— 与顶层 `ipv6` 一致。**两处必须同时开**: 只开
    顶层会让 AAAA 解析走不到, 只开 DNS 会让 mihomo 拿到 v6 地址却没法用它。.
    .
    """
    # 每份配置独立复制列表/映射，避免一次生成污染其他模板。  # noqa: RUF003
    dns = json.loads(json.dumps(ROUTER_DNS))
    if ipv6:
        dns["ipv6"] = True
        dns["listen"] = "[::]:7874"
    if not geo:
        dns.pop("nameserver-policy", None)
    if template != "direct":
        # fake-ip 仅省掉 A 查询；AAAA/HTTPS 等查询仍可能触达上游。  # noqa: RUF003
        # 显式 detour 防止境外解析直出；节点引导解析保持独立，避免循环。  # noqa: RUF003
        dns["nameserver"] = [f"https://1.1.1.1/dns-query#{G_SELECT}",
                             f"https://8.8.8.8/dns-query#{G_SELECT}"]
        policy = dns.setdefault("nameserver-policy", {})
        for domain in AI_DOMAINS:
            policy[f"+.{domain}"] = [f"https://1.1.1.1/dns-query#{G_AI}"]
        for domain in PURITY_LANDING_DOMAINS:
            policy[f"+.{domain}"] = [f"https://1.1.1.1/dns-query#{G_LANDING}"]
    return dns


def template_of(state: dict, override: str | None = None) -> str:
    """生效的分流模板: URL 参数 > 面板设置 > 默认值。."""
    candidate = (override or "").strip().lower()
    if candidate in TEMPLATES:
        return candidate
    saved = str((state.get("routing") or {}).get("template", "")).strip().lower()
    return saved if saved in TEMPLATES else DEFAULT_TEMPLATE


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out

#: 各客户端对 XHTTP 传输的支持情况 — 已用真实二进制验证:
#: mihomo v1.19.31 接受 network: xhttp + xhttp-opts, sing-box 1.14.2 接受
#: transport.type=http, 两者配置校验均通过 (scripts/verify.py 可复现)。
CLASH_XHTTP = True
SINGBOX_XHTTP = True

SUB_FORMATS = ("base64", "clash", "singbox")


# ---------------------------------------------------------------- 通用小工具

#: 控制字符 (含换行/回车)。它们出现在 YAML 注释里就是"跳出行首" = 插入一个顶层键。
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _comment_safe(value: str, limit: int = 120) -> str:
    """把外部来的字符串压成一行, 供 `# ...` 注释使用。."""
    return _CTRL_RE.sub("", str(value or ""))[:limit]


def _q(text: str) -> str:
    """URL 组件编码 (分享链接里的名字/路径)。."""
    return quote(text, safe="")


def _pbk(public_key: str) -> str:
    """Reality pbk 参数要求 base64url 无填充 (state 中即该格式, 容错 std 输入)。."""
    if any(c in public_key for c in "+/") or public_key.endswith("="):
        raw = base64.urlsafe_b64decode(
            public_key.replace("-", "+").replace("_", "/") + "=" * (-len(public_key) % 4),
        )
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return public_key


def _insecure(state: dict) -> bool:
    """自签证书 → 客户端需要跳过证书链校验。."""
    return state["cert"]["type"] != "letsencrypt"


def _hysteria_insecure(state: dict) -> bool:
    """Hysteria 2 与服务端同源判定: 复用真实 Let's Encrypt 证书时强制校验 (insecure=0), 自签时跳过 CA 校验。."""
    return not hysteria_config.uses_panel_cert(state)


def _node_name(node_id: str) -> str:
    meta = config.NODE_BY_ID.get(node_id)
    return f"ZeroProxy {meta['name']}" if meta else node_id


def chain_entry_of(state: dict, node_id: str) -> dict | None:
    """`chain-<短id>` → 链式条目 (不是链式节点则返回 None)。."""
    if not node_id.startswith("chain-"):
        return None
    short = node_id[len("chain-"):]
    for entry in (state.get("chain") or {}).get("entries") or []:
        if entry.get("id") == short:
            return entry
    return None


def chain_node_name(entry: dict) -> str:
    """订阅里显示的名字: 中转链路对客户端只是一个普通节点, 名字里标出落地在哪。."""
    label = (entry.get("label") or "").strip() or entry.get("host", "")
    return f"ZeroProxy 链式 · {label}"


def landing_names_for(state: dict, names: list[str]) -> list[str]:
    """落地组成员: 默认出口对应的链式节点排第一, 其余链按原顺序跟随。.

    客户端落地 / AI 规则走这一组。以前按 entries 添加顺序取第一条, 和面板上
    「设为默认出口」不是同一个开关, 多落地时 ChatGPT 会从另一台机器出网。.
    .
    """
    landing = [n for n in names if "链式" in n]
    default = None
    for entry in (state.get("chain") or {}).get("entries") or []:
        if entry.get("enabled", True) and entry.get("default_out"):
            default = chain_node_name(entry)
            break
    if default:
        preferred = [n for n in landing if n == default or n.endswith(f" · {default}")]
        if preferred:
            landing = preferred + [n for n in landing if n not in preferred]
    return landing


#: 客户端出口模式。entry = 通用与 AI 都走入口; smart = 通用走入口、AI/流媒体走落地;
#: landing = 通用流量也走默认落地。未显式指定时, 面板设了默认出口则跟随 landing,
#: 否则 smart —— 这样旧客户端在「设为默认出口」后仍默认走落地, 同时主力节点本身
#: 始终从入口出网, 用户随时能切回入口。
EXIT_MODES = ("entry", "smart", "landing")


def default_chain_node_name(state: dict) -> str:
    """当前默认出口对应的链式节点名; 没有默认出口时返回空串。."""
    for entry in (state.get("chain") or {}).get("entries") or []:
        if entry.get("enabled", True) and entry.get("default_out"):
            return chain_node_name(entry)
    return ""


def exit_mode_of(state: dict, override: str | None = None) -> str:
    """生效的出口模式: 显式参数 > 设备覆盖 > 面板默认出口 > smart。."""
    candidate = (override or "").strip().lower()
    if candidate in EXIT_MODES:
        return candidate
    return "landing" if default_chain_node_name(state) else "smart"


def entry_names_of(names: list[str]) -> list[str]:
    """自动选择池只含入口节点。链式节点延迟含落地一跳, 混进 url-test 会悄悄换出口。."""
    found = [n for n in names if "链式" not in n]
    return found or list(names)


def ordered_links_for_exit(state: dict, exit_mode: str) -> list[tuple[str, str]]:
    """base64 / 节点清单顺序。landing 模式把默认链式节点放第一位, 方便只能选手动节点的客户端。."""
    links = enabled_links(state)
    if exit_mode != "landing":
        return links
    default_name = default_chain_node_name(state)
    if not default_name:
        return links
    head: list[tuple[str, str]] = []
    for nid, link in links:
        entry = chain_entry_of(state, nid)
        if entry is not None and chain_node_name(entry) == default_name:
            head.append((nid, link))
            break
    if not head:
        return links
    taken = {nid for nid, _ in head}
    return head + [(nid, link) for nid, link in links if nid not in taken]


def _hysteria_ports(state: dict) -> list[int]:
    """Hysteria 2 实际监听的 UDP 端口列表。."""
    if state.get("nodes", {}).get("hysteria2") and state.get("hysteria_hopping", False):
        return list(state.get("hysteria_ports") or [state["ports"]["hysteria"]])
    return [state["ports"]["hysteria"]]


def _hysteria_hop_span(state: dict) -> str:
    """端口跳跃的紧凑写法: 连续端口折叠成 `a-b`, 否则逗号列表。."""
    ports = sorted(_hysteria_ports(state))
    if len(ports) > 2 and ports == list(range(ports[0], ports[-1] + 1)):  # noqa: PLR2004
        return f"{ports[0]}-{ports[-1]}"
    return ",".join(str(p) for p in ports)


# ---------------------------------------------------------------- 单节点链接

#: XHTTP XMUX 连接池预设 (Xray extra.xmux 与 Mihomo xhttp-opts.reuse-settings 共用语义)
XHTTP_XMUX_PRESETS = {
    "balanced": {
        "xray": {
            "maxConcurrency": "16-32",
            "maxConnections": 0,
            "cMaxReuseTimes": "64-128",
            "hMaxRequestTimes": "600-900",
            "hMaxReusableSecs": "1800-3000",
            "hKeepAlivePeriod": 0,
        },
        "clash": {
            "max-concurrency": "16-32",
            "max-connections": 0,
            "c-max-reuse-times": "64-128",
            "h-max-request-times": "600-900",
            "h-max-reusable-secs": "1800-3000",
            "h-keep-alive-period": 0,
        },
    },
    "aggressive": {
        "xray": {
            "maxConcurrency": "32-64",
            "maxConnections": 0,
            "cMaxReuseTimes": "128-256",
            "hMaxRequestTimes": "800-1200",
            "hMaxReusableSecs": "1800-3000",
            "hKeepAlivePeriod": 0,
        },
        "clash": {
            "max-concurrency": "32-64",
            "max-connections": 0,
            "c-max-reuse-times": "128-256",
            "h-max-request-times": "800-1200",
            "h-max-reusable-secs": "1800-3000",
            "h-keep-alive-period": 0,
        },
    },
}


def _xhttp_extra_query(x: dict) -> str:
    """按 XTLS 规范拼出 XHTTP 的 &extra=<url-encoded JSON> 参数 (仅开启 XMUX 或填充时输出)。."""
    extra: dict = {}
    if x.get("padding"):
        extra["xPaddingBytes"] = "100-1000"
    xmux_mode = str(x.get("xmux") or "off").strip()
    if xmux_mode in XHTTP_XMUX_PRESETS:
        extra["xmux"] = XHTTP_XMUX_PRESETS[xmux_mode]["xray"]
    if not extra:
        return ""
    return "&extra=" + _q(json.dumps(extra, separators=(",", ":")))


def share_links(state: dict) -> dict[str, str]:
    """share_links。."""
    host = state["domain"]
    ports = state["ports"]
    r = state["reality"]
    x = state.get("xhttp") or {}
    uuid = state["uuid"]
    xhttp_host = (x.get("host") or "").strip() or r["server_name"]
    xhttp_path = x.get("path") or XHTTP_PATH

    links: dict[str, str] = {}

    links["vless-reality"] = (
        f"vless://{uuid}@{host}:{ports['reality']}"
        # flow 必须与服务端 xray_config._reality_inbound 的 xtls-rprx-vision 一致,
        # 否则 Reality+Vision 双端不匹配会导致握手失败 (技术文档 §7.2)
        f"?encryption=none&flow=xtls-rprx-vision&security=reality&type=tcp"
        f"&pbk={_pbk(r['public_key'])}&sid={r['short_id']}"
        f"&sni={_q(r['server_name'])}&fp=chrome&spx=%2F"
        f"#{_q(_node_name('vless-reality'))}"
    )

    xhttp_extra = _xhttp_extra_query(x)
    links["vless-xhttp"] = (
        f"vless://{uuid}@{host}:{ports['xhttp']}"
        f"?encryption=none&security=reality&type=xhttp"
        f"&path={_q(xhttp_path)}&host={_q(xhttp_host)}&mode={_q(x.get('mode') or 'auto')}"
        f"{xhttp_extra}"
        f"&pbk={_pbk(r['public_key'])}&sid={r['short_id']}"
        f"&sni={_q(r['server_name'])}&fp=chrome&spx=%2F"
        f"#{_q(_node_name('vless-xhttp'))}"
    )

    links["vless-ws"] = (
        f"vless://{uuid}@{host}:443"
        f"?type=ws&security=tls&path={_q(WS_PATH)}"
        f"&host={_q(host)}&sni={_q(host)}&fp=chrome&alpn=http%2F1.1"
        f"&allowInsecure={1 if _insecure(state) else 0}"
        f"#{_q(_node_name('vless-ws'))}"
    )

    links["trojan"] = (
        f"trojan://{_q(state['trojan_password'])}@{host}:{ports['trojan']}"
        f"?type=tcp&security=tls&sni={_q(host)}&fp=chrome"
        f"&allowInsecure={1 if _insecure(state) else 0}"
        f"#{_q(_node_name('trojan'))}"
    )

    # authority 的端口必须是单个整数。旧写法把逗号列表塞进 host 端口位, 官方
    # Hysteria 客户端能识别, 但 Shadowrocket / 标准 URI 解析器会直接抛
    # "Port could not be cast to integer", 最终整份订阅导入失败。
    # 跳跃列表统一走 mport; 客户端不支持跳跃时仍可连接主端口, 兼容性更好。
    hop_ports = _hysteria_hop_span(state)
    _raw_obfs = state.get("hysteria_obfs")
    hy_obfs = _raw_obfs if isinstance(_raw_obfs, dict) else {}
    obfs_pw = str(hy_obfs.get("password") or "").strip() if hy_obfs.get("enabled") else ""
    obfs_q = f"&obfs=salamander&obfs-password={_q(obfs_pw)}" if obfs_pw else ""
    hy_insecure = 1 if _hysteria_insecure(state) else 0
    hy_pin = hysteria_config.self_signed_cert_pin(state) if hy_insecure else ""
    pin_q = f"&pinSHA256={_q(hy_pin)}" if hy_pin else ""
    links["hysteria2"] = (
        f"hysteria2://{_q(state['hysteria_password'])}@{host}:{ports['hysteria']}"
        f"?sni={_q(host)}&insecure={hy_insecure}{pin_q}"
        f"&mport={_q(hop_ports)}{obfs_q}"
        f"#{_q(_node_name('hysteria2'))}"
    )

    # 链式中转节点: 地址/密钥是**本机**的 (客户端连本机), 出口在落地服务器那一侧 ——
    # 因此对客户端来说它就是"多了个普通 Reality 节点", 中转链路完全透明。
    for entry in (state.get("chain") or {}).get("entries") or []:
        if not entry.get("enabled", True) or not entry.get("local_port"):
            continue
        # flow 必须显式留空: 链式入站是 flow: ""。缺省字段时部分 URI 客户端会按
        # Vision 去握手, 与服务端对不上。packetEncoding=xudp 与 Clash / sing-box 对齐。
        links[f"chain-{entry['id']}"] = (
            f"vless://{uuid}@{host}:{int(entry['local_port'])}"
            f"?encryption=none&flow=&security=reality&type=tcp"
            f"&packetEncoding=xudp"
            f"&pbk={_pbk(r['public_key'])}&sid={r['short_id']}"
            f"&sni={_q(r['server_name'])}&fp=chrome&spx=%2F"
            f"#{_q(chain_node_name(entry))}"
        )

    return links


def enabled_links(state: dict) -> list[tuple[str, str]]:
    """[(node_id, link)] — 仅包含启用中的节点: 先是 5 个主力节点(preferred_node 优先), 再是链式中转节点。."""
    links = share_links(state)
    nodes = state.get("nodes", {})
    order = [n["id"] for n in config.NODES]
    preferred = str((state.get("ai") or {}).get("preferred_node") or "")
    if preferred in order and nodes.get(preferred, True):
        order = [preferred] + [nid for nid in order if nid != preferred]
    out = [(nid, links[nid]) for nid in order if nodes.get(nid, True) and links.get(nid)]
    out += [(nid, link) for nid, link in links.items() if nid.startswith("chain-")]
    return out


# ---------------------------------------------------------------- 订阅: base64

def subscription_content(state: dict, exit_mode: str | None = None) -> str:
    """仅包含启用节点的链接 (换行分隔)。."""
    mode = exit_mode_of(state, exit_mode)
    return "\n".join(link for _, link in ordered_links_for_exit(state, mode))


def subscription_b64(state: dict, exit_mode: str | None = None) -> str:
    """subscription_b64。."""
    return base64.b64encode(subscription_content(state, exit_mode).encode("utf-8")).decode("ascii")


# ---------------------------------------------------------------- 订阅: Clash

def _clash_proxy(state: dict, node_id: str) -> dict | None:  # noqa: C901, PLR0911, PLR0912
    host = state["domain"]
    ports = state["ports"]
    r = state["reality"]
    x = state.get("xhttp") or {}

    use_mptcp = bool(state.get("mptcp"))

    def _with_mptcp(p: dict) -> dict:
        if use_mptcp:
            p["mptcp"] = True
        return p

    entry = chain_entry_of(state, node_id)
    if entry is not None:
        # 链式中转节点: 客户端连本机 (Reality), 出网走落地端
        # 链式中转入站必须使用 flow: "" (无 Vision): 避免向代理出站二次 splice 导致握手冲突超时
        return _with_mptcp({
            "name": chain_node_name(entry),
            "type": "vless",
            "server": host,
            "port": int(entry["local_port"]),
            "uuid": state["uuid"],
            "udp": True,
            "tls": True,
            "flow": "",
            "servername": r["server_name"],
            "client-fingerprint": "chrome",
            "network": "tcp",
            "packet-encoding": "xudp",
            "reality-opts": {
                "public-key": _pbk(r["public_key"]),
                "short-id": r["short_id"],
                "support-x25519mlkem768": r.get("support_x25519mlkem768", True),
            },
        })
    if node_id == "vless-reality":
        return _with_mptcp({
            "name": _node_name(node_id),
            "type": "vless",
            "server": host,
            "port": ports["reality"],
            "uuid": state["uuid"],
            "udp": True,
            "tls": True,
            "flow": "xtls-rprx-vision",
            "servername": r["server_name"],
            "client-fingerprint": "chrome",
            "network": "tcp",
            "packet-encoding": "xudp",
            "reality-opts": {
                "public-key": _pbk(r["public_key"]),
                "short-id": r["short_id"],
                # Xray 26.11.9 要求混合 key_share；mihomo 1.19.32 默认会移除它。  # noqa: RUF003
                # 老服务端可显式关闭，不能把产品版本号当作握手兼容性的证明。  # noqa: RUF003
                "support-x25519mlkem768": r.get("support_x25519mlkem768", True),
            },
        })
    if node_id == "vless-xhttp":
        if not CLASH_XHTTP:
            return None
        xhttp_opts: dict = {
            "path": x.get("path") or XHTTP_PATH,
            "host": (x.get("host") or "").strip() or r["server_name"],
            "mode": x.get("mode") or "auto",
        }
        if x.get("padding"):
            xhttp_opts["x-padding-bytes"] = "100-1000"
        xmux_mode = str(x.get("xmux") or "off").strip()
        if xmux_mode in XHTTP_XMUX_PRESETS:
            xhttp_opts["reuse-settings"] = dict(XHTTP_XMUX_PRESETS[xmux_mode]["clash"])
        return _with_mptcp({
            "name": _node_name(node_id),
            "type": "vless",
            "server": host,
            "port": ports["xhttp"],
            "uuid": state["uuid"],
            "udp": True,
            "tls": True,
            "servername": r["server_name"],
            "client-fingerprint": "chrome",
            "network": "xhttp",
            "packet-encoding": "xudp",
            "xhttp-opts": xhttp_opts,
            "reality-opts": {
                "public-key": _pbk(r["public_key"]),
                "short-id": r["short_id"],
                "support-x25519mlkem768": r.get("support_x25519mlkem768", True),
            },
        })
    if node_id == "vless-ws":
        return _with_mptcp({
            "name": _node_name(node_id),
            "type": "vless",
            "server": host,
            "port": 443,
            "uuid": state["uuid"],
            "udp": True,
            "tls": True,
            "servername": host,
            "alpn": ["http/1.1"],
            "skip-cert-verify": _insecure(state),
            "client-fingerprint": "chrome",
            "network": "ws",
            "packet-encoding": "xudp",
            "ws-opts": {
                "path": WS_PATH,
                "headers": {"Host": host},
                "max-early-data": 2048,
                "early-data-header-name": "Sec-WebSocket-Protocol",
            },
        })
    if node_id == "trojan":
        return _with_mptcp({
            "name": _node_name(node_id),
            "type": "trojan",
            "server": host,
            "port": ports["trojan"],
            "password": state["trojan_password"],
            "udp": True,
            "sni": host,
            "alpn": ["http/1.1", "h2"],
            "skip-cert-verify": _insecure(state),
            "client-fingerprint": "chrome",
        })
    if node_id == "hysteria2":
        hy_insecure = _hysteria_insecure(state)
        proxy: dict[str, Any] = {
            "name": _node_name(node_id),
            "type": "hysteria2",
            "server": host,
            "password": state["hysteria_password"],
            "sni": host,
            "alpn": ["h3"],
            "skip-cert-verify": hy_insecure,
            "client-fingerprint": "chrome",
        }
        hy_cc = str(state.get("hysteria_congestion") or "negotiated").strip()
        if hy_cc in hysteria_config.BBR_PROFILES:
            proxy["bbr-profile"] = hy_cc
        hop = _hysteria_hop_span(state)
        if "," in hop or "-" in hop:
            proxy["ports"] = hop
            proxy["hop-interval"] = 30
        else:
            proxy["port"] = int(hop)
        _raw_obfs = state.get("hysteria_obfs")
        hy_obfs = _raw_obfs if isinstance(_raw_obfs, dict) else {}
        if hy_obfs.get("enabled") and str(hy_obfs.get("password") or "").strip():
            proxy["obfs"] = "salamander"
            proxy["obfs-password"] = str(hy_obfs["password"]).strip()
        return proxy
    return None


def _groups_for(  # noqa: PLR0913, PLR0917
    names: list[str],
    tpl: str,
    preferred_name: str = "",
    landing: list[str] | None = None,
    exit_mode: str = "smart",
    auto_names: list[str] | None = None,
    default_chain: str = "",
) -> list[dict]:
    """节点直接内联时的策略组 (手机/电脑端订阅, 以及单服务器的路由器配置)。.

    节点全关时也要产出可用的配置: 策略组退化为只含 DIRECT。
    `♻️ 自动选择` 只在有节点时才定义, 所以候选列表里也必须跟着省掉 —— 以前无条件把它
    写进 `🚀 节点选择`, 于是"节点全关"时 mihomo 会因为引用到一个不存在的策略组直接
    拒绝加载整份订阅。.
    P1-10: 当 AI 中央大脑指定了 preferred_node 且对应节点在列时, 将其置于 `🚀 节点选择`
    首位 (位于 `♻️ 自动选择` 之前), 使 Clash/mihomo 遵循 AI 主节点切换。.
    .
    """
    auto_names = list(auto_names) if auto_names is not None else entry_names_of(names)
    landing = list(landing) if landing is not None else [n for n in names if "链式" in n]
    has_auto = bool(auto_names)
    has_chain = bool(landing)
    groups: list[dict] = []
    if has_auto:
        groups.append(
            {
                "name": G_AUTO,
                "type": "url-test",
                "url": HEALTH_URL,
                # 300 秒太慢: 入口被按比例丢包时, 面板与内核都只看单条连接的结果, 五分钟才
                # 重新判一次, 这段时间全屋都卡着。60 秒 + lazy:false (没被选中也照测) 才够
                # 快; tolerance 是别为一点延迟抖动来回换节点。
                "interval": 60,
                "lazy": False,
                "tolerance": 50,
                "proxies": auto_names,
            },
        )
    if has_chain:
        # 独立「🚪 入口服务器」纯入口协议池:
        #   1) 仅含入口主力协议 (绝不混入链式节点), 让用户随时一键回到纯入口网络;
        #   2) AI 零断流热切仅调整本组, 不会把用户已选的链式落地出口误切回入口。
        entry_members = _dedup(
            ([preferred_name] if preferred_name and preferred_name in auto_names else [])
            + ([G_AUTO] if has_auto else [])
            + auto_names
            + ["DIRECT"],
        )
        groups.append({"name": G_ENTRY, "type": "select", "proxies": entry_members})
        if exit_mode == "landing" and default_chain and default_chain in names:
            select_members = _dedup(
                [default_chain, G_ENTRY, G_LANDING] + ([G_AUTO] if has_auto else []) + names + ["DIRECT"],
            )
        else:
            select_members = _dedup(
                [G_ENTRY, G_LANDING] + ([G_AUTO] if has_auto else []) + names + ["DIRECT"],
            )
        # 落地组在所有出口模式下均保留全部链式节点 + 🚪 入口服务器:
        # 无需修改订阅 URL, 客户端内随时可在链式落地与入口服务器之间自由互切。
        # 注意: 绝不能再把 G_SELECT 放进 G_LANDING (G_SELECT 已含 G_LANDING, 互指成环)。
        landing_members = _dedup([G_ENTRY, *landing]) if exit_mode == "entry" else _dedup([*landing, G_ENTRY])
        landing_group = {"name": G_LANDING, "type": "select", "proxies": landing_members}
        streaming_members = (
            _dedup([G_ENTRY, G_LANDING] + ([G_AUTO] if has_auto else []) + names + [G_SELECT, "DIRECT"])
            if exit_mode == "entry"
            else _dedup([G_LANDING, G_ENTRY] + ([G_AUTO] if has_auto else []) + names + [G_SELECT, "DIRECT"])
        )
    else:
        if preferred_name and preferred_name in names and "链式" not in preferred_name:
            select_members = _dedup([preferred_name] + ([G_AUTO] if has_auto else []) + names + ["DIRECT"])
        else:
            select_members = _dedup(([G_AUTO] if has_auto else []) + names + ["DIRECT"])
        landing_group = {"name": G_LANDING, "type": "select", "proxies": [G_SELECT]}
        streaming_members = _dedup(([G_AUTO] if has_auto else []) + names + [G_SELECT, "DIRECT"])
    # AI 与验证码只维护一个落地选择，不能独立测速后选出两个不同的公网 IP。  # noqa: RUF003
    ai_group = {"name": G_AI, "type": "select", "proxies": [G_LANDING]}
    streaming_group = {
        "name": G_STREAMING,
        "type": "select",
        "proxies": streaming_members,
    }
    groups += [
        {"name": G_SELECT, "type": "select", "proxies": select_members},
        ai_group,
        streaming_group,
        landing_group,
        {"name": G_DIRECT, "type": "select", "proxies": ["DIRECT", G_SELECT]},
        {"name": G_ADS, "type": "select", "proxies": ["REJECT", "REJECT-DROP", "DIRECT"]},
        {
            "name": G_FINAL,
            "type": "select",
            # direct 模板下"漏网之鱼"默认直连, 其余模板默认交给节点选择
            "proxies": [G_SELECT, "DIRECT"] if tpl != "direct" else ["DIRECT", G_SELECT],
        },
    ]
    return groups


def management_direct_rules(base: str) -> list[str]:
    """面板自己的地址必须**直连** —— 它是管理面, 不是一条"分流偏好"。.

    为什么非这样不可 (真机 8.64): 面板域名跟着规则走 🐟 漏网之鱼时, "更新客户端"这条通路
    就成了"要连上面板, 得先连上代理; 而代理的节点正好也在面板那台机器上"。节点一挂,
    路由器连面板都连不上 —— 面板上显示离线、点更新报"取不到面板的安装脚本", 而这一刻
    **恰恰最需要**把面板连上、拉一份配置把自己救回来。死锁。

    面板直连可达不是"要不要"的问题, 而是装机的前提: 用户拿到的那行命令就是在**还没有
    任何代理**的路由器上 `wget 面板地址` 执行的。既然装机时能直连, 之后就不该把它塞进
    代理里。

    规则里写死 `DIRECT` (而不是走 🎯 全球直连 那个可切换的组): 管理面不该跟着用户"把
    国内流量也代理掉"的偏好走 —— 那条路要被用户切到节点上, 又会回到上面那个死锁。

    只取地址里的**主机名**, 不记具体 IP: 面板换 IP、挂 CDN 都不用改这条规则。.
    .
    """
    try:
        host = (urlsplit(base).hostname or "").strip().lower()
    except ValueError:
        return []
    if not host:
        return []
    # 裸 IP 的 base (bootstrap 阶段的面板 ip:port): 域名规则匹配不上, 用 IP 规则。
    # no-resolve: 目的地址已经是 IP, 不需要再查一次 DNS。
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        kind = "IP-CIDR6" if addr.version == 6 else "IP-CIDR"  # noqa: PLR2004
        return [f"{kind},{addr}/{addr.max_prefixlen},DIRECT,no-resolve"]
    return [f"DOMAIN-SUFFIX,{host},DIRECT"]


def _clash_ad_rules(state: dict, geo: bool = True) -> list[str]:  # noqa: FBT001, FBT002
    """生成 Clash 格式的广告拦截与防误杀白名单规则。."""
    rules: list[str] = []
    allowlist = ad_allowlist_of(state)
    for d in allowlist:
        rules.append(f"DOMAIN-SUFFIX,{d},{G_DIRECT}")  # noqa: PERF401
    ad_cfg = ad_settings_of(state)
    if ad_cfg["block_ads"]:
        if geo:
            rules.append(f"GEOSITE,category-ads-all,{G_ADS}")
        for d in COMMERCIAL_ADS_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_ADS}")  # noqa: PERF401
    if ad_cfg["block_tracking"]:
        for d in TRACKING_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_ADS}")  # noqa: PERF401
    if ad_cfg["block_malicious"]:
        for d in MALICIOUS_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_ADS}")  # noqa: PERF401
    return rules


def clash_rules(state: dict, template: str | None = None, *, geo: bool = True,  # noqa: C901, PLR0912
                base: str = "") -> list[str]:
    """Clash 配置与预估器共用的有序规则；base 表示路由器管理面直连。."""
    tpl = template_of(state, template)
    custom = custom_rules_of(state)
    custom_rules_clash = _custom_clash_rules(custom)

    if tpl in ("smart", "precision"):
        # 顺序即优先级: 自定义规则 → 广告拦截 → AI/流媒体/落地 → 国内 App 直连 → 通用 geo 直连 → 漏网之鱼。
        # 用户自定义规则最优先 (Layer 0.5); 落地与 AI 规则必须早于国内直连;
        # 国内 App 直连层早于通用 geo 规则, 而且**不依赖数据库** —— 降级配置里它是
        # 唯一的国内直连来源 (见 CN_DIRECT_DOMAINS 的说明)。
        rules = []
        rules += custom_rules_clash
        rules += _clash_ad_rules(state, geo)
        # AI 核心服务走 AI 专线
        for d in AI_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_AI}")
        # 国际流媒体走流媒体专线
        for d in STREAMING_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_STREAMING}")
        if geo:
            for g in STREAMING_GEOSITES:
                rules.append(f"GEOSITE,{g},{G_STREAMING}")
        # 纯净度检测 / 边缘人机验证 / 国际支付走落地节点
        for d in PURITY_LANDING_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_LANDING}")
        rules += _cn_direct_rules(geo)
        if geo:
            rules.append(f"GEOSITE,private,{G_DIRECT}")
        # GEOIP,LAN 是内建判断 (私有地址), 不需要数据库 —— 降级时也留着
        rules.append(f"GEOIP,LAN,{G_DIRECT},no-resolve")
        if geo:
            rules.append(f"GEOIP,CN,{G_DIRECT},no-resolve")
        rules.append(f"MATCH,{G_FINAL}")
    elif tpl == "global":
        rules = []
        rules += custom_rules_clash
        rules += _clash_ad_rules(state, geo)
        for d in AI_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_AI}")
        for d in STREAMING_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_STREAMING}")
        for d in PURITY_LANDING_DOMAINS:
            rules.append(f"DOMAIN-SUFFIX,{d},{G_LANDING}")
        rules += [f"GEOIP,LAN,{G_DIRECT},no-resolve", f"MATCH,{G_SELECT}"]
    else:  # direct: 不依赖任何 geo 数据 (无需下载), 自定义规则照常生效
        rules = []
        rules += custom_rules_clash
        rules.append(f"MATCH,{G_FINAL}")

    # 管理面 (面板自己) 的直连规则放在**最前面**: 上面哪一档模板都不该把"连面板"这件事
    # 交给代理 —— 见 management_direct_rules。只有路由器端有 base (手机/电脑那份订阅
    # 不带面板地址, 也就没有这条): 路由器上没有第二条路可以走, 面板连不上就什么都修不了。
    if base:
        rules = management_direct_rules(base) + rules

    return rules


def clash_profile(  # noqa: C901, PLR0912, PLR0913, PLR0917
    state: dict,
    template: str | None = None,
    router: bool = False,  # noqa: FBT001, FBT002
    device: str = "",
    skeleton: bool = False,  # noqa: FBT001, FBT002
    geo: bool = True,  # noqa: FBT001, FBT002
    base: str = "",
    tproxy: bool = True,  # noqa: FBT001, FBT002
    datapath: str = "tun",
    ipv6: bool = False,  # noqa: FBT001, FBT002
    mtu: int = 1500,
    exit_mode: str | None = None,
) -> str:
    """Clash / mihomo 配置。.

    `router=True` 时输出路由器端专用版本: 多出 tun / dns / 嗅探三段, 由路由器
    整机接管全屋流量 (见 ROUTER_DNS / ROUTER_TUN 上面的说明)。
    `device` 只用于注释里标注是哪台设备拉的, 不影响配置内容。

    `base` 是面板自己的对外地址 (仅路由器端用): 分流数据库的下载地址指向面板,
    而不是让路由器自己翻墙去 GitHub —— 装机时它还没有任何代理可用。
    `geo=False` 是**降级**: 面板暂时给不出数据库时, 输出一份不引用 geo 的规则
    (少一层国内直连与广告拦截, 但能跑起来), 等数据到位后 agent 会自己换回来。
    `datapath` 是设备侧**探测出来的数据面**: tun / tproxy / redirect / none。只有
    `tun` 才给 `tun` 段 —— 建不出 TUN 设备的机器 (原厂 21.02 / 内核 5.4) 带着它,
    mihomo 启动时建 tun 失败, 整份配置起不来 (见 README 8.45)。tproxy / redirect
    都用 `redir-port` + `dns.listen` 那一条路, 配置本身一样, 差别在防火墙侧。
    `ipv6=True` 表示这台设备的数据面**能一并接管 IPv6**: 顶层 `ipv6` 与 `dns.ipv6`
    一起打开。不能接管时保持 v4-only，由防火墙拦截或设备另行处理 IPv6；能力限制由
    设备侧如实上报 (caps 的 `why.ipv6`)，不能把关闭 AAAA 当作系统 IPv6 已停用。
    `tproxy=False` 同理, 是设备侧的能力: 那台路由器没有 nft/tproxy 时不要写
    `auto-redirect` (它会让 tun 建不起来), 见 router_tun。.
    .
    """
    proxies: list[dict] = []
    skipped: list[str] = []
    preferred_id = str((state.get("ai") or {}).get("preferred_node") or "").strip()
    preferred_name = ""
    for node_id, _ in enabled_links(state):
        proxy = _clash_proxy(state, node_id)
        if proxy:
            proxies.append(proxy)
            if preferred_id and node_id == preferred_id:
                preferred_name = str(proxy["name"])
        else:
            skipped.append(_node_name(node_id))

    tpl = template_of(state, template)
    mode = exit_mode_of(state, exit_mode)
    names = [p["name"] for p in proxies]
    auto_names = entry_names_of(names)
    default_chain = default_chain_node_name(state)
    # 多服务器模式 (skeleton): 节点不在这份配置里, 而是由路由器挂成若干个
    # proxy-provider。这里只出"骨架" —— 端口 / DNS / tun / 嗅探 / 规则都在,
    # 唯独 providers 与组的成员留空, 由路由器按行填 (见 router-install.sh)。
    # 用"空结构"而不是自定义标记, 是为了让骨架本身就一份合法的 mihomo 配置:
    # 出问题时能直接拿它去跑, 不用先做文本替换。
    if skeleton:
        groups: list[dict] = [
            {
                "name": G_AUTO, "type": "url-test", "url": HEALTH_URL,
                "interval": 60, "lazy": False, "tolerance": 50, "use": [],
                "filter": "^((?!链式).)*$",
            },
            {
                "name": G_ENTRY, "type": "select", "use": [],
                "filter": "^((?!链式).)*$",
                "proxies": [G_AUTO, "DIRECT"],
            },
            # 注意成员顺序: mihomo 组装 select 组时**先把内联 proxies 放前面**, provider
            # 的节点跟在后面, 而 select 的默认值就是第一个成员。这里把 🚪 入口服务器 /
            # 🌍 落地节点 显式前置, 用户在路由器 LuCI 或 Clash 面板里随时一键互切。
            {"name": G_SELECT, "type": "select", "use": [], "proxies": (
                [G_LANDING, G_ENTRY, G_AUTO, "DIRECT"] if mode == "landing" else [G_ENTRY, G_LANDING, G_AUTO, "DIRECT"]
            )},
            # 落地组: 从各 provider 的节点里挑名字含"链式"的 (多服务器模式的节点名
            # 带面板域名前缀, 但"链式"这个标记保留)。filter 匹配不到任何节点时,
            # 兜底成员"节点选择"保证这个组永远可用。
            {
                "name": G_AI,
                "type": "select",
                "proxies": [G_LANDING],
            },
            {
                "name": G_STREAMING,
                "type": "select",
                "use": [],
                "proxies": (
                    [G_ENTRY, G_LANDING, G_AUTO, G_SELECT, "DIRECT"]
                    if mode == "entry"
                    else [G_LANDING, G_ENTRY, G_AUTO, G_SELECT, "DIRECT"]
                ),
            },
            {
                "name": G_LANDING,
                "type": "select",
                "use": [],
                "filter": "(?i)链式",
                "proxies": [G_ENTRY, G_SELECT] if mode == "entry" else [G_SELECT],
            },
            {"name": G_DIRECT, "type": "select", "proxies": ["DIRECT", G_SELECT]},
            {"name": G_ADS, "type": "select", "proxies": ["REJECT", "REJECT-DROP", "DIRECT"]},
            {
                "name": G_FINAL,
                "type": "select",
                "proxies": [G_SELECT, "DIRECT"] if tpl != "direct" else ["DIRECT", G_SELECT],
            },
        ]
    else:
        groups = _groups_for(
            names, tpl, preferred_name=preferred_name, landing=landing_names_for(state, names),
            exit_mode=mode, auto_names=auto_names, default_chain=default_chain,
        )

    rules = clash_rules(state, tpl, geo=geo, base=base if router else "")

    # 分流数据库下载地址: mihomo 默认从 GitHub 拉取, 在受限网络下会超时
    # (实测: 首次拉取失败会导致整个订阅加载失败)。这里改成可用镜像,
    # 客户端首次导入时仍能自动拿到 geoip/geosite 数据。
    geox = {
        "mmdb": GEOX_BASE + "geoip.metadb",
        "geoip": GEOX_BASE + "geoip.dat",
        "geosite": GEOX_BASE + "geosite.dat",
        "asn": GEOX_BASE + "GeoLite2-ASN.mmdb",
    }
    if router and base:
        # 路由器端: 数据库由面板分发 —— 路由器只需要能访问面板 (它装机时没有任何代理,
        # 连不上 GitHub 是常态)。命令里两边都是同一个地址, 所以有面板就不该再回 GitHub。
        geox["mmdb"] = base.rstrip("/") + GEO_PATH + "geoip.metadb"
        geox["geosite"] = base.rstrip("/") + GEO_PATH + "geosite.dat"
    if router:
        # 路由器端: 键的书写顺序 = 运维时 cat 一眼的阅读顺序 (端口 → 内核参数 →
        # 分流数据 → 节点)。
        profile = {
            "mixed-port": 7890,          # 局域网里手动填代理地址时用
            "redir-port": 7892,          # TCP 透明代理 (tproxy 回退模式)
            "tproxy-port": 7893,         # TCP/UDP 透明代理 (tproxy 回退模式)
            "allow-lan": True,
            "bind-address": "*",
            "mode": "rule",
            "log-level": "warning",
            # 设备的数据面能覆盖 v6 时才开。开着它 mihomo 会给 tun 分配 v6 地址、
            # auto-route 一并管 v6; 覆盖不到时保持 v4-only, 并由设备上报"IPv6 未接管"
            # (真话), 而不是留一个看起来接管了、实际漏出去的假象。
            "ipv6": bool(ipv6),
            "routing-mark": 0x1ff,
            # 并发建连 + 统一延迟: 多设备同时上网时体感差别明显
            "tcp-concurrent": True,
            "unified-delay": True,
            # 路由器没有进程匹配能力, 关掉省 CPU
            "find-process-mode": "off",
            "global-client-fingerprint": "chrome",
            "keep-alive-interval": 30,
            "keep-alive-idle": 15,
            # 本机控制口: 安装脚本用它做健康检查, 也留作以后"只重载不断连"的入口
            "external-controller": "127.0.0.1:9090",
            # store-selected 故意关掉: 面板才是开关的唯一出处, 路由器不需要记住
            # "上次手选了哪个节点"。开着它有个真机踩过的坑 —— 开机瞬间节点还没加载
            # (provider 还没拉下来) 时 mihomo 会把组落到 DIRECT 并**记住**,
            # 之后节点回来了也照样直连: 表现就是"全是超时, 页面加载极慢"。
            "profile": {"store-selected": False, "store-fake-ip": True},
            "sniffer": {
                "enable": True,
                "sniff": {
                    "HTTP": {"ports": [80, "8080-8880"]},
                    "TLS": {"ports": [443, 8443]},
                    "QUIC": {"ports": [443, 8443]},
                },
                # 这两类域名被嗅探后推送/米家设备的证书校验会出问题, 跳过
                "skip-domain": ["Mijia Cloud", "+.push.apple.com"],
            },
            "dns": router_dns(geo, ipv6, tpl),
            "tun": router_tun(tproxy, mtu),
            "geox-url": geox,
            # 多服务器模式: 节点由路由器挂成 proxy-providers, 这里留一个空 map 当锚点
            **({"proxy-providers": {}} if skeleton else {"proxies": proxies}),  # type: ignore[dict-item]
            "proxy-groups": groups,
            "rules": rules,
        }
        # tun 段只在真的能建出 TUN 设备时给。带着它去 redirect / tproxy 模式的机器上,
        # mihomo 会尝试建设备并失败 —— "配置看着没错、内核却起不来"就是这么来的。
        if str(datapath or "tun").strip().lower() != "tun":
            profile.pop("tun", None)
    else:
        profile = {
            "mixed-port": 7890,
            "allow-lan": False,
            "mode": "rule",
            "log-level": "info",
            # 桌面/手机端同步开启并发建连、统一真实握手测速与 SNI 嗅探 (此前仅路由器端启用)
            "tcp-concurrent": True,
            "unified-delay": True,
            "global-client-fingerprint": "chrome",
            "keep-alive-interval": 30,
            "keep-alive-idle": 15,
            "profile": {"store-selected": True, "store-fake-ip": True},
            "sniffer": {
                "enable": True,
                "sniff": {
                    "HTTP": {"ports": [80, "8080-8880"]},
                    "TLS": {"ports": [443, 8443]},
                    "QUIC": {"ports": [443, 8443]},
                },
                "skip-domain": ["Mijia Cloud", "+.push.apple.com"],
            },
            "dns": {**router_dns(geo, False, tpl), "listen": "127.0.0.1:7874"},  # noqa: FBT003
            "geox-url": geox,
            "proxies": proxies,
            "proxy-groups": groups,
            "rules": rules,
        }
    tpl_note = (
        " (国内直连 + 广告拦截)" if tpl == "smart"
        else " (精细业务分流 + 广告拦截)" if tpl == "precision"
        else " (全部走代理)" if tpl == "global"
        else " (全部直连, 不下载 geo 数据)"
    )
    if router:
        dp = str(datapath or "tun").strip().lower()
        dp_head = {
            "tproxy": "# 全屋透明代理由 tproxy 接管 (路由器自身流量除外), DNS 走 fake-ip + 嗅探;",
            "redirect": "# 局域网 TCP 由 iptables REDIRECT 接管 (不含 UDP 与路由器自身), DNS 走 fake-ip;",
            "none": "# 未接管局域网: 只有手动把代理地址填成本机的设备会用到这份配置;",
        }.get(dp, "# 全屋透明代理由 tun + auto-route 接管, DNS 走 fake-ip + 嗅探;")
        head = [
            "# ZeroProxy 路由器客户端配置 — mihomo",
            "# 由面板自动生成, 请勿手改: 节点启停 / 端口变更 / 分流切换都会自动同步",
            f"# 分流模板: {tpl}{tpl_note}",
            f"# 出口模式: {mode}",
            dp_head,
            "# dnsmasq / 防火墙都不需要改动, 停掉内核即完全恢复原状",
        ]
        if device:
            # 设备名来自 /c/pair 的 model/hostname (外部输入): 换行会跳出行注释,
            # 在顶层插入任意键 —— 与已修的 ?tpl= 注入同类。
            head.append(f"# 设备: {_comment_safe(device)}")
        if tpl != "direct":
            head.append(
                "# 分流数据库 (GeoIP / GeoSite) 随安装由面板下发, 已放在本目录; "
                "geox-url 也指向面板, 无需访问 GitHub"
                if geo
                else "# 注意: 本机没有分流数据库, 这份配置不含国内直连与广告拦截规则",
            )
    else:
        head = [
            "# ZeroProxy 订阅 — Clash / mihomo",
            "# 直接导入 App 或保存为 config.yaml 使用; 订阅内容会随面板配置自动更新",
            f"# 分流模板: {tpl}{tpl_note}",
            f"# 出口模式: {mode}",
            "# 切换模板: 面板「高级设置 → 分流模板」, 或在订阅 URL 后加 ?rules=smart|global|direct",
            "# 切换出口: 订阅 URL 后加 ?exit=entry|smart|landing; entry 从入口出网, landing 走默认落地",
        ]
    if tpl != "direct" and not router:
        head.append("# 分流依赖客户端 geo 数据; 已内置 geox-url 镜像, 首次导入会自动下载")
    if skipped:
        head.append(f"# 本客户端不支持的节点已跳过: {', '.join(skipped)} (请用 sing-box / 单节点链接)")
    body = yaml.dump(profile, Dumper=_ClashDumper, allow_unicode=True, sort_keys=False, default_flow_style=False)
    return "\n".join(head) + "\n" + body


# ---------------------------------------------------------------- 订阅: sing-box

def _singbox_outbound(state: dict, node_id: str) -> dict | None:  # noqa: C901, PLR0911
    host = state["domain"]
    ports = state["ports"]
    r = state["reality"]
    x = state.get("xhttp") or {}
    tag = _node_name(node_id)
    use_mptcp = bool(state.get("mptcp"))

    def _with_mptcp(out: dict) -> dict:
        if use_mptcp:
            out["tcp_multi_path"] = True
        return out

    entry = chain_entry_of(state, node_id)
    if entry is not None:
        # 链式中转节点: 客户端连本机, 落地在对方那一侧
        # 链式中转入站必须使用 flow: "" (无 Vision): 避免向代理出站二次 splice 导致握手冲突超时
        return _with_mptcp({
            "type": "vless",
            "tag": chain_node_name(entry),
            "server": host,
            "server_port": int(entry["local_port"]),
            "uuid": state["uuid"],
            "flow": "",
            "packet_encoding": "xudp",
            "tls": {
                "enabled": True,
                "server_name": r["server_name"],
                "utls": {"enabled": True, "fingerprint": "chrome"},
                "reality": {
                    "enabled": True,
                    "public_key": _pbk(r["public_key"]),
                    "short_id": r["short_id"],
                },
            },
        })
    if node_id == "vless-reality":
        return _with_mptcp({
            "type": "vless",
            "tag": tag,
            "server": host,
            "server_port": ports["reality"],
            "uuid": state["uuid"],
            "flow": "xtls-rprx-vision",
            "packet_encoding": "xudp",
            "tls": {
                "enabled": True,
                "server_name": r["server_name"],
                "utls": {"enabled": True, "fingerprint": "chrome"},
                "reality": {
                    "enabled": True,
                    "public_key": _pbk(r["public_key"]),
                    "short_id": r["short_id"],
                },
            },
        })
    if node_id == "vless-xhttp":
        if not SINGBOX_XHTTP:
            return None
        # sing-box 上游 transport.type=http 仅兼容 XHTTP auto/stream-one (HTTP/2 单流),
        # 服务端切到 packet-up / stream-up 时跳过输出, 避免向 sing-box 下发注定握手失败的死节点。
        xmode = str(x.get("mode") or "auto").strip()
        if xmode not in ("auto", "stream-one"):
            return None
        return _with_mptcp({
            "type": "vless",
            "tag": tag,
            "server": host,
            "server_port": ports["xhttp"],
            "uuid": state["uuid"],
            "packet_encoding": "xudp",
            "transport": {
                "type": "http",
                "host": [(x.get("host") or "").strip() or r["server_name"]],
                "path": x.get("path") or XHTTP_PATH,
            },
            "tls": {
                "enabled": True,
                "server_name": r["server_name"],
                "utls": {"enabled": True, "fingerprint": "chrome"},
                "reality": {
                    "enabled": True,
                    "public_key": _pbk(r["public_key"]),
                    "short_id": r["short_id"],
                },
            },
        })
    if node_id == "vless-ws":
        return _with_mptcp({
            "type": "vless",
            "tag": tag,
            "server": host,
            "server_port": 443,
            "uuid": state["uuid"],
            "packet_encoding": "xudp",
            "transport": {
                "type": "ws",
                "path": WS_PATH,
                "headers": {"Host": host},
                "max_early_data": 2048,
                "early_data_header_name": "Sec-WebSocket-Protocol",
            },
            "tls": {
                "enabled": True,
                "server_name": host,
                "alpn": ["http/1.1"],
                "insecure": _insecure(state),
                "utls": {"enabled": True, "fingerprint": "chrome"},
            },
        })
    if node_id == "trojan":
        return _with_mptcp({
            "type": "trojan",
            "tag": tag,
            "server": host,
            "server_port": ports["trojan"],
            "password": state["trojan_password"],
            "tls": {
                "enabled": True,
                "server_name": host,
                "alpn": ["http/1.1", "h2"],
                "insecure": _insecure(state),
                "utls": {"enabled": True, "fingerprint": "chrome"},
            },
        })
    if node_id == "hysteria2":
        out: dict[str, Any] = {
            "type": "hysteria2",
            "tag": tag,
            "server": host,
            "password": state["hysteria_password"],
            "tls": {
                "enabled": True,
                "server_name": host,
                "alpn": ["h3"],
                "insecure": _hysteria_insecure(state),
            },
        }
        ports_list = sorted(_hysteria_ports(state))
        if len(ports_list) == 1:
            out["server_port"] = ports_list[0]
        else:
            out["server_ports"] = [f"{p}:{p}" for p in ports_list]
            out["hop_interval"] = "30s"
        _raw_obfs = state.get("hysteria_obfs")
        hy_obfs = _raw_obfs if isinstance(_raw_obfs, dict) else {}
        if hy_obfs.get("enabled") and str(hy_obfs.get("password") or "").strip():
            out["obfs"] = {"type": "salamander", "password": str(hy_obfs["password"]).strip()}
        return out
    return None


def _singbox_rule_set(tag: str, name: str, next_gen: bool = False) -> dict:  # noqa: FBT001, FBT002
    """一条远程 rule-set 规则。.

    next_gen=True 走 1.14+ 的 http_clients 写法 (不写 download_detour);
    否则写 download_detour=direct, 保证下载不经过节点、也不依赖节点是否可用。.
    .
    """
    ruleset: dict = {
        "type": "remote",
        "tag": tag,
        "format": "binary",
        "url": f"{SRS_BASE}{name}",
    }
    if not next_gen:
        ruleset["download_detour"] = "direct"
    return ruleset


def singbox_profile(  # noqa: C901, PLR0912, PLR0915
    state: dict,
    template: str | None = None,
    next_gen: bool = False,  # noqa: FBT001, FBT002
    exit_mode: str | None = None,
) -> str:
    """sing-box 单文件配置。next_gen=True 面向 sing-box ≥1.14 (零废弃警告)。."""
    mode = exit_mode_of(state, exit_mode)
    outbounds: list[dict] = []
    preferred_id = str((state.get("ai") or {}).get("preferred_node") or "").strip()
    preferred_tag = ""
    for node_id, _ in ordered_links_for_exit(state, mode):
        out = _singbox_outbound(state, node_id)
        if out:
            outbounds.append(out)
            if preferred_id and node_id == preferred_id:
                preferred_tag = str(out["tag"])

    tags = [o["tag"] for o in outbounds]
    auto_tags = entry_names_of(tags)
    landing_tags = landing_names_for(state, tags)
    has_chain = bool(landing_tags)
    default_chain = default_chain_node_name(state)
    tpl = template_of(state, template)
    outbounds.append({"type": "direct", "tag": "direct"})

    if auto_tags:
        outbounds.append(
            {
                "type": "urltest",
                "tag": G_AUTO,
                "outbounds": auto_tags,
                "url": "http://www.gstatic.com/generate_204",
                # 1m 探活 + 50ms 容忍阈值: 相比原先 5m 故障切换快 5 倍, 同时避免微抖动频繁切节点
                "interval": "1m",
                "tolerance": 50,
                "idle_timeout": "30m",
            },
        )
    if has_chain:
        entry_members = _dedup(
            ([preferred_tag] if preferred_tag and preferred_tag in auto_tags else [])
            + ([G_AUTO] if auto_tags else [])
            + auto_tags
            + ["direct"],
        )
        entry_default = (
            preferred_tag if preferred_tag and preferred_tag in auto_tags
            else (G_AUTO if auto_tags else (auto_tags[0] if auto_tags else "direct"))
        )
        outbounds.append(
            {
                "type": "selector",
                "tag": G_ENTRY,
                "outbounds": entry_members,
                "default": entry_default,
            },
        )
        if mode == "landing" and default_chain and default_chain in tags:
            select_members = _dedup([default_chain, G_ENTRY, G_LANDING] + ([G_AUTO] if auto_tags else []) + tags + ["direct"])
            select_default = default_chain
        else:
            select_members = _dedup([G_ENTRY, G_LANDING] + ([G_AUTO] if auto_tags else []) + tags + ["direct"])
            select_default = G_ENTRY
        # 注意: 绝不能把 G_SELECT 放进 G_LANDING (G_SELECT 已含 G_LANDING,
        # 双向引用会触发 sing-box 1.14+ FATAL circular outbound dependency)。
        # G_ENTRY 已含全部入口节点与直连回退, 无需再回指 G_SELECT。
        landing_members = (
            _dedup([G_ENTRY, *landing_tags])
            if mode == "entry"
            else _dedup([*landing_tags, G_ENTRY])
        )
        landing_default = G_ENTRY if mode == "entry" else landing_tags[0]
        streaming_members = (
            _dedup([G_ENTRY, G_LANDING] + ([G_AUTO] if auto_tags else []) + tags + [G_SELECT, "direct"])
            if mode == "entry"
            else _dedup([G_LANDING, G_ENTRY] + ([G_AUTO] if auto_tags else []) + tags + [G_SELECT, "direct"])
        )
        streaming_default = G_ENTRY if mode == "entry" else G_LANDING
    else:
        # 同 Clash: 没有节点时 `♻️ 自动选择` 不存在, 选择组里不能引用它 (sing-box 会拒绝启动)
        if preferred_tag and preferred_tag in auto_tags:
            select_members = _dedup([preferred_tag] + ([G_AUTO] if auto_tags else []) + tags + ["direct"])
            select_default = preferred_tag
        else:
            select_members = _dedup(([G_AUTO] if auto_tags else []) + tags + ["direct"])
            select_default = G_AUTO if auto_tags else (tags[0] if tags else "direct")
        landing_members = [G_SELECT]
        landing_default = G_SELECT
        streaming_members = _dedup(([G_AUTO] if auto_tags else []) + tags + [G_SELECT, "direct"])
        streaming_default = G_AUTO if auto_tags else (tags[0] if tags else "direct")

    outbounds.append(
        {
            "type": "selector",
            "tag": G_SELECT,
            "outbounds": select_members,
            "default": select_default,
        },
    )
    outbounds.append(
        {
            "type": "selector",
            "tag": G_DIRECT,
            "outbounds": ["direct", G_SELECT],
            "default": "direct",
        },
    )
    outbounds.append(
        {
            "type": "selector",
            "tag": G_AI,
            "outbounds": [G_LANDING],
            "default": G_LANDING,
        },
    )
    outbounds.append(
        {
            "type": "selector",
            "tag": G_STREAMING,
            "outbounds": streaming_members,
            "default": streaming_default,
        },
    )
    outbounds.append(
        {
            "type": "selector",
            "tag": G_LANDING,
            "outbounds": landing_members,
            "default": landing_default,
        },
    )
    outbounds.append(
        {
            "type": "selector",
            "tag": G_FINAL,
            "outbounds": [G_SELECT, "direct"] if tpl != "direct" else ["direct", G_SELECT],
            "default": G_SELECT if tpl != "direct" else "direct",
        },
    )

    custom = custom_rules_of(state)
    custom_rules_sb = _custom_singbox_rules(custom)

    rule_set: list[dict] = []
    rules: list[dict] = [
        # sing-box 1.11 起 sniff 等 legacy inbound 字段被移除, 改用路由动作
        {"action": "sniff"},
    ]
    # 自定义规则在基础嗅探与私有 IP 放行后立刻生效 (Layer 0.5)
    rules += custom_rules_sb
    rules.append({"ip_is_private": True, "action": "route", "outbound": G_DIRECT})

    if tpl in ("smart", "precision"):
        ad_cfg = ad_settings_of(state)
        rule_sets = [_singbox_rule_set(tag, name, next_gen) for tag, name in smart_rule_sets()]
        if not ad_cfg["block_ads"]:
            rule_sets = [rs for rs in rule_sets if rs.get("tag") != "ads"]
        rule_set = rule_sets

        allowlist = ad_allowlist_of(state)
        if allowlist:
            rules.append({"domain_suffix": allowlist, "action": "route", "outbound": G_DIRECT})
        if ad_cfg["block_ads"]:
            rules.append({"rule_set": ["ads"], "action": "reject"})
            rules.append({"domain_suffix": list(COMMERCIAL_ADS_DOMAINS), "action": "reject"})
        if ad_cfg["block_tracking"]:
            rules.append({"domain_suffix": list(TRACKING_DOMAINS), "action": "reject"})
        if ad_cfg["block_malicious"]:
            rules.append({"domain_suffix": list(MALICIOUS_DOMAINS), "action": "reject"})
        # 业务分流: AI 专线
        rules.append(
            {"domain_suffix": list(AI_DOMAINS), "action": "route", "outbound": G_AI},
        )
        # 业务分流: 国际流媒体  # noqa: ERA001
        rules.append(
            {"domain_suffix": list(STREAMING_DOMAINS), "action": "route", "outbound": G_STREAMING},
        )
        rules.append(
            {
                "rule_set": [tag for tag, _ in STREAMING_RULE_SETS],
                "action": "route",
                "outbound": G_STREAMING,
            },
        )
        # 业务分流: 纯净度检测 / 边缘人机验证 / 国际支付  # noqa: ERA001
        rules.append(
            {"domain_suffix": list(PURITY_LANDING_DOMAINS), "action": "route", "outbound": G_LANDING},
        )
        # 国内 App 直连: 域名那批**不依赖 rule-set**, 所以没有网络也能生效
        rules.append(
            {"domain_suffix": list(CN_DIRECT_DOMAINS), "action": "route", "outbound": G_DIRECT},
        )
        rules.append(
            {
                "rule_set": [tag for tag, _ in CN_RULE_SETS] + ["cn-ip"],
                "action": "route",
                "outbound": G_DIRECT,
            },
        )
        final = G_SELECT
    elif tpl == "global":
        ad_cfg = ad_settings_of(state)
        allowlist = ad_allowlist_of(state)
        if allowlist:
            rules.append({"domain_suffix": allowlist, "action": "route", "outbound": G_DIRECT})
        if ad_cfg["block_ads"]:
            rule_set = [_singbox_rule_set(*ADS_RULE_SET, next_gen)]
            rules.append({"rule_set": ["ads"], "action": "reject"})
            rules.append({"domain_suffix": list(COMMERCIAL_ADS_DOMAINS), "action": "reject"})
        if ad_cfg["block_tracking"]:
            rules.append({"domain_suffix": list(TRACKING_DOMAINS), "action": "reject"})
        if ad_cfg["block_malicious"]:
            rules.append({"domain_suffix": list(MALICIOUS_DOMAINS), "action": "reject"})
        rules += [
            {"domain_suffix": list(AI_DOMAINS), "action": "route", "outbound": G_AI},
            {"domain_suffix": list(STREAMING_DOMAINS), "action": "route", "outbound": G_STREAMING},
            {"domain_suffix": list(PURITY_LANDING_DOMAINS), "action": "route", "outbound": G_LANDING},
        ]
        final = G_SELECT
    else:  # direct: 不引用任何远程 rule-set, 客户端零下载
        final = G_FINAL

    route: dict = {"rules": rules, "final": final}
    if rule_set:
        route = {"rule_set": rule_set, **route}

    profile: dict = {"log": {"level": "info", "timestamp": True}}
    if rule_set:
        # 远程 rule-set 落地缓存: 实测第二次启动零下载 (断网也能直接用上次数据)
        profile["experimental"] = {"cache_file": {"enabled": True}}
    if rule_set and next_gen:
        # 1.14+ 的写法: 显式声明下载用的 HTTP 客户端, 消除废弃警告
        profile["http_clients"] = [{"tag": DEFAULT_HTTP_CLIENT}]
        route["default_http_client"] = DEFAULT_HTTP_CLIENT
    profile["inbounds"] = [
        {
            "type": "mixed",
            "tag": "mixed-in",
            "listen": "127.0.0.1",
            "listen_port": 2080,
        },
    ]
    profile["outbounds"] = outbounds
    profile["route"] = route
    return json.dumps(profile, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 订阅出口

def provider_profile(state: dict, prefix: str = "") -> str:
    """路由器端多服务器模式: 单台面板的节点列表 (`?format=provider`)。.

    只出 `proxies`, 不出 rules / groups —— 路由器把每台面板的这份内容挂成一个
    mihomo `proxy-provider`, 合并与健康检查都由 mihomo 自己做, 面板之间不需要
    互相认识 (也就不会互相泄露凭据)。

    节点名带面板域名的前缀, 这是**必须**的: 两台面板各自有一个"东京-01"时, 同名
    节点会让 mihomo 拒绝加载整份配置 (README 里"两条链同名导不进来"是同一个原因)。
    用域名当默认前缀不需要路由器传任何参数 —— 域名本来就是每台面板唯一的。
    链式节点按 `default_out` 排在前面, 便于路由器多服务器组装 `🌍 落地节点` 时
    默认命中面板指定的默认出口。.
    """
    label = (prefix or str(state.get("domain") or "")).strip()
    ordinary: list[dict] = []
    chain_default: list[dict] = []
    chain_others: list[dict] = []
    for node_id, _ in enabled_links(state):
        proxy = _clash_proxy(state, node_id)
        if not proxy:
            continue
        if label:
            proxy["name"] = f"{label} · {proxy['name']}"
        entry = chain_entry_of(state, node_id)
        if entry is not None:
            if entry.get("default_out"):
                chain_default.append(proxy)
            else:
                chain_others.append(proxy)
        else:
            ordinary.append(proxy)
    proxies = ordinary + chain_default + chain_others
    head = [
        "# ZeroProxy 节点源 (mihomo proxy-provider) — 路由器端多服务器聚合用",
        "# 本文件只含节点; 规则 / DNS / tun 由路由器侧的骨架提供",
        f"# 节点名前缀: {_comment_safe(label) or '(无)'}",
    ]
    body = yaml.dump({"proxies": proxies}, Dumper=_ClashDumper, allow_unicode=True, sort_keys=False)
    return "\n".join(head) + "\n" + body


def router_skeleton(  # noqa: PLR0913, PLR0917
    state: dict,
    template: str | None = None,
    device: str = "",
    geo: bool = True,  # noqa: FBT001, FBT002
    base: str = "",
    tproxy: bool = True,  # noqa: FBT001, FBT002
    datapath: str = "tun",
    ipv6: bool = False,  # noqa: FBT001, FBT002
    mtu: int = 1500,
    exit_mode: str | None = None,
) -> str:
    """路由器端多服务器模式的骨架 (`?format=skeleton`)。.

    端口 / DNS / tun / 嗅探 / 分流规则都在, `proxy-providers` 是空 map、组的
    `use` 是空列表 —— 路由器按行填进它自己那几台服务器的 provider 定义。.
    .
    """
    return clash_profile(
        state, template, router=True, device=device, skeleton=True, geo=geo, base=base,
        tproxy=tproxy, datapath=datapath, ipv6=ipv6, mtu=mtu, exit_mode=exit_mode,
    )


def _singbox_dns_block(state: dict, template: str | None = None) -> dict:
    """面向 sing-box ≥1.14 客户端的防泄漏 DNS 分流段 (Android SFA 与 Mac/Windows 共用)。.

    AI / 纯净度风控域名走对应落地组 DNS (ai-dns / landing-dns), 保证 DNS 出口与
    流量出口完全一致; 国内应用与局域网域名走 local-dns 保持就近解析。.
    """
    tpl = template_of(state, template)
    dns_rules: list[dict] = []
    if tpl != "direct":
        dns_rules += [
            {"domain_suffix": list(AI_DOMAINS), "server": "ai-dns"},
            {"domain_suffix": list(PURITY_LANDING_DOMAINS), "server": "landing-dns"},
        ]
    dns_rules.append({"domain_suffix": ["lan", "local", "home.arpa"], "server": "local-dns"})
    if tpl in ("smart", "precision"):
        dns_rules.append({"domain_suffix": list(CN_DIRECT_DOMAINS), "server": "local-dns"})
        dns_rules.append({"rule_set": [tag for tag, _ in CN_RULE_SETS], "server": "local-dns"})
    return {
        "servers": [
            {"type": "local", "tag": "local-dns"},
            {"type": "https", "tag": "proxy-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": G_SELECT},
            {"type": "https", "tag": "ai-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": G_AI},
            {"type": "https", "tag": "landing-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": G_LANDING},
        ],
        "rules": dns_rules,
        "final": "local-dns" if tpl == "direct" else "proxy-dns",
        "strategy": "prefer_ipv4",
    }


def singbox_desktop_profile(state: dict, template: str | None = None, exit_mode: str | None = None) -> str:
    """Official macOS/Windows desktop sing-box >=1.14 profile with AI/landing/CN DNS alignment."""
    profile = json.loads(singbox_profile(state, template, next_gen=True, exit_mode=exit_mode))
    profile["dns"] = _singbox_dns_block(state, template)
    profile["route"]["default_domain_resolver"] = "local-dns"
    return json.dumps(profile, ensure_ascii=False, indent=2)


def singbox_mobile_profile(state: dict, template: str | None = None, exit_mode: str | None = None) -> str:
    """SFA / SFI >=1.14 mobile VPN profile; OS owns the TUN interface and permissions."""
    profile = json.loads(singbox_profile(state, template, next_gen=True, exit_mode=exit_mode))
    profile["inbounds"] = [{
        "type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
        "mtu": 1500, "auto_route": True, "stack": "system",
    }]
    profile["dns"] = _singbox_dns_block(state, template)
    # Node hostnames bootstrap through the mobile OS local resolver, not their own tunnel.
    profile["route"]["default_domain_resolver"] = "local-dns"
    profile["route"]["rules"].insert(1, {"protocol": "dns", "action": "hijack-dns"})
    return json.dumps(profile, ensure_ascii=False, indent=2)


def singbox_android_profile(state: dict, template: str | None = None, exit_mode: str | None = None) -> str:
    """SFA >=1.14 VPN profile; Android owns the TUN interface and permissions."""
    return singbox_mobile_profile(state, template, exit_mode=exit_mode)


def is_singbox_format(fmt: str) -> bool:
    """is_singbox_format。."""
    return (fmt or "").lower() in {"singbox", "sing-box", "singbox-json", "json",
                                  "singbox-next", "singbox14", "singbox-1.14", "singbox-new"}


def subscription_body(  # noqa: PLR0913, PLR0917
    state: dict,
    fmt: str = "base64",
    template: str | None = None,
    router: bool = False,  # noqa: FBT001, FBT002
    device: str = "",
    prefix: str = "",
    geo: bool = True,  # noqa: FBT001, FBT002
    base: str = "",
    tproxy: bool = True,  # noqa: FBT001, FBT002
    datapath: str = "tun",
    ipv6: bool = False,  # noqa: FBT001, FBT002
    mtu: int = 1500,
    exit_mode: str | None = None,
) -> tuple[str, str]:
    """返回 (响应体, media_type)。.

    `router=True` 只对 clash 格式有效 (手机/电脑端的 base64 与 sing-box 输出不变):
    路由器端要的是"整机接管"的配置, 不是一份节点清单。.
    .
    """
    fmt = (fmt or "base64").lower()
    if fmt in ("provider", "nodes"):
        return provider_profile(state, prefix=prefix), "text/yaml; charset=utf-8"
    if fmt in ("skeleton", "router-skeleton"):
        return router_skeleton(
            state, template, device=device, geo=geo, base=base, tproxy=tproxy,
            datapath=datapath, ipv6=ipv6, mtu=mtu, exit_mode=exit_mode,
        ), "text/yaml; charset=utf-8"
    if fmt in ("clash", "mihomo", "yaml", "yml"):
        return clash_profile(
            state, template, router=router, device=device, geo=geo, base=base,
            tproxy=tproxy, datapath=datapath, ipv6=ipv6, mtu=mtu, exit_mode=exit_mode,
        ), "text/yaml; charset=utf-8"
    if fmt in ("singbox-next", "singbox14", "singbox-1.14", "singbox-new"):
        # 面向 sing-box ≥1.14: 用 http_clients 指定下载出口 (无废弃警告)
        return singbox_profile(state, template, next_gen=True, exit_mode=exit_mode), "application/json; charset=utf-8"
    if fmt in ("singbox", "sing-box", "singbox-json", "json"):
        return singbox_profile(state, template, exit_mode=exit_mode), "application/json; charset=utf-8"
    return subscription_b64(state, exit_mode), "text/plain; charset=utf-8"


def subscription_userinfo(traffic: dict | None) -> str | None:
    """订阅流量头 (客户端据此显示已用流量)。无统计数据时返回 None。."""
    if not traffic:
        return None
    up = int(traffic.get("uplink", 0) or 0)
    down = int(traffic.get("downlink", 0) or 0)
    return f"upload={up}; download={down}; total=0; expire=0"


def _entry_port(request: Any) -> str:  # noqa: ANN401
    """这一次请求是打在哪个端口上的 (从 Host 头取; 没有端口就是空串)。."""
    host = request.headers.get("host") or request.url.netloc or ""
    return host.rpartition(":")[2] if ":" in host else ""


def panel_scheme(request: Any) -> str:  # noqa: ANN401
    """面板对外基址用哪种 scheme。.

    **面板自己那个端口 (PANEL_PORT) 在生产上只有 nginx 的 TLS 在听** (install.sh 的
    引导块与 `nginx_config.py` 都是 `listen <port> ssl`), 所以那个端口的地址一律 https。

    为什么不能只跟着请求的 scheme 走: 初始化是在 **80 端口的明文页面**上做的 —— 那是
    故意的设计 (打开就是初始化页, 没有证书警告, 见 README 8.80), 于是那时的
    `X-Forwarded-Proto` 就是 http。而"初始化完成后把人送到域名面板"这一步要跳到
    `<域名>:8899`: 拿明文的 scheme 拼出来就是 `http://<域名>:8899/` —— 一个**明文请求
    打在 TLS 端口上**, nginx 只会回
    `400 The plain HTTP request was sent to HTTPS port`。用户点完「一键生成」看到的就是
    这个 400 (真机截图), 得自己把 http 改成 https 才进得去。

    判据用 `X-Forwarded-Proto` (install.sh 的引导块与 `nginx_config._PANEL_PROXY` 都
    设了它, 面板侧 uvicorn 也开着 `proxy_headers`): **没有这个头 = 没经过 nginx**
    (本地 dev.sh / 回归脚本的面板自己就听在明文端口上) → 照旧跟着请求走, 不把开发
    验证赶去没有人听的 https。.
    .
    """
    fwd = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if fwd == "https":
        return "https"
    if fwd == "http":
        # 经 nginx 的明文请求只可能来自 80 端口的引导页; 万一有人拿明文反代顶在面板
        # 端口上 (Host 里就是这个端口), 那照实跟着走 —— 只认现场, 不猜。
        return "http" if _entry_port(request) == str(config.PANEL_PORT) else "https"
    return request.url.scheme


def panel_base_url(request: Any, state: dict) -> str:  # noqa: ANN401
    """面板对外基址。.

    已配置域名时优先用域名: 配合面板 TLS 的 SNI 真实证书, https://<域名>:<port>
    即为浏览器可信地址; 否则回退到请求本身 (bootstrap 阶段用 IP:端口 —— 那正是用户
    此刻正打开着的地址, 换 scheme 只会把他送到一个没人听的端口上)。.
    .
    """
    domain = (state.get("domain") or "").strip()
    if not domain:
        return f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if forwarded in ("http", "https"):
        # 经过 nginx 的正式部署统一走 443 的 /panel/。80/443 是 ACME 与
        # 普通 Web 必需的端口, 通常不要求用户再去云安全组额外放行 8899。
        return f"https://{domain}/panel"
    # 以面板对外端口为准 (经 nginx 反代时 Host 头不含端口)
    port = config.PANEL_PORT
    netloc = domain if port in (80, 443) else f"{domain}:{port}"
    return f"{panel_scheme(request)}://{netloc}"


def subscription_url(request: Any, state: dict) -> str:  # noqa: ANN401
    """subscription_url。."""
    return f"{panel_base_url(request, state)}/sub/{state['subscription_token']}"


def deep_links(sub_url: str) -> dict[str, str]:
    """生成主流客户端的一键导入深度链接 (Deep Link / Scheme)。.

    - clash: Clash Verge / Clash Nyanpasu / Flclash / Clash Meta for Android / Stash
    - singbox: sing-box (desktop/Linux)
    - singbox_android: sing-box for Android (SFA 1.14+ TUN)
    - singbox_ios: sing-box for iOS / Apple (SFI/SFM 1.14+ TUN)
    - shadowrocket: Shadowrocket (iOS)
    - surge: Surge (iOS/macOS)
    - quantumultx: Quantumult X (iOS).
    .
    """
    clash_url = f"{sub_url}?format=clash"
    singbox_url = f"{sub_url}?format=singbox"
    android_url = f"{singbox_url}&client=android"
    ios_url = f"{singbox_url}&client=ios"
    sr_payload = base64.urlsafe_b64encode(sub_url.encode("utf-8")).decode("ascii").rstrip("=")
    return {
        "clash": f"clash://install-config?url={quote(clash_url, safe='')}&name=ZeroProxy",
        "singbox": f"sing-box://import-remote-profile?url={quote(singbox_url, safe='')}#ZeroProxy",
        "singbox_android": f"sing-box://import-remote-profile?url={quote(android_url, safe='')}#ZeroProxy",
        "singbox_ios": f"sing-box://import-remote-profile?url={quote(ios_url, safe='')}#ZeroProxy",
        "shadowrocket": f"shadowrocket://add/sub://{sr_payload}?title=ZeroProxy",
        "surge": f"surge:///install-config?url={quote(clash_url, safe='')}&name=ZeroProxy",
        "quantumultx": f"quantumult-x:///add-resource?remote-resource={quote(sub_url, safe='')}",
    }

