"""End-to-end regression suite for multi-server chained proxy upgrades.

Covers:
  1. Guarded 90s mutation window allows chain probe without breaking confirm/rollback.
  2. Device subscription config_rev ignores probe telemetry, exit settings, and failover.
  3. QUIC process manager restarts stale-config external processes and stops disabled ones.
  4. Exit hy_sni dynamically tracks domain & Reality SNI changes.
  5. Per-entry independent exit grants (add / rotate / revoke) across Xray + Hysteria 2.
  6. Controlled 3-hop cascade (A -> B -> C) and DNS-aware self-loop prevention.
  7. Default hy_port conflict check, node-toggle v2 QUIC guard, 1-step pair->QUIC upgrade,
     backup restore validation, chain-exit traffic stats, QUIC exit_peers, and fallback hysteresis.
  8. Full client alignment: OpenWrt multi-server agent.sh, dae, macOS/Windows desktop DNS, AI Brain.
"""
# ruff: noqa: ANN401, PLR2004, S101
from __future__ import annotations

import copy
import subprocess
from pathlib import Path
from typing import Any

import yaml
from test_chain import _add_entry, _fake_code, _ok_probe, _v3_code

from zeroproxy import (
    ai_brain,
    apply,
    chain,
    chain_quic,
    change_guard,
    config,
    dae_config,
    devices,
    routes,
    services,
    share_links,
    xray_config,
)

GUARD = {"X-ZP-Confirm": "90"}


