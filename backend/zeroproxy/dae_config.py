"""性能模式 (eBPF / dae) 的数据面配置 —— dae 用的是它**自己的一套**配置语言。. # noqa: CPY001.

为什么单独渲染一份, 而不是从 mihomo 的 YAML 改过来
--------------------------------------------------
dae 的 `global` / `node` / `group` / `dns` / `routing` 与 Clash 的 YAML 没有任何对应关系,
硬套只会两边都写歪; 它的分流数据也是另一套格式 (v2ray 的 geoip.dat / geosite.dat ——
面板本来就为 Xray 下好了这两份, 正好复用)。所以这里是一份独立的渲染器, 与 mihomo 那几份并列。

两个刻意的选择
--------------
* **节点内联成分享链接**, 不写 `subscription:` —— 后者会要求 dae 在自己正接管这台机器流量的
  时候再去拉面板的订阅地址 (自己咬自己的环)。链接与主订阅是同一份实现 (`share_links`),
  所以两个数据面看到的节点完全一致。
* **面板地址直连**: 与 mihomo 那边同一条理由 (见 `share_links.management_direct_rules`) ——
  管理面不能依赖代理, 否则"节点挂了连面板都连不上"这个死锁会重演。

一条硬事实
----------
dae 支持 VLESS (含 Reality) / Trojan / Hysteria2 等, 但**不支持 XHTTP** (它的 VLESS 传输只有
TCP / WS / TLS / gRPC / Meek / HTTPUpgrade)。所以 `vless-xhttp` 会被排除, 并把这件事如实返回
给调用方 —— 少一个节点, 而不是让整份配置起不来。

`geo=False` 是降级: 面板上还没有 geoip.dat / geosite.dat 时, 引用它们的规则**不是**"不生效"
而是让 dae 起不来 (读不到文件)。那就把那些规则整条去掉 —— 与 mihomo 那边的降级配置同一个道理。.
.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from . import cidrs, share_links

#: dae 认不了的节点 (按 node id)。目前只有 XHTTP 那一个。
UNSUPPORTED = frozenset({"vless-xhttp"})

#: dae 的内核态 tproxy 端口 (不是 HTTP/SOCKS 口, 只给 eBPF 程序用)。固定值: 面板与路由器
#: 两侧都要知道它, 而且它得避开我们自己的 7890 / 7892 / 7893 / 7874。
TPROXY_PORT = 12345

#: DNS 上游 —— 取向与 mihomo 那份一致: 国内域名走国内 DNS, 其余走国外。
DNS_UPSTREAMS: tuple[tuple[str, str], ...] = (
    ("alidns", "udp://dns.alidns.com:53"),
    ("googledns", "tcp+udp://dns.google:53"),
)

#: 关闭 h3 (QUIC) —— dae 官方 example.dae 里的性能建议: UDP 443 在用户态要额外一顿处理,
#: 而浏览器拿不到 h3 会自动回落 TCP/2。这一条影响行为, 所以写在配置里、也写进说明。
QUIC_BLOCK = "l4proto(udp) && dport(443) -> block"


def _quote(value: str) -> str:
    """Dae 的字符串字面量: 单引号包裹, 内部转义。."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


#: node 段里键名允许的字符。别的字符一律换成 **下划线**。
#: 为什么不能像值那样用引号把键括起来: dae 的语法里键是**裸标识符**, `'a': 'link'` 不是
#: "带引号的键", 而是一个语法错误 —— 真机 (v2.1.1) 上 `dae validate` 会直接回
#: `mismatched input ':' expecting '}'` (这一版之前就是这么写的, 于是性能模式永远起不来)。
_IDENT_BAD = re.compile(r"[^0-9A-Za-z_.\-]")


def _ident(value: str) -> str:
    """把节点 id 变成 dae 认的裸键名。.

    实测 (dae v2.1.1 的 ANTLR 语法): 首字符不能是数字或 `-`, 不能出现 `:` 与非 ASCII;
    中段允许字母数字与 `_ . / + @ # % -`。节点 id 是我们自己生成的 (vless-reality /
    vless-ws / trojan / hysteria2), 本来就合规 —— 这里做净化是为了"以后加节点"时
    面板仍然发得出一份**能起**的配置, 而不是把这个问题再留给下一次真机。.
    .
    """
    name = _IDENT_BAD.sub("_", str(value))
    if not name or not (name[0].isascii() and (name[0].isalpha() or name[0] == "_")):
        name = "n" + name
    return name


