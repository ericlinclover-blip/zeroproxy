"""v2.24.0 网络速度与稳定性全栈升级回归测试。. # noqa: CPY001, INP001.

覆盖:
  1. Hysteria 2 主服务与链式 QUIC 内层的 2:5 流控窗口 + fastOpen + PMTU 探测
  2. Hysteria 2 Salamander UDP 混淆 (受 90s 确认回滚保护、三格式订阅同步、配置版本变化、结构校验)
  3. Xray 链式多落地高可用 (observatory + routing.balancers leastPing / leastLoad + fallbackTag)
  4. 路由器 dae eBPF 多策略组精细分流 (有链式落地时启用 landing 组承接 AI/流媒体/落地规则, 无落地时平滑降级)
  5. state.json v8 -> v9 无损迁移
  6. install.sh / upgrade.sh 低延迟内核参数与 HyNetworks 仓库一致性.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import json
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

from zeroproxy import chain_quic, config, dae_config, devices, hysteria_config, share_links, xray_config

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_hysteria_and_chain_quic_emit_tuned_flow_control_windows(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_hysteria_and_chain_quic_emit_tuned_flow_control_windows。."""
    state = config.load_state()
    text = hysteria_config.build_hysteria_config(state)
    assert hysteria_config.validate(text) == []  # noqa: S101
    data = yaml.safe_load(text)
    quic = data["quic"]
    assert quic["initStreamReceiveWindow"] == 8388608  # noqa: PLR2004, S101
    assert quic["maxStreamReceiveWindow"] == 26843545  # noqa: PLR2004, S101
    assert quic["initConnReceiveWindow"] == 20971520  # noqa: PLR2004, S101
    assert quic["maxConnReceiveWindow"] == 67108864  # noqa: PLR2004, S101
    assert quic["disablePathMTUDiscovery"] is False  # noqa: S101
    assert "obfs" not in data  # noqa: S101

    # Chain QUIC server & client configs also receive tuned QUIC windows + fastOpen
    state["chain"]["exit"].update(hy_enabled=True, hy_port=8448, hy_password="secret-hy-pass")  # noqa: S106
    srv_yaml = yaml.safe_load(chain_quic.server_config(state))
    assert srv_yaml["quic"]["maxConnReceiveWindow"] == 67108864  # noqa: PLR2004, S101

    entry = {
        "id": "e1",
        "host": "exit.example.com",
        "hy_port": 8448,
        "hy_pw": "secret-hy-pass",
        "hy_sni": "exit.example.com",
        "hy_cert_sha256": "a" * 64,
        "hy_socks_port": 8470,
    }
    cli_yaml = yaml.safe_load(chain_quic.client_config(entry, state))
    assert cli_yaml["fastOpen"] is True  # noqa: S101
    assert cli_yaml["quic"]["maxStreamReceiveWindow"] == 26843545  # noqa: PLR2004, S101
    assert cli_yaml["quic"]["keepAlivePeriod"] == "15s"  # noqa: S101