def test_probe_allowed_during_confirmation_and_keeps_confirm_valid(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """Clicking probe inside the 90s confirmation window must succeed and not break confirm()."""
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.41"))
    res = client.post(
        "/api/chain/entries",
        json={"code": _fake_code(config.load_state(), host="203.0.113.41")},
        headers=GUARD,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["pending_change"]["state"] == "awaiting_confirmation"
    entry_id = body["chain"]["entries"][0]["id"]
    change_id = body["pending_change"]["id"]

    # Probe inside the confirmation window must be allowed (not 409)
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.42"))
    probed = client.post(f"/api/chain/entries/{entry_id}/probe")
    assert probed.status_code == 200, probed.text
    assert probed.json()["chain"]["entries"][0]["last_probe"]["exit_ip"] == "203.0.113.42"

    # Confirming the pending change must still succeed after last_probe changed
    confirmed = client.post(f"/api/changes/{change_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["pending_change"]["state"] == "confirmed"


def test_device_config_rev_ignores_probe_exit_and_failover(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """Probing, managing exit/grants, or changing server-only failover must not churn client config_rev."""
    entry = _add_entry(client, monkeypatch, label="US-1")
    rev_before = devices.config_rev(config.load_state())
    srev_before = devices.config_rev_structural(config.load_state())

    # 1. Probing updates last_probe -> config_rev must stay identical
    monkeypatch.setattr(chain, "probe_target", _ok_probe("198.51.100.99"))
    assert client.post(f"/api/chain/entries/{entry['id']}/probe").status_code == 200
    assert devices.config_rev(config.load_state()) == rev_before
    assert devices.config_rev_structural(config.load_state()) == srev_before

    # 2. Enabling exit and adding grants -> config_rev must stay identical
    assert client.post("/api/chain/exit", json={"action": "generate", "port": 8666}).status_code == 200
    assert client.post("/api/chain/exit/grants", json={"name": "HK"}).status_code == 200
    assert devices.config_rev(config.load_state()) == rev_before

    # 3. Changing server-only chain failover -> config_rev must stay identical
    fo_res = client.post("/api/settings", json={"chain_failover": "fallback"})
    assert fo_res.status_code == 200
    assert devices.config_rev(config.load_state()) == rev_before
    pending = config.load_state().get("pending_change") or {}
    if pending.get("state") == "awaiting_confirmation":
        assert client.post(f"/api/changes/{pending['id']}/confirm").status_code == 200

    # 4. Changing client-visible default_out or label -> config_rev MUST advance
    assert client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True}).status_code == 200
    assert devices.config_rev(config.load_state()) != rev_before


def test_quic_external_stale_process_is_not_reused_and_disabled_is_stopped(
    configured: Any, monkeypatch: Any, tmp_path: Path,  # noqa: ARG001
) -> None:
    """Stale external hysteria process with changed fingerprint must not be claimed as current."""
    monkeypatch.setattr(chain_quic, "work_dir", lambda: str(tmp_path))
    key = "exit"
    (tmp_path / f"{key}.pid").write_text("42424 old-fp\n", encoding="utf-8")
    (tmp_path / f"{key}.yaml").write_text("listen: :8448\n", encoding="utf-8")
    our_cmd = f"/usr/local/bin/hysteria server -c {tmp_path}/{key}.yaml"
    monkeypatch.setattr(chain_quic, "_cmdline", lambda pid: our_cmd if pid == 42424 else "")
    monkeypatch.setattr(chain_quic, "_port_in_use", lambda k: True)  # noqa: ARG005

    # Exact fingerprint match -> claimable; changed fingerprint -> NOT claimable!
    assert chain_quic._already_running_elsewhere(key, "old-fp") is True  # noqa: SLF001
    assert chain_quic._already_running_elsewhere(key, "new-fp") is False  # noqa: SLF001

    # When QUIC is disabled, _sync_locked must stop the external process and remove stale files
    stopped: list[str] = []
    monkeypatch.setattr(chain_quic, "binary", lambda: "/fake/hysteria")
    monkeypatch.setattr(chain_quic, "_reap_stale", lambda: None)
    monkeypatch.setattr(chain_quic, "_stop_external", stopped.append)
    state = config.load_state()
    state["chain"]["exit"]["enabled"] = False
    ok, _ = chain_quic.sync(state)
    assert ok is True
    assert "exit" in stopped
    assert not (tmp_path / f"{key}.yaml").exists()


def test_exit_code_uses_live_hy_sni_after_domain_or_sni_change(
    client: Any, configured: Any,  # noqa: ARG001
) -> None:
    """exit_code must never export a stale hy_sni after domain or Reality SNI changes."""
    res = client.post(
        "/api/chain/exit",
        json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667},
    )
    assert res.status_code == 200, res.text
    with config.locked():
        state = config.load_state()
        state["domain"] = "fresh.example.com"
        state["chain"]["exit"]["hy_sni"] = "stale.example.com"
        config.save_state(state)
    parsed = chain.parse_code(chain.exit_code(config.load_state()))
    assert parsed["host"] == "fresh.example.com"
    assert parsed["hy_sni"] == "fresh.example.com"

    # Changing Reality SNI on IP-only server also updates stored exit.hy_sni
    with config.locked():
        state = config.load_state()
        state["domain"] = "203.0.113.55"
        config.save_state(state)
    r2 = client.post("/api/settings", json={"reality_sni": "www.apple.com"})
    assert r2.status_code == 200, r2.text
    assert config.load_state()["chain"]["exit"]["hy_sni"] == "www.apple.com"


def test_multi_entry_exit_grants_lifecycle(
    client: Any, configured: Any,  # noqa: ARG001
) -> None:
    """Exit server supports independent per-entry grants with isolated rotation and revocation."""
    res = client.post(
        "/api/chain/exit",
        json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667},
    )
    assert res.status_code == 200, res.text

    g1 = client.post("/api/chain/exit/grants", json={"name": "香港入口"}).json()["chain"]["exit"]["grants"][0]
    g2 = client.post("/api/chain/exit/grants", json={"name": "日本入口"}).json()["chain"]["exit"]["grants"][1]
    c1 = chain.parse_code(g1["code"])
    c2 = chain.parse_code(g2["code"])
    assert c1["uuid"] != c2["uuid"]
    assert c1["hy_pw"]
    assert c2["hy_pw"]
    assert c1["hy_pw"] != c2["hy_pw"]

    # Xray chain-exit inbound includes primary + both grants
    state = config.load_state()
    exit_in = next(i for i in xray_config.build_xray_config(state)["inbounds"] if i["tag"] == "chain-exit")
    client_ids = {c["id"] for c in exit_in["settings"]["clients"]}
    assert {state["chain"]["exit"]["uuid"], c1["uuid"], c2["uuid"]} <= client_ids

    # QUIC server switches to command auth for multi-credentials
    hy_cfg = chain_quic.server_config(state)
    assert "type: command" in hy_cfg
    assert "exit-auth.py" in hy_cfg

    # Rotate grant 1: grant 2 stays untouched
    rot = client.post(f"/api/chain/exit/grants/{g1['id']}/rotate").json()["chain"]["exit"]["grants"]
    rot_g1 = next(g for g in rot if g["id"] == g1["id"])
    rot_g2 = next(g for g in rot if g["id"] == g2["id"])
    assert chain.parse_code(rot_g1["code"])["uuid"] != c1["uuid"]
    assert chain.parse_code(rot_g2["code"])["uuid"] == c2["uuid"]

    # Revoke grant 1: grant 2 remains active
    deleted = client.delete(f"/api/chain/exit/grants/{g1['id']}").json()["chain"]["exit"]["grants"]
    assert [g["id"] for g in deleted] == [g2["id"]]