def panel_direct_rules(base: str) -> list[str]:
    """管理面 (面板) 直连 —— 与 mihomo 那边同一条规则、同一套理由。."""
    try:
        host = (urlsplit(base).hostname or "").strip().lower()
    except ValueError:
        return []
    if not host:
        return []
    # 用 ipaddress 判, 而不是 "去掉点以后全是数字": 后者会把 IPv6 当成域名
    # (静默失效 → 面板自己被塞进代理, 就是注释里要避免的那个死锁), 也会把
    # `1.2.3.4.5` 拼成 `dip(1.2.3.4.5/32)` 让整份配置校验失败。
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        prefix = 128 if addr.version == 6 else 32  # noqa: PLR2004
        text = f"[{addr}]" if addr.version == 6 else str(addr)  # noqa: PLR2004
        return [f"dip({text}/{prefix}) -> direct"]
    return [f"domain(suffix: {host}) -> direct"]


def usable_nodes(state: dict) -> tuple[list[tuple[str, str]], list[str]]:
    """(dae 能拨的节点, 被跳过的 node id)。.

    节点集合来自 `share_links.enabled_links` —— 与主订阅同一份实现, 于是"面板上关掉的节点"
    在性能模式里也是关掉的。.
    .
    """
    out: list[tuple[str, str]] = []
    skipped: list[str] = []
    for node_id, link in share_links.enabled_links(state):
        if node_id in UNSUPPORTED:
            skipped.append(node_id)
            continue
        out.append((node_id, link))
    return out, skipped