def test_hysteria_salamander_obfs_guarded_setting_and_all_subscriptions(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_hysteria_salamander_obfs_guarded_setting_and_all_subscriptions。."""
    before_rev = devices.config_rev(config.load_state())
    before_cfg_rev = config.configuration_revision(config.load_state())
    conf_path = Path(config.paths()["hysteria_config"])
    original_conf = conf_path.read_text(encoding="utf-8")

    # Enabling Salamander via /api/settings triggers guarded 90s confirmation
    res = client.post("/api/settings", json={"hysteria_obfs_enabled": True})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    body = res.json()
    assert body["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert body["hysteria_obfs"]["enabled"] is True  # noqa: S101
    assert body["hysteria_obfs"]["has_password"] is True  # noqa: S101

    state = config.load_state()
    pw = state["hysteria_obfs"]["password"]
    assert len(pw) >= 16  # noqa: PLR2004, S101
    assert devices.config_rev(state) != before_rev  # noqa: S101
    assert config.configuration_revision(state) != before_cfg_rev  # noqa: S101

    # Server YAML contains valid salamander obfs block
    server_text = conf_path.read_text(encoding="utf-8")
    assert hysteria_config.validate(server_text) == []  # noqa: S101
    server_yaml = yaml.safe_load(server_text)
    assert server_yaml["obfs"] == {"type": "salamander", "salamander": {"password": pw}}  # noqa: S101

    # Standard hysteria2:// URI carries obfs=salamander&obfs-password=...
    hy_uri = share_links.share_links(state)["hysteria2"]
    qs = parse_qs(urlsplit(hy_uri).query)
    assert qs["obfs"] == ["salamander"]  # noqa: S101
    assert qs["obfs-password"] == [pw]  # noqa: S101

    # Clash/Mihomo YAML carries obfs + obfs-password
    clash = yaml.safe_load(share_links.clash_profile(state, base="https://proxy.example.com"))
    hy_clash = next(p for p in clash["proxies"] if p["type"] == "hysteria2")
    assert hy_clash["obfs"] == "salamander"  # noqa: S101
    assert hy_clash["obfs-password"] == pw  # noqa: S101

    # sing-box JSON carries obfs object
    sb = json.loads(share_links.singbox_profile(state))
    hy_sb = next(o for o in sb["outbounds"] if o["type"] == "hysteria2")
    assert hy_sb["obfs"] == {"type": "salamander", "password": pw}  # noqa: S101

    # Rollback restores original config cleanly
    rb = client.post(f"/api/changes/{body['pending_change']['id']}/rollback")
    assert rb.status_code == 200, rb.text  # noqa: PLR2004, S101
    assert rb.json()["hysteria_obfs"]["enabled"] is False  # noqa: S101
    assert conf_path.read_text(encoding="utf-8") == original_conf  # noqa: S101

    # Validator rejects malformed obfs
    bad = yaml.safe_dump({**server_yaml, "obfs": {"type": "salamander", "salamander": {"password": ""}}})
    assert any("Salamander" in p for p in hysteria_config.validate(bad))  # noqa: S101


def test_xray_chain_multi_exit_failover_observatory_and_balancer(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    # Invalid failover mode rejected before mutating state
    """test_xray_chain_multi_exit_failover_observatory_and_balancer。."""
    bad = client.post("/api/settings", json={"chain_failover": "random"})
    assert bad.status_code == 400  # noqa: PLR2004, S101

    # Prepare two enabled chain entries with one set as default_out
    with config.locked():
        state = config.load_state()
        state["chain"]["entries"] = [
            {
                "id": "us1",
                "label": "US-1",
                "host": "us1.example.com",
                "port": 8447,
                "local_port": 8446,
                "uuid": "11111111-1111-4111-8111-111111111111",
                "pbk": state["reality"]["public_key"],
                "sid": state["reality"]["short_id"],
                "sni": "www.cloudflare.com",
                "transport": "reality",
                "enabled": True,
                "default_out": True,
            },
            {
                "id": "us2",
                "label": "US-2",
                "host": "us2.example.com",
                "port": 8447,
                "local_port": 8449,
                "uuid": "22222222-2222-4222-8222-222222222222",
                "pbk": state["reality"]["public_key"],
                "sid": state["reality"]["short_id"],
                "sni": "www.cloudflare.com",
                "transport": "reality",
                "enabled": True,
                "default_out": False,
            },
        ]
        config.save_state(state)

    # Default mode "off" routes directly to chain-out-us1 with no observatory/balancers
    off_cfg = xray_config.build_xray_config(config.load_state())
    assert "observatory" not in off_cfg  # noqa: S101
    assert "balancers" not in off_cfg["routing"]  # noqa: S101
    assert any(r.get("outboundTag") == "chain-out-us1" for r in off_cfg["routing"]["rules"])  # noqa: S101

    # Enable leastPing via guarded /api/settings
    res = client.post("/api/settings", json={"chain_failover": "leastPing"})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    body = res.json()
    assert body["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert body["chain"]["failover"] == "leastPing"  # noqa: S101

    lp_cfg = xray_config.build_xray_config(config.load_state())
    assert lp_cfg["observatory"]["subjectSelector"] == ["chain-out-"]  # noqa: S101
    assert lp_cfg["observatory"]["probeURL"] == xray_config.CHAIN_OBSERVATORY_URL  # noqa: S101
    assert lp_cfg["observatory"]["enableConcurrency"] is True  # noqa: S101
    assert lp_cfg["routing"]["balancers"] == [  # noqa: S101
        {
            "tag": "chain-balancer",
            "selector": ["chain-out-"],
            "fallbackTag": "chain-out-us1",
            "strategy": {"type": "leastPing"},
        },
    ]
    assert any(r.get("balancerTag") == "chain-balancer" for r in lp_cfg["routing"]["rules"])  # noqa: S101

    # fallback is accepted and does not emit an observatory balancer
    rb = client.post(f"/api/changes/{body['pending_change']['id']}/rollback")
    assert rb.status_code == 200  # noqa: PLR2004, S101
    assert rb.json()["chain"]["failover"] == "off"  # noqa: S101
    fb = client.post("/api/settings", json={"chain_failover": "fallback"})
    assert fb.status_code == 200, fb.text  # noqa: PLR2004, S101
    assert fb.json()["chain"]["failover"] == "fallback"  # noqa: S101
    fb_cfg = xray_config.build_xray_config(config.load_state())
    assert "observatory" not in fb_cfg  # noqa: S101
    assert "balancers" not in fb_cfg["routing"]  # noqa: S101
    client.post(f"/api/changes/{fb.json()['pending_change']['id']}/rollback")

    # With only 1 enabled entry, even leastLoad does not emit empty/useless balancer
    st = config.load_state()
    st["chain"]["failover"] = "leastLoad"
    st["chain"]["entries"][1]["enabled"] = False
    single_cfg = xray_config.build_xray_config(st)
    assert "observatory" not in single_cfg  # noqa: S101
    assert "balancers" not in single_cfg["routing"]  # noqa: S101


def test_dae_config_multi_group_landing_routing_with_chain_exits(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_dae_config_multi_group_landing_routing_with_chain_exits。."""
    state = config.load_state()
    # Without chain nodes -> unified proxy group, no empty landing group
    no_chain_body, _ = dae_config.render(state, "https://panel.example.com", geo=True)
    assert "landing {" not in no_chain_body  # noqa: S101
    assert "policy: min_moving_avg" in no_chain_body  # noqa: S101

    # With chain nodes -> dedicated landing group carrying AI, Streaming, and custom landing rules
    state["chain"]["entries"] = [
        {
            "id": "jp01",
            "label": "JP-Landing",
            "host": "jp.example.com",
            "port": 8447,
            "local_port": 8446,
            "uuid": "33333333-3333-4333-8333-333333333333",
            "pbk": state["reality"]["public_key"],
            "sid": state["reality"]["short_id"],
            "sni": "www.cloudflare.com",
            "transport": "reality",
            "enabled": True,
        },
    ]
    state["routing"]["custom_rules"]["ai"] = ["custom-ai.example.com"]
    state["routing"]["custom_rules"]["landing"] = ["ip-check.example.com"]
    with_chain_body, _ = dae_config.render(state, "https://panel.example.com", geo=True)
    assert "landing {" in with_chain_body  # noqa: S101
    assert "filter: name(chain-jp01)" in with_chain_body  # noqa: S101
    assert "policy: fixed(0)" in with_chain_body  # noqa: S101
    assert "domain(suffix: 'custom-ai.example.com') -> landing" in with_chain_body  # noqa: S101
    assert "domain(suffix: 'ip-check.example.com') -> landing" in with_chain_body  # noqa: S101
    assert "domain(suffix: 'openai.com') -> landing" in with_chain_body  # noqa: S101
    assert "domain(suffix: 'netflix.com') -> landing" in with_chain_body  # noqa: S101
    assert "fallback: proxy" in with_chain_body  # noqa: S101


def test_state_v8_to_v9_migration_and_kernel_tuning_scripts() -> Any:  # noqa: ANN401
    """test_state_v8_to_v9_migration_and_kernel_tuning_scripts。."""
    v8 = {"version": 8, "configured": True, "domain": "p.example.com"}
    migrated = config.state_from(v8)
    assert migrated["version"] == config.STATE_VERSION  # noqa: S101
    assert config.STATE_VERSION >= 10  # noqa: PLR2004, S101
    assert migrated["hysteria_obfs"] == {"enabled": False, "password": ""}  # noqa: S101
    assert migrated["chain"]["failover"] == "off"  # noqa: S101
    assert migrated["xhttp"]["xmux"] == "off"  # noqa: S101
    assert migrated["xhttp"]["padding"] is False  # noqa: S101
    assert migrated["mptcp"] is False  # noqa: S101

    for script_name in ("install.sh", "upgrade.sh"):
        path = REPO_ROOT / script_name
        text = path.read_text(encoding="utf-8")
        assert "tcp_slow_start_after_idle = 0" in text  # noqa: S101
        assert "tcp_notsent_lowat = 16384" in text  # noqa: S101
        assert "net.core.netdev_max_backlog = 16384" in text  # noqa: S101
        assert "net.core.somaxconn = 8192" in text  # noqa: S101
        assert "net.mptcp.enabled=1" in text  # noqa: S101
        assert "bbr3" in text  # noqa: S101
        assert "HyNetworks/hysteria" in text  # noqa: S101
        assert "apernet/hysteria" not in text  # noqa: S101
        proc = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, check=False)  # noqa: S603, S607
        assert proc.returncode == 0, proc.stderr  # noqa: S101