def test_cascade_routing_and_dns_self_loop_detection(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """Cascade flag controls whether chain-exit forwards to default_out; DNS alias self-loop is blocked."""
    client.post("/api/chain/exit", json={"action": "generate", "port": 8666})
    entry = _add_entry(client, monkeypatch, label="US-Exit")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})

    # Cascade off by default: chain-exit does not follow default_out
    cfg_off = xray_config.build_xray_config(config.load_state())
    assert not any("chain-exit" in (r.get("inboundTag") or []) for r in cfg_off["routing"]["rules"])
    reality_rules = [
        r for r in cfg_off["routing"]["rules"]
        if "vless-reality" in (r.get("inboundTag") or [])
    ]
    assert reality_rules == []

    # Cascade on: chain-exit follows default_out (A -> B -> C)
    res = client.post("/api/chain/exit", json={"action": "generate", "cascade": True})
    assert res.status_code == 200, res.text
    cfg_on = xray_config.build_xray_config(config.load_state())
    default_rule_on = next(
        r for r in cfg_on["routing"]["rules"]
        if r.get("outboundTag") == f"chain-out-{entry['id']}" and "chain-exit" in r.get("inboundTag", [])
    )
    assert "chain-exit" in default_rule_on["inboundTag"]
    assert "vless-reality" not in default_rule_on["inboundTag"]

    # DNS alias resolving to our own public IP must be blocked by points_at_self
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "198.51.100.88", "at": 1})
    monkeypatch.setattr(services, "resolve_host", lambda host: {"198.51.100.88"} if host == "alias.example.com" else set())
    assert chain.points_at_self(config.load_state(), {"host": "alias.example.com", "port": 8666}) is True


def test_default_hy_port_conflict_and_node_toggle_v2_guard_and_pair_to_quic(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """Verify default 8448 conflict check, node-toggle v2 QUIC block, and 1-step /pair -> QUIC upgrade."""
    # Occupy 8448 with a chain entry local_port, then try enabling exit QUIC on default 8448
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.60"))
    entry = _add_entry(client, monkeypatch, host="203.0.113.60", local_port=chain_quic.DEFAULT_PORT)
    conflict = client.post("/api/chain/exit", json={"action": "generate", "port": 8666, "hy_enabled": True})
    assert conflict.status_code == 400
    assert "占用" in conflict.json()["error"]

    # Node toggle endpoint must reject enabling an unpinned v2 QUIC entry
    with config.locked():
        state = config.load_state()
        state["chain"]["entries"][0].update(
            enabled=False, transport="hysteria2", hy_port=8448, hy_pw="pw", hy_cert_sha256="",
        )
        config.save_state(state)
    nid = f"chain-{entry['id']}"
    assert client.post(f"/api/nodes/{nid}/enabled", json={"enabled": True}).status_code == 400
    assert client.post(f"/api/nodes/{nid}/toggle").status_code == 400

    # Reset to Reality and verify 1-step /pair with transport="hysteria2"
    with config.locked():
        state = config.load_state()
        state["chain"]["entries"][0].update(enabled=True, transport="reality")
        config.save_state(state)
    monkeypatch.setattr(chain_quic, "binary", lambda: "/fake/hysteria")
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.61"))
    v3 = _v3_code(config.load_state(), host="203.0.113.61")
    upgraded = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": v3, "transport": "hysteria2"})
    assert upgraded.status_code == 200, upgraded.text
    after = upgraded.json()["chain"]["entries"][0]
    assert after["transport"] == "hysteria2"
    assert after["hy_socks_port"] > 0

    # Verify node card reports accurate transport (no Vision lie)
    node = next(n for n in upgraded.json()["nodes"] if n["id"] == nid)
    assert "Vision" not in node["transport"]
    assert "QUIC" in node["transport"]


def test_restore_validate_chain_and_traffic_tags_and_quic_peers(
    client: Any, configured: Any, monkeypatch: Any, tmp_path: Path,  # noqa: ARG001
) -> None:
    """Restore validation catches real field names; traffic_tags includes chain-exit; exit_peers sees QUIC."""
    bad = copy.deepcopy(config.load_state())
    bad["chain"]["exit"]["hy_password"] = "bad\npass"  # noqa: S105
    assert "hy_password" in routes._restore_validate(bad)  # noqa: SLF001

    bad2 = copy.deepcopy(config.load_state())
    bad2["chain"]["entries"] = [{"id": "a", "host": "1.2.3.4", "pbk": "bad\npbk"}]
    assert "pbk" in routes._restore_validate(bad2)  # noqa: SLF001

    client.post("/api/chain/exit", json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667})
    state = config.load_state()
    assert "chain-exit" in services.traffic_tags(state)

    monkeypatch.setattr(chain_quic, "work_dir", lambda: str(tmp_path))
    (tmp_path / "exit.log").write_text(
        '2026-12-28T10:00:00Z INFO client connected {"addr": "198.51.100.77:51234", "id": "grant-hk"}\n',
        encoding="utf-8",
    )
    peers = chain.exit_peers(state)
    assert any(p["host"] == "198.51.100.77" and p["transport"] == "hysteria2" for p in peers)


