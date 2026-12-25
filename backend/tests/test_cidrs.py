"""私网 CIDR 名单单一来源与对账 (Wave B2 第 3 项, 结构债 B2)。 # noqa: CPY001.

根因: 「哪些地址算私网/回环/链路本地」的名单此前在四处各自定义 (share_links 预览、
devices 局域网判定、xray 回退、dae 回退), 内容互不一致 (8/14/7/8 条)。收敛后
cidrs.py 是唯一来源, 本文件钉三件事: 名单的精确内容、名单间的集合关系、两条回退
路径的渲染输出 —— 谁改了一处漏了另一处, 或动了单一来源没同步关系, 都在这里红。
"""
from __future__ import annotations

import ipaddress
from typing import Any

from zeroproxy import cidrs, config, dae_config, devices, share_links, xray_config


def test_preview_list_exact_content() -> None:
    """「本地网络」名单 8 条与顺序 (RFC1918 → 回环 → 链路本地 → v6)。."""
    assert [str(n) for n in cidrs.PREVIEW_LOCAL_NETS] == [  # noqa: S101
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
        "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10",
    ]


def test_devices_lan_shares_preview_source() -> None:
    """Devices 管理界面局域网校验与预览名单是同一份单一来源。."""
    assert devices._UI_LAN_NETWORKS is cidrs.PREVIEW_LOCAL_NETS  # noqa: S101, SLF001
    # 语义钉: RFC1918/ULA/链路本地是局域网; 公网地址与 TEST-NET 不是
    # (后者正是「刻意不用 ipaddress.is_private」的理由, 见 cidrs docstring)。
    for host, want in (
        ("192.168.1.1", True), ("10.0.0.5", True), ("::1", True),
        ("fe80::1", True), ("8.8.8.8", False), ("203.0.113.5", False),
    ):
        assert devices._is_lan_host(host) is want, host  # noqa: S101, SLF001


def test_xray_fallback_relations() -> None:
    """Xray 回退名单 = preview ∪ {本段/CGNAT/组播/保留/::/ff00::/8}, 按升序。."""
    preview = {str(n) for n in cidrs.PREVIEW_LOCAL_NETS}
    xray = set(cidrs.XRAY_PRIVATE_FALLBACK)
    assert preview <= xray  # noqa: S101
    assert xray - preview == {  # noqa: S101
        "0.0.0.0/8", "100.64.0.0/10", "224.0.0.0/4", "240.0.0.0/4",
        "::/128", "ff00::/8",
    }
    # 升序钉: 生成配置里的字面顺序就是 (版本, 网络地址) 升序。
    nets = [ipaddress.ip_network(c) for c in cidrs.XRAY_PRIVATE_FALLBACK]
    assert nets == sorted(nets, key=lambda n: (n.version, int(n.network_address)))  # noqa: S101


def test_dae_fallback_equals_preview_full_set() -> None:
    """Dae 回退 = preview 全集 (2026-12-25 拍板补齐 ::1/128, 与 geoip:private 语义对齐)。."""
    preview = {str(n) for n in cidrs.PREVIEW_LOCAL_NETS}
    assert set(cidrs.DAE_DIP_FALLBACK) == preview  # noqa: S101
    assert "::1/128" in cidrs.DAE_DIP_FALLBACK  # noqa: S101


def test_geo_rules_fallback_matches_single_source(home: Any) -> Any:  # noqa: ANN401, ARG001
    """geoip:private 不可用时, xray block 规则的 ip 列表 == 单一来源回退名单。."""
    state = config.load_state()
    # home 下没有 geo 数据文件 → present() False → usable() False → 走回退分支。
    state["geodata"]["enabled"] = True
    rules = xray_config.geo_rules(state)
    blocks = [r for r in rules if r.get("outboundTag") == "block" and "ip" in r]
    assert len(blocks) == 1  # noqa: S101
    assert blocks[0]["ip"] == list(cidrs.XRAY_PRIVATE_FALLBACK)  # noqa: S101


def test_dae_render_fallback_dip_line(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Dae render(geo=False) 的 dip 回退行与单一来源一致 (v6 加引号)。."""
    state = config.load_state()
    body, _ = dae_config.render(state, "https://panel.example", geo=False)
    assert (  # noqa: S101
        "dip(10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8, "
        "169.254.0.0/16, '::1/128', 'fc00::/7', 'fe80::/10') -> direct"
    ) in body


def test_preview_consumers_still_use_shared_source() -> None:
    """share_links 的绑定与单一来源是同一对象 (重新引入本地字面量或重绑别名即红)。."""
    assert share_links._PREVIEW_LOCAL_NETS is cidrs.PREVIEW_LOCAL_NETS  # noqa: S101, SLF001
