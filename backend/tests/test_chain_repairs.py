"""Regression cases from the chain review, including overlapping operations.."""  # noqa: CPY001, INP001.
import copy
from typing import Any

import pytest
from test_chain import _bad_probe, _fake_code, _ok_probe, _v3_code

from zeroproxy import chain, chain_quic, config, routes, xray_config


def test_remote_and_local_certificates_are_independent(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_remote_and_local_certificates_are_independent。."""
    monkeypatch.setattr(chain_quic, "binary", lambda: "/fake/hysteria")
    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    response = client.post("/api/chain/entries", json={"code": _v3_code(config.load_state()), "transport": "hysteria2"})
    assert response.status_code == 200  # noqa: PLR2004, S101
    state = config.load_state()
    state["chain"]["exit"].update(enabled=True, hy_enabled=True)
    monkeypatch.setattr(routes, "_chain_exit_pin", lambda state: "cd" * 32)  # noqa: ARG005
    monkeypatch.setattr(chain, "exit_code", lambda state: "")  # noqa: ARG005
    view = routes._chain_view(state)  # noqa: SLF001
    assert view["entries"][0]["pin_ok"] and not view["entries"][0]["needs_repair"]  # noqa: PT018, S101
    assert not view["pin_mismatch"]  # noqa: S101


@pytest.mark.parametrize("flow", ["", "xtls-rprx-vision"])
def test_probe_and_runtime_use_identical_outbound(configured: Any, flow: Any) -> Any:  # noqa: ANN401, ARG001
    """test_probe_and_runtime_use_identical_outbound。."""
    target = chain.parse_code(_fake_code(config.load_state(), flow=flow))
    entry = {**target, "id": "probe"}
    expected = xray_config.chain_entry_outbound(entry)
    expected["tag"] = "chain-out"
    assert chain.client_config(target, 10001)["outbounds"][0] == expected  # noqa: S101
    assert chain.client_config(chain.as_target(entry), 10001)["outbounds"][0] == expected  # noqa: S101
    assert chain.as_target({**entry, "flow": ""})["flow"] == ""  # noqa: S101


def test_overlapping_adds_recheck_duplicate_target(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_overlapping_adds_recheck_duplicate_target。."""
    code = _fake_code(config.load_state())
    entered = False
    nested = []
    def probe(target: Any, timeout: Any=10, state: Any=None) -> Any:  # noqa: ANN401, ARG001
        """probe。."""
        nonlocal entered
        if not entered:
            entered = True
            nested.append(client.post("/api/chain/entries", json={"code": code}).status_code)
        return _ok_probe()(target)
    monkeypatch.setattr(chain, "probe_target", probe)
    response = client.post("/api/chain/entries", json={"code": code})
    assert nested == [200] and response.status_code == 409  # noqa: PLR2004, PT018, S101
    assert len(config.load_state()["chain"]["entries"]) == 1  # noqa: S101


def test_overlapping_quic_adds_recheck_reserved_socks_ports(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_overlapping_quic_adds_recheck_reserved_socks_ports。."""
    monkeypatch.setattr(chain_quic, "binary", lambda: "/fake/hysteria")
    monkeypatch.setattr(chain.services, "port_available", lambda *args: True)  # noqa: ARG005
    entered = False
    def probe(target: Any, timeout: Any=10, state: Any=None) -> Any:  # noqa: ANN401, ARG001
        """probe。."""
        nonlocal entered
        if not entered:
            entered = True
            response = client.post("/api/chain/entries", json={"code": _v3_code(config.load_state(), host="second.example.com"), "transport": "hysteria2"})
            assert response.status_code == 200  # noqa: PLR2004, S101
        return _ok_probe()(target)
    monkeypatch.setattr(chain, "probe_target", probe)
    response = client.post("/api/chain/entries", json={"code": _v3_code(config.load_state(), host="first.example.com"), "transport": "hysteria2"})
    assert response.status_code == 200  # noqa: PLR2004, S101
    rows = config.load_state()["chain"]["entries"]
    assert len({e["hy_socks_port"] for e in rows}) == 2  # noqa: PLR2004, S101
    assert not ({e["hy_socks_port"] for e in rows} & {e["local_port"] for e in rows})  # noqa: S101


def test_port_allocators_share_reservations(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_port_allocators_share_reservations。."""
    state = config.load_state()
    base = chain_quic.SOCKS_PORT_BASE
    state["chain"]["entries"] = [{"id": "a", "local_port": base, "hy_socks_port": base + 1}]
    monkeypatch.setattr(chain.services, "port_available", lambda *args: True)  # noqa: ARG005
    assert chain_quic.pick_socks_port(state) == base + 2  # noqa: S101
    with pytest.raises(ValueError):  # noqa: PT011
        chain.pick_port(state, base + 1)
    assert chain_quic.pick_socks_port(state, reserved={base + 2}) == base + 3  # noqa: S101


def test_explicit_port_is_not_silently_reassigned(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_explicit_port_is_not_silently_reassigned。."""
    def probe(target: Any, timeout: Any=10, state: Any=None) -> Any:  # noqa: ANN401, ARG001
        """probe。."""
        state = config.load_state()
        state["chain"]["entries"].append({"id": "reserved", "local_port": 19001})
        config.save_state(state)
        return _ok_probe()(target)
    monkeypatch.setattr(chain, "probe_target", probe)
    response = client.post("/api/chain/entries", json={"code": _fake_code(config.load_state()), "local_port": 19001})
    assert response.status_code == 409  # noqa: PLR2004, S101
    assert len(config.load_state()["chain"]["entries"]) == 1  # noqa: S101


@pytest.mark.parametrize("value,expected", [("999.999.999.999", ""), ("error upstream 1.2.3.4", ""), ("2001:db8::1\n", "2001:db8::1"), ("203.0.113.9\n", "203.0.113.9")])  # noqa: PT006
def test_exit_echo_requires_a_complete_valid_ip(monkeypatch: Any, value: Any, expected: Any) -> Any:  # noqa: ANN401
    """test_exit_echo_requires_a_complete_valid_ip。."""
    monkeypatch.setattr(chain.services, "socks5_http_get", lambda *args: (value, "HTTP 往返成功"))  # noqa: ARG005
    assert chain.read_exit_ip(12345)[0] == expected  # noqa: S101


def add_pair(client: Any, monkeypatch: Any, **payload) -> Any:  # noqa: ANN003, ANN401
    """add_pair。."""
    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    monkeypatch.setattr(chain_quic, "binary", lambda: "/fake/hysteria")
    response = client.post("/api/chain/entries", json={"code": _v3_code(config.load_state()), **payload})
    assert response.status_code == 200  # noqa: PLR2004, S101
    return response.json()["chain"]["entries"][-1]


def test_transport_changes_invalidate_proof(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_transport_changes_invalidate_proof。."""
    entry = add_pair(client, monkeypatch)
    assert entry["probe_current"] is True  # noqa: S101
    response = client.post(f"/api/chain/entries/{entry['id']}", json={"transport": "hysteria2"})
    after = response.json()["chain"]["entries"][-1]
    assert after["last_probe"] == {} and after["probe_current"] is False  # noqa: PT018, S101


def test_late_probe_cannot_overwrite_new_configuration(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_late_probe_cannot_overwrite_new_configuration。."""
    entry = add_pair(client, monkeypatch)
    def changed(target: Any, timeout: Any=10, state: Any=None) -> Any:  # noqa: ANN401, ARG001, D401, RUF100
        """changed。."""  # noqa: D401
        response = client.post(f"/api/chain/entries/{entry['id']}", json={"transport": "hysteria2"})
        assert response.status_code == 200  # noqa: PLR2004, S101
        return _ok_probe()(target)
    monkeypatch.setattr(chain, "probe_target", changed)
    response = client.post(f"/api/chain/entries/{entry['id']}/probe")
    assert response.status_code == 409  # noqa: PLR2004, S101
    assert config.load_state()["chain"]["entries"][-1]["last_probe"] == {}  # noqa: S101


def test_pair_update_preserves_node_identity_and_settings(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_update_preserves_node_identity_and_settings。."""
    entry = add_pair(client, monkeypatch, transport="hysteria2", default_out=True, label="Keep me", local_port=19005)
    before = copy.deepcopy(config.load_state()["chain"]["entries"][-1])
    code = _v3_code(config.load_state(), pin="cd" * 32, host="new.example.com")
    response = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": code})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    after = config.load_state()["chain"]["entries"][-1]
    for key in ("id", "local_port", "label", "enabled", "default_out", "created_at", "hy_socks_port"):
        assert after[key] == before[key]  # noqa: S101
    assert after["host"] == "new.example.com" and after["hy_cert_sha256"] == "cd" * 32  # noqa: PT018, S101
    assert response.json()["chain"]["entries"][-1]["probe_current"] is True  # noqa: S101


def test_pair_failure_preserves_credentials(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_failure_preserves_credentials。."""
    entry = add_pair(client, monkeypatch)
    before = copy.deepcopy(config.load_state()["chain"]["entries"])
    monkeypatch.setattr(chain, "probe_target", _bad_probe())
    response = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": _v3_code(config.load_state(), host="new.example.com")})
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert config.load_state()["chain"]["entries"] == before  # noqa: S101


def test_pair_update_refuses_stale_snapshot(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_update_refuses_stale_snapshot。."""
    entry = add_pair(client, monkeypatch)
    def mutate(target: Any, timeout: Any=10, state: Any=None) -> Any:  # noqa: ANN401, ARG001
        """mutate。."""
        changed = client.post(f"/api/chain/entries/{entry['id']}", json={"transport": "hysteria2"})
        assert changed.status_code == 200  # noqa: PLR2004, S101
        return _ok_probe()(target)
    monkeypatch.setattr(chain, "probe_target", mutate)
    response = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": _v3_code(config.load_state(), host="new.example.com")})
    assert response.status_code == 409  # noqa: PLR2004, S101
    assert config.load_state()["chain"]["entries"][-1]["host"] == entry["host"]  # noqa: S101


def test_pair_update_auth_and_validation(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_update_auth_and_validation。."""
    entry = add_pair(client, monkeypatch, transport="hysteria2")
    path = f"/api/chain/entries/{entry['id']}/pair"
    assert client.post(path, json={"code": "broken"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post(path, json={"code": _fake_code(config.load_state())}).status_code == 400  # noqa: PLR2004, S101
    client.post("/api/logout")
    assert client.post(path, json={"code": "broken"}).status_code == 401  # noqa: PLR2004, S101


@pytest.mark.parametrize("async_mode,raises", [(False, False), (False, True), (True, False), (True, True)])  # noqa: PT006
def test_failed_pair_apply_restores_old_credentials(client: Any, configured: Any, monkeypatch: Any, async_mode: Any, raises: Any) -> Any:  # noqa: ANN401, ARG001
    """test_failed_pair_apply_restores_old_credentials。."""
    import time  # noqa: PLC0415

    from zeroproxy import apply  # noqa: PLC0415
    entry = add_pair(client, monkeypatch, label="Keep me", local_port=19007)
    old = copy.deepcopy(config.load_state()["chain"]["entries"][-1])
    real_apply = apply.reapply
    def fail_new(state: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401
        """fail_new。."""
        if state["chain"]["entries"][-1]["host"] == "new.example.com":
            if raises:
                msg = "simulated restart failure"
                raise RuntimeError(msg)
            return [{"name": "重启", "ok": False, "detail": "simulated failure", "ms": 0}]
        return real_apply(state, *args, **kwargs)
    monkeypatch.setattr(apply, "reapply", fail_new)
    monkeypatch.setenv("ZP_APPLY_ASYNC", "1" if async_mode else "0")
    response = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": _v3_code(config.load_state(), host="new.example.com")})
    assert response.status_code == 200  # noqa: PLR2004, S101
    result = response.json()
    if async_mode:
        for _ in range(500):
            result = client.get("/api/apply/job", params={"id": result.get("id") or result["job"]["id"]}).json()
            if result["state"] != "running":
                break
            time.sleep(.01)
        assert result["state"] == "failed"  # noqa: S101
    assert any(not step["ok"] for step in result["steps"]) or result.get("state") == "failed"  # noqa: S101
    assert any(step["name"] == "恢复原配对参数" and step["ok"] for step in result["steps"])  # noqa: S101
    assert config.load_state()["chain"]["entries"][-1] == old  # noqa: S101


def test_pair_compensation_does_not_overwrite_a_newer_edit(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pair_compensation_does_not_overwrite_a_newer_edit。."""
    from zeroproxy import apply  # noqa: PLC0415
    entry = add_pair(client, monkeypatch)
    def fail_after_another_edit(state: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """fail_after_another_edit。."""
        fresh = config.load_state()
        fresh["chain"]["entries"][-1]["host"] = "third.example.com"
        config.save_state(fresh)
        return [{"name": "重启", "ok": False, "detail": "failure", "ms": 0}]
    monkeypatch.setattr(apply, "reapply", fail_after_another_edit)
    response = client.post(f"/api/chain/entries/{entry['id']}/pair", json={"code": _v3_code(config.load_state(), host="new.example.com")})
    assert response.status_code == 200  # noqa: PLR2004, S101
    assert config.load_state()["chain"]["entries"][-1]["host"] == "third.example.com"  # noqa: S101
    assert any("未覆盖" in step["detail"] for step in response.json()["steps"])  # noqa: S101


def test_primary_probe_has_a_chain_configuration_revision(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_primary_probe_has_a_chain_configuration_revision。."""
    entry = add_pair(client, monkeypatch)
    from zeroproxy import services  # noqa: PLC0415
    before = chain.routing_fingerprint(config.load_state())
    monkeypatch.setattr(services, "tcp_connect_ms", lambda *args: (True, 1, "ok"))  # noqa: ARG005
    probe = services.probe_all(config.load_state())
    assert probe["chain_revision"] == before  # noqa: S101
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})
    assert chain.routing_fingerprint(config.load_state()) != before  # noqa: S101


@pytest.mark.parametrize("flow", ["", "xtls-rprx-vision"])
def test_local_warmup_keeps_the_inbound_flow(configured: Any, monkeypatch: Any, flow: Any) -> Any:  # noqa: ANN401, ARG001
    """test_local_warmup_keeps_the_inbound_flow。."""
    import json  # noqa: PLC0415
    target = chain.parse_code(_fake_code(config.load_state(), flow=flow))
    observed = []
    class Proc:
        """terminate。."""

        def terminate(self): pass  # noqa: ANN202
        """wait。"""
        def wait(self, timeout: Any=None): return 0  # noqa: ANN202, ANN401, ARG002
    def spawn(args: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401, ARG001
        """spawn。."""
        with open(args[-1], encoding="utf-8") as fh:  # noqa: PTH123
            cfg = json.load(fh)
        observed.append(cfg)
        return Proc()
    monkeypatch.setattr(chain.services, "tcp_connect_ms", lambda *args: (True, 1, "ok"))  # noqa: ARG005
    monkeypatch.setattr(chain.subprocess, "Popen", spawn)
    monkeypatch.setattr(chain, "_wait_socks", lambda *args: "")  # noqa: ARG005
    monkeypatch.setattr(chain, "read_exit_ip", lambda *args: ("203.0.113.1", "ok"))  # noqa: ARG005
    assert chain._warm_one("fake", target, .1)[0] is True  # noqa: S101, SLF001
    # 泄漏的后台预热线程 (conftest 的 drain 夹具是第一道防线, 这里是第二道) 可能
    # 也塞进默认节点的配置 —— 只认指向本 target 的那份 (uuid 每次生成唯一)。
    mine = [
        c for c in observed
        if c["outbounds"][0]["settings"].get("id") == target["uuid"]
    ]
    assert len(mine) == 1  # noqa: S101
    assert mine[0]["outbounds"][0]["settings"]["flow"] == flow  # noqa: S101