def test_fallback_hysteresis_requires_consecutive_failures(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """min_failures=2 prevents single transient glitch from triggering disruptive failover."""
    first = _add_entry(client, monkeypatch, label="US-Primary")
    second = _add_entry(client, monkeypatch, label="JP-Backup")
    client.post(f"/api/chain/entries/{first['id']}", json={"default_out": True})
    with config.locked():
        state = config.load_state()
        state["chain"]["failover"] = "fallback"
        config.save_state(state)

    chain._FALLBACK_STREAKS.clear()  # noqa: SLF001
    monkeypatch.setattr(
        chain, "probe_target",
        lambda target, timeout=10.0, state=None: (  # noqa: ARG005
            {"ok": False, "probe_ok": True, "ms": None, "exit_ip": "", "detail": "timeout"}
            if target["host"] == first["host"]
            else {"ok": True, "probe_ok": True, "ms": 20.0, "tcp_ms": 10.0, "exit_ip": second["host"], "detail": "ok"}
        ),
    )
    monkeypatch.setattr(change_guard, "active", lambda state: False)  # noqa: ARG005
    monkeypatch.setattr(apply, "reapply", lambda *_a, **_k: [])

    # First failure: streak=1 < 2 -> no switch yet
    assert chain.fallback_tick(min_failures=2) == ""
    assert next(e for e in config.load_state()["chain"]["entries"] if e["id"] == first["id"])["default_out"] is True

    # Second consecutive failure: streak=2 -> switches and records failover_from
    assert chain.fallback_tick(min_failures=2) == "JP-Backup"
    state = config.load_state()
    assert next(e for e in state["chain"]["entries"] if e["id"] == second["id"])["default_out"] is True
    assert state["chain"]["failover_from"] == first["id"]


def test_router_multiserver_agent_and_ai_brain(
    client: Any, configured: Any, monkeypatch: Any, tmp_path: Path,  # noqa: ARG001
) -> None:
    """Verify OpenWrt multi-server agent.sh chain pool, provider ordering, and AI Brain proxy names."""
    _add_entry(client, monkeypatch, label="日本")
    second = _add_entry(client, monkeypatch, label="美国")
    client.post(f"/api/chain/entries/{second['id']}", json={"default_out": True})
    state = config.load_state()

    # 1. AI Brain display name matches share_links.chain_node_name & picks default_out
    assert ai_brain._proxy_display_name(state, f"chain-{second['id']}") == share_links.chain_node_name(second)  # noqa: SLF001

    # 2. Provider profile places default_out chain node first among chain nodes
    prov_a = share_links.provider_profile(state, prefix="hk.example.com")
    prov_a_data = yaml.safe_load(prov_a)
    chain_names = [p["name"] for p in prov_a_data["proxies"] if "链式" in p["name"]]
    assert chain_names == ["hk.example.com · ZeroProxy 链式 · 美国", "hk.example.com · ZeroProxy 链式 · 日本"]

    # 3. OpenWrt multi-server agent.sh places 🌐 链式落地池 BEFORE 🚀 节点选择 in 🌍 落地节点
    skel = share_links.router_skeleton(state, "smart")
    root = Path(__file__).resolve().parents[2]
    agent_src = (root / "backend/zeroproxy/client/runtime/agent.sh").read_text(encoding="utf-8")
    zp_dir = tmp_path / "zp"
    (zp_dir / "servers").mkdir(parents=True)
    (zp_dir / "providers").mkdir(parents=True)
    (zp_dir / "revisions").mkdir(parents=True)
    (zp_dir / "servers/a.json").write_text('{"base":"https://hk.example.com","id":"d1","secret":"s1"}\n', encoding="utf-8")
    (zp_dir / "servers/b.json").write_text('{"base":"https://jp.example.com","id":"d2","secret":"s2"}\n', encoding="utf-8")
    (zp_dir / "revisions/hk_example_com.desired").write_text("aaaaaaaaaaaaaaaa\n", encoding="utf-8")
    (zp_dir / "revisions/jp_example_com.desired").write_text("bbbbbbbbbbbbbbbb\n", encoding="utf-8")
    (zp_dir / "providers/hk_example_com-aaaaaaaaaaaaaaaa.yaml").write_text(prov_a, encoding="utf-8")
    (zp_dir / "providers/jp_example_com-bbbbbbbbbbbbbbbb.yaml").write_text(
        "proxies:\n- name: jp.example.com · ZeroProxy VLESS Reality\n  type: vless\n", encoding="utf-8",
    )
    skel_file = tmp_path / "skel.yaml"
    skel_file.write_text(skel, encoding="utf-8")

    harness = (
        agent_src.split("# 主循环", 1)[0]
        if "# 主循环" in agent_src
        else agent_src[: agent_src.index("http_get() {")]
    )
    script = (
        f"{harness}\n"
        f'ZP_DIR="{zp_dir}"\n'
        f'SERVERS="{zp_dir}/servers"\n'
        f'DEV="{zp_dir}/device.json"\n'
        'caps_flag() { printf 1; }\n'
        'datapath_flag() { printf tun; }\n'
        'tun_mtu_flag() { printf 1500; }\n'
        'caps_get() { printf 0; }\n'
        f'http_get() {{ cat "{skel_file}"; }}\n'
        "build_config\n"
    )
    proc = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=15, check=False)  # noqa: S603, S607
    assert proc.returncode == 0, proc.stderr
    rendered = yaml.safe_load(proc.stdout)
    groups = {g["name"]: g for g in rendered["proxy-groups"]}
    assert "🌐 链式落地池" in groups
    assert groups["🌐 链式落地池"]["filter"] == "(?i)链式"
    assert groups["🌍 落地节点"]["proxies"][0] == "🌐 链式落地池"
    assert groups["🌍 落地节点"]["proxies"][1] == "🚀 节点选择"
    assert groups["🎬 国际流媒体"]["proxies"][0] == "🌍 落地节点"

    # When 0 servers have chain nodes, 🌐 链式落地池 is omitted and 🌍 落地节点 safely falls back to 🚀 节点选择
    (zp_dir / "providers/hk_example_com-aaaaaaaaaaaaaaaa.yaml").write_text(
        "proxies:\n- name: hk.example.com · ZeroProxy VLESS Reality\n  type: vless\n", encoding="utf-8",
    )
    proc_no_chain = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=15, check=False)  # noqa: S603, S607
    assert proc_no_chain.returncode == 0, proc_no_chain.stderr
    rendered_no_chain = yaml.safe_load(proc_no_chain.stdout)
    groups_nc = {g["name"]: g for g in rendered_no_chain["proxy-groups"]}
    assert "🌐 链式落地池" not in groups_nc
    assert groups_nc["🌍 落地节点"]["proxies"] == ["🚀 节点选择"]