def test_xhttp_mode_xmux_padding_guarded_settings_and_subscriptions(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    # Invalid XHTTP values rejected before mutating state
    """test_xhttp_mode_xmux_padding_guarded_settings_and_subscriptions。."""
    assert client.post("/api/settings", json={"xhttp_mode": "bogus"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/settings", json={"xhttp_xmux": "turbo"}).status_code == 400  # noqa: PLR2004, S101

    res = client.post(
        "/api/settings",
        json={"xhttp_mode": "packet-up", "xhttp_xmux": "balanced", "xhttp_padding": True},
    )
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    body = res.json()
    assert body["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert body["xhttp"]["mode"] == "packet-up"  # noqa: S101
    assert body["xhttp"]["xmux"] == "balanced"  # noqa: S101
    assert body["xhttp"]["padding"] is True  # noqa: S101

    state = config.load_state()
    # Xray server inbound reflects mode + xPaddingBytes
    xcfg = xray_config.build_xray_config(state)
    xin = next(i for i in xcfg["inbounds"] if i["tag"] == "vless-xhttp")
    xs = xin["streamSettings"]["xhttpSettings"]
    assert xs["mode"] == "packet-up"  # noqa: S101
    assert xs["xPaddingBytes"] == "100-1000"  # noqa: S101

    # vless:// share link carries standard XTLS extra JSON
    uri = share_links.share_links(state)["vless-xhttp"]
    qs = parse_qs(urlsplit(uri).query)
    assert qs["mode"] == ["packet-up"]  # noqa: S101
    extra = json.loads(qs["extra"][0])
    assert extra["xPaddingBytes"] == "100-1000"  # noqa: S101
    assert extra["xmux"]["maxConcurrency"] == "16-32"  # noqa: S101

    # Clash/Mihomo carries x-padding-bytes + reuse-settings
    clash = yaml.safe_load(share_links.clash_profile(state, base="https://proxy.example.com"))
    xclash = next(p for p in clash["proxies"] if p.get("network") == "xhttp")
    assert xclash["xhttp-opts"]["mode"] == "packet-up"  # noqa: S101
    assert xclash["xhttp-opts"]["x-padding-bytes"] == "100-1000"  # noqa: S101
    assert xclash["xhttp-opts"]["reuse-settings"]["max-concurrency"] == "16-32"  # noqa: S101

    # Rollback restores defaults cleanly
    rb = client.post(f"/api/changes/{body['pending_change']['id']}/rollback")
    assert rb.status_code == 200  # noqa: PLR2004, S101
    assert rb.json()["xhttp"]["mode"] == "auto"  # noqa: S101
    assert rb.json()["xhttp"]["xmux"] == "off"  # noqa: S101
    assert rb.json()["xhttp"]["padding"] is False  # noqa: S101


def test_desktop_clash_and_singbox_acceleration_and_mptcp_toggle(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_desktop_clash_and_singbox_acceleration_and_mptcp_toggle。."""
    state = config.load_state()
    # Desktop/mobile Clash profile now includes concurrency, unified-delay, keep-alive, sniffer
    clash = yaml.safe_load(share_links.clash_profile(state, router=False))
    assert clash["tcp-concurrent"] is True  # noqa: S101
    assert clash["unified-delay"] is True  # noqa: S101
    assert clash["keep-alive-interval"] == 30  # noqa: PLR2004, S101
    assert clash["keep-alive-idle"] == 15  # noqa: PLR2004, S101
    assert clash["global-client-fingerprint"] == "chrome"  # noqa: S101
    assert clash["sniffer"]["enable"] is True  # noqa: S101
    assert all("mptcp" not in p for p in clash["proxies"])  # noqa: S101

    # sing-box urltest uses 1m interval + 50ms tolerance
    sb = json.loads(share_links.singbox_profile(state))
    urltest = next(o for o in sb["outbounds"] if o["type"] == "urltest")
    assert urltest["interval"] == "1m"  # noqa: S101
    assert urltest["tolerance"] == 50  # noqa: PLR2004, S101
    assert urltest["idle_timeout"] == "30m"  # noqa: S101

    # Enable MPTCP via guarded setting
    res = client.post("/api/settings", json={"mptcp": True})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    body = res.json()
    assert body["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert body["mptcp"] is True  # noqa: S101

    st_on = config.load_state()
    xcfg = xray_config.build_xray_config(st_on)
    reality_in = next(i for i in xcfg["inbounds"] if i["tag"] == "vless-reality")
    assert reality_in["streamSettings"]["sockopt"]["tcpMptcp"] is True  # noqa: S101

    clash_on = yaml.safe_load(share_links.clash_profile(st_on, router=False))
    tcp_proxies = [p for p in clash_on["proxies"] if p["type"] != "hysteria2"]
    hy_proxy = next(p for p in clash_on["proxies"] if p["type"] == "hysteria2")
    assert all(p.get("mptcp") is True for p in tcp_proxies)  # noqa: S101
    assert "mptcp" not in hy_proxy  # noqa: S101

    sb_on = json.loads(share_links.singbox_profile(st_on))
    sb_tcp = [o for o in sb_on["outbounds"] if o["type"] in ("vless", "trojan")]
    sb_hy = next(o for o in sb_on["outbounds"] if o["type"] == "hysteria2")
    assert all(o.get("tcp_multi_path") is True for o in sb_tcp)  # noqa: S101
    assert "tcp_multi_path" not in sb_hy  # noqa: S101

    # Rollback turns MPTCP back off
    rb = client.post(f"/api/changes/{body['pending_change']['id']}/rollback")
    assert rb.status_code == 200  # noqa: PLR2004, S101
    assert rb.json()["mptcp"] is False  # noqa: S101
