"""私网 CIDR 名单的单一来源 (Wave B2 第 3 项, 结构债 B2)。 # noqa: CPY001.

根因: 「哪些地址算私网/回环/链路本地」的名单此前在四处各自定义, 内容互不一致 ——
share_links 预览 (8 条)、devices 局域网判定 (8 条, 与预览同内容)、xray block-private
回退 (14 条)、dae dip 回退 (7 条)。改一处漏一处只是时间问题。现在全部在这里定义,
对账测试 (backend/tests/test_cidrs.py) 钉住每份名单的精确内容、名单间的集合关系与
两条回退路径的渲染输出。

三份名单的语义 (用途不同, 故**不合并成一份**):

* PREVIEW_LOCAL_NETS —— 「本地网络」判定: share_links 订阅预览 simulate_match
  (clash 模板 GEOIP,LAN 规则展开 + sing-box 模板 ip_is_private 规则匹配) 与
  devices 管理界面地址的局域网校验。刻意列成显式网段
  而不是 `ipaddress.is_private`: 后者按「非 is_global」定义, 连 TEST-NET / 文档保留段
  (203.0.113.0/24 等) 也会被当成 private —— 那些恰恰是「看起来像内网」的外部地址。

* XRAY_PRIVATE_FALLBACK —— xray block-private 在 geoip:private 不可用时的显式 CIDR
  回退: 在 preview 之上加本段/CGNAT/组播/保留 (v4) 与未指定/组播 (v6)。Xray 会把
  IPv4-mapped 地址归一成 IPv4 再解析 CIDR, 所以 v4 段也覆盖了 mapped 私网目标。

* DAE_DIP_FALLBACK —— dae 在 geo=False 时的 dip 回退: preview 减 ::1/128。历史形态:
  dae 自己的 geoip:private 含 ::1, 回退名单却一直没有它 —— 补不补齐待拍板 (见
  Wave B2 执行记录第 3 项), 本波只收敛、不改行为。

集合关系 (对账测试钉住):
  dae == preview − {::1/128};
  xray ⊇ preview, 且 xray − preview == {0.0.0.0/8, 100.64.0.0/10, 224.0.0.0/4,
  240.0.0.0/4, ::/128, ff00::/8}。
"""
from __future__ import annotations

import ipaddress

#: v4/v6「经典私网」集: RFC1918 + 回环 + 链路本地 / ULA + v6 链路本地。
_CORE_V4 = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16")
_CORE_V6 = ("::1/128", "fc00::/7", "fe80::/10")

#: 「本地网络」判定 (share_links 预览 + devices 局域网), 顺序 = RFC1918 → 回环 → 链路本地 → v6。
PREVIEW_LOCAL_NETS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(
    ipaddress.ip_network(s) for s in _CORE_V4 + _CORE_V6
)

#: dae dip 回退 = preview 去掉 ::1/128 (历史形态, 见模块 docstring 第三条)。
DAE_DIP_FALLBACK: tuple[str, ...] = tuple(s for s in _CORE_V4 + _CORE_V6 if s != "::1/128")

#: xray 在 preview 之上追加的段: 本段/CGNAT/组播/保留 (v4), 未指定/组播 (v6)。
_XRAY_EXTRA = ("0.0.0.0/8", "100.64.0.0/10", "224.0.0.0/4", "240.0.0.0/4", "::/128", "ff00::/8")

#: xray block-private 回退名单: preview 与 extras 的并集, 按 (版本, 网络地址) 升序 ——
#: 与生成配置里的字面顺序一致 (对账测试钉住)。
XRAY_PRIVATE_FALLBACK: tuple[str, ...] = tuple(
    str(net)
    for net in sorted(
        (ipaddress.ip_network(s) for s in _CORE_V4 + _CORE_V6 + _XRAY_EXTRA),
        key=lambda n: (n.version, int(n.network_address)),
    )
)