def test_dae_and_desktop_singbox_dns(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ARG001
) -> None:
    """Verify dae landing rules/policy and desktop singbox-next leak-free DNS split."""
    _add_entry(client, monkeypatch, label="日本")
    second = _add_entry(client, monkeypatch, label="美国")
    client.post(f"/api/chain/entries/{second['id']}", json={"default_out": True})
    state = config.load_state()

    # 1. dae performance mode includes PURITY_LANDING_DOMAINS and honors leastPing policy
    state["chain"]["failover"] = "leastPing"
    dae_smart, _ = dae_config.render(state, "https://hk.example.com", template="smart")
    assert "scamalytics.com" in dae_smart
    assert "-> landing" in dae_smart
    assert "policy: min_moving_avg" in dae_smart.split("landing {")[1].split("}")[0]
    dae_global, _ = dae_config.render(state, "https://hk.example.com", template="global")
    assert "openai.com" in dae_global
    assert "-> landing" in dae_global

    # 2. Desktop (macOS/Windows) /c/sub?format=singbox-next delivers leak-free AI/landing/CN DNS
    pair = client.post("/api/devices/pair", json={"label": "MacBook"}).json()
    reg = client.post(
        "/c/pair",
        json={"code": pair["code"], "kind": "desktop", "hostname": "mbp", "os": "macOS 15", "arch": "arm64"},
    ).json()
    sub_res = client.get(
        f"/c/sub/{reg['id']}?format=singbox-next&rules=smart",
        headers={"Authorization": f"Bearer {reg['secret']}"},
    )
    assert sub_res.status_code == 200, sub_res.text
    sb = sub_res.json()
    dns_tags = {s["tag"]: s for s in sb["dns"]["servers"]}
    assert dns_tags["ai-dns"]["detour"] == "🤖 AI 服务"
    assert dns_tags["landing-dns"]["detour"] == "🌍 落地节点"
    assert sb["route"]["default_domain_resolver"] == "local-dns"