def render(  # noqa: C901, PLR0912, PLR0913, PLR0915
    state: dict,
    base: str,
    *,
    lan_interface: str = "br-lan",
    template: str | None = None,
    geo: bool = True,
    exit_mode: str | None = None,
) -> tuple[str, list[str]]:
    """生成 dae 配置。返回 (正文, 被跳过的节点 id 列表)。.

    `lan_interface` 由**设备**报上来 (dae 不会自己猜局域网口, 只有 wan 能 auto)。.
    .
    """
    tpl = template or share_links.template_of(state)
    mode = share_links.exit_mode_of(state, exit_mode)
    nodes, skipped = usable_nodes(state)
    if not nodes:
        # 空节点池的配置**能过 `dae validate`** (sink 只校验出站名字存在), 但一跑就是
        # "no dialer in this group" —— 用户只看到"性能模式切换失败", 看不到真实原因。
        # 这种情况下直接报错, 让设备留在 mihomo 上, 别切到一份注定不通的配置。
        raise ValueError(
            "没有 dae 能用的节点"
            + (f" (跳过了: {', '.join(skipped)})" if skipped else "")
            + " —— 至少启用一个 Reality / Trojan / Hysteria 2 / WS 节点再试",
        )
    lines: list[str] = []
    add = lines.append

    add("# ZeroProxy 性能模式 (eBPF / dae) 配置。")
    add("# 由面板生成 —— 重跑安装命令或改节点后会自动覆盖, 别在这里手改。")
    add(f"# 分流模板: {tpl} · 内核态 tproxy 口: {TPROXY_PORT} · 分流数据: {'有' if geo else '无(降级)'}")
    if skipped:
        add(f"# 跳过了 dae 不支持的节点: {', '.join(skipped)} (dae 没有 XHTTP 传输)")
    add("")

    node_entries: list[tuple[str, str, str]] = []
    used: set[str] = set()
    for node_id, link in nodes:
        key = _ident(node_id)
        if key in used:
            suffix = 2
            while f"{key}_{suffix}" in used:
                suffix += 1
            key = f"{key}_{suffix}"
        used.add(key)
        node_entries.append((node_id, key, link))
    chain_keys = [key for node_id, key, _ in node_entries if node_id.startswith("chain-")]
    default_id = ""
    for entry in (state.get("chain") or {}).get("entries") or []:
        if entry.get("enabled", True) and entry.get("default_out"):
            default_id = f"chain-{entry.get('id')}"
            break
    if default_id:
        preferred = [key for node_id, key, _ in node_entries if node_id == default_id]
        chain_keys = preferred + [key for key in chain_keys if key not in preferred]
    has_landing = bool(chain_keys)

    if has_landing:
        add("# 多策略组: 已为链式落地节点启用独立 landing 组，承载 AI / 流媒体 / 落地精细分流。")  # noqa: RUF001
    else:
        add("# 策略降级: 未接入链式落地节点，dae 当前使用统一 proxy 组。")  # noqa: RUF001
    add("")
    add("global {")
    add(f"    tproxy_port: {TPROXY_PORT}")
    # 只接管从局域网侧进来的包 —— 与 mihomo 那边一样, 不碰 WAN 侧入站。
    add(f"    lan_interface: {lan_interface}")
    # WAN 侧绑定 = 路由器自身的流量也走它 (mihomo 那边的 TUN 档也是"含路由器自身")
    add("    wan_interface: auto")
    add("    tproxy_port_protect: true")
    add("    auto_config_kernel_parameter: true")
    add("    log_level: info")
    # 抗 TLS 指纹: 使用 uTLS 模拟 Chrome 自动指纹, 替代 Go 原生 tls 指纹
    add("    tls_implementation: utls")
    add("    utls_imitate: chrome_auto")
    add("}")
    add("")

    add("node {")
    for _, key, link in node_entries:
        add(f"    {key}: {_quote(link)}")
    add("}")
    add("")

    add("group {")
    add("    proxy {")
    # 自动池只含入口节点, 避免性能模式把通用流量悄悄切到链式落地。
    entry_keys = [key for node_id, key, _ in node_entries if not str(node_id).startswith("chain-")]
    if entry_keys:
        add(f"        filter: name({', '.join(entry_keys)})")
    add("        policy: min_moving_avg")
    add("    }")
    if has_landing:
        failover = str((state.get("chain") or {}).get("failover") or "off").strip()
        landing_policy = (
            "min_moving_avg"
            if len(chain_keys) >= 2 and failover in ("leastPing", "leastLoad")  # noqa: PLR2004
            else "fixed(0)"
        )
        add("    landing {")
        add(f"        filter: name({', '.join(chain_keys)})")
        # off/fallback 钉住默认出口 (filter 列表第一项); leastPing/leastLoad 多落地走移动平均延迟优选
        add(f"        policy: {landing_policy}")
        add("    }")
    add("}")
    add("")

    add("dns {")
    # 不吃"过期但仍可用"的缓存 (RFC 8767 stale)。这一条对这套东西特别重要: 上游只要有一次
    # 被污染 (或者那条查询走的是直连), 那个坏答案就会在 stale 窗口里继续发给所有人 ——
    # 真机上就有一个域名在缓存里躺了很久, 表现是"这个站打不开, 别的都正常" (8.85)。
    add("    optimistic_cache: false")
    add("    upstream {")
    for name, url in DNS_UPSTREAMS:
        add(f"        {name}: {_quote(url)}")
    add("    }")
    add("    routing {")
    add("        request {")
    if geo:
        add("            qname(geosite:cn) -> alidns")
    add("            fallback: googledns")
    add("        }")
    add("    }")
    add("}")
    add("")

    add("routing {")
    add("    # 本机网络管理器直连 (否则绑定 WAN 时的连通性检查会自欺)")
    add("    pname(NetworkManager) -> direct")
    add("    # 组播 / 广播不该进代理")
    add("    dip(224.0.0.0/3, 'ff00::/8') -> direct")
    for rule in panel_direct_rules(base):
        add(f"    {rule}")

    # 与 Clash 同序：block > landing > ai > streaming > proxy > direct。  # noqa: RUF003
    custom = share_links.custom_rules_of(state)
    landing_target = "landing" if has_landing and mode != "entry" else "proxy"
    for key in ("block", "landing", "ai", "streaming", "proxy", "direct"):
        action = (
            "block" if key == "block"
            else "direct" if key == "direct"
            else landing_target if key in ("landing", "ai", "streaming")
            else "proxy"
        )
        for target in custom.get(key, []):
            try:
                net = ipaddress.ip_network(target, strict=False)
            except ValueError:  # noqa: PERF203
                add(f"    domain(suffix: {_quote(target)}) -> {action}")
            else:
                value = _quote(str(net)) if net.version == 6 else str(net)  # noqa: PLR2004
                add(f"    dip({value}) -> {action}")

    # 私有/回环地址直连。有分流数据就用 geoip:private; 降级 (geo=False) 时必须换成
    # 显式 CIDR —— dae 读不到 geoip.dat 时**整份配置校验失败**, 不是跳过这条规则,
    # 而这个降级分支存在的唯一场景恰恰就是"面板还没准备好数据文件"。
    if geo:
        add("    dip(geoip:private) -> direct")
    else:
        # dae 语法里 v6 网段要加引号; 名单本体 = cidrs.DAE_DIP_FALLBACK (单一来源)。
        dips = ", ".join(f"'{c}'" if ":" in c else c for c in cidrs.DAE_DIP_FALLBACK)
        add(f"    dip({dips}) -> direct")
    # 广告防误杀白名单 (优先级高于任何广告拦截规则)  # noqa: ERA001
    allowlist = share_links.ad_allowlist_of(state)
    for w in allowlist:
        add(f"    domain(suffix: '{w}') -> direct")

    if tpl == "direct":
        add("    # 模板: 全直连 (只保留上面的放行) —— 与 mihomo 的 direct 模板同一个意思")
        add("    fallback: direct")
    else:
        ad_cfg = share_links.ad_settings_of(state)
        if ad_cfg["block_ads"]:
            add("    # 商业广告与开屏广告拦截")
            if geo:
                add("    domain(geosite:category-ads-all) -> block")
            for d in share_links.COMMERCIAL_ADS_DOMAINS:
                add(f"    domain(suffix: '{d}') -> block")
        if ad_cfg["block_tracking"]:
            add("    # 隐私遥测与数据防追踪")
            for d in share_links.TRACKING_DOMAINS:
                add(f"    domain(suffix: '{d}') -> block")
        if ad_cfg["block_malicious"]:
            add("    # 恶意软件与挖矿拦截")
            for d in share_links.MALICIOUS_DOMAINS:
                add(f"    domain(suffix: '{d}') -> block")
        add(f"    {QUIC_BLOCK}   # 关 h3: 省下 UDP 443 的用户态开销, 浏览器会自动回落 TCP/2")
        if tpl in ("smart", "precision"):
            if has_landing and mode != "entry":
                add("    # AI / 国际流媒体 / 纯净度风控专线 -> 链式落地组 (与 Clash/sing-box 同口径)")
                for d in share_links.AI_DOMAINS:
                    add(f"    domain(suffix: {_quote(d)}) -> landing")
                for d in share_links.STREAMING_DOMAINS:
                    add(f"    domain(suffix: {_quote(d)}) -> landing")
                for d in share_links.PURITY_LANDING_DOMAINS:
                    add(f"    domain(suffix: {_quote(d)}) -> landing")
            for d in share_links.CN_DIRECT_DOMAINS:
                add(f"    domain(suffix: {_quote(d)}) -> direct")
            if geo:
                add("    # 国内直连 —— 与 mihomo smart 模板同一档")
                add("    dip(geoip:cn) -> direct")
                add("    domain(geosite:cn) -> direct")
        elif tpl == "global" and has_landing and mode != "entry":
            add("    # 全局模式下 AI / 流媒体 / 风控域名依然走链式落地组")
            for d in share_links.AI_DOMAINS:
                add(f"    domain(suffix: {_quote(d)}) -> landing")
            for d in share_links.STREAMING_DOMAINS:
                add(f"    domain(suffix: {_quote(d)}) -> landing")
            for d in share_links.PURITY_LANDING_DOMAINS:
                add(f"    domain(suffix: {_quote(d)}) -> landing")
        add("    fallback: landing" if mode == "landing" and has_landing else "    fallback: proxy")
    add("}")
    add("")
    return "\n".join(lines), skipped
