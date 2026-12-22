"""Safety protocol coverage for node, chain and WireGuard mutations.."""  # noqa: CPY001, INP001.
import copy  # noqa: I001
from typing import Any
import threading
import time
import uuid

import pytest

from zeroproxy import apply, chain, change_guard, config, routes, wireguard

GUARD = {"X-ZP-Confirm": "90"}


def post(client: Any, path: Any, payload: Any=None) -> Any:  # noqa: ANN401
    """post。."""
    response = client.post(path, json=payload or {}, headers=GUARD)
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response.json()


def rollback(client: Any) -> Any:  # noqa: ANN401
    """rollback。."""
    item = config.load_state()["pending_change"]
    response = client.post(f'/api/changes/{item["id"]}/rollback')
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    assert response.json()["ok"], response.text  # noqa: S101
    assert response.json()["pending_change"]["state"] == "rolled_back"  # noqa: S101
    return response.json()


def confirm(client: Any) -> Any:  # noqa: ANN401
    """confirm。."""
    item = config.load_state()["pending_change"]
    response = client.post(f'/api/changes/{item["id"]}/confirm')
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101


def code(host: Any="203.0.113.19") -> Any:  # noqa: ANN401
    """code。."""
    reality = config.load_state()["reality"]
    return chain.make_code(host=host, port=8447, uuid=str(uuid.uuid4()),
                           pbk=reality["public_key"], sid=reality["short_id"],
                           sni=reality["server_name"], label="guarded-exit", flow="xtls-rprx-vision")


def stub_probe(monkeypatch: Any) -> Any:  # noqa: ANN401
    """stub_probe。."""
    monkeypatch.setattr(chain, "probe_target", lambda *a, **kw: {"ok":True, "probe_ok":True, "detail":"local test", "ms":1})  # noqa: ARG005


@pytest.mark.parametrize("path,kind,keys", [  # noqa: PT006
    ("/api/nodes/vless-reality/enabled","nodes",["nodes","chain"]),
    ("/api/nodes/chain-a/toggle","nodes",["nodes","chain"]),
    ("/api/chain/exit","chain",["chain"]),
    ("/api/chain/entries/a/pair","chain",["chain"]),
    ("/api/hysteria/hopping","hopping",["hysteria_hopping","hysteria_ports"]),
    ("/api/wireguard/settings","wireguard",["wireguard"]),
    ("/api/wireguard/peers/a/rotate","wireguard",["wireguard"]),
])
def test_guard_protocol_has_explicit_mutation_scope(path: Any,kind: Any,keys: Any) -> Any:  # noqa: ANN401
    """test_guard_protocol_has_explicit_mutation_scope。."""
    assert change_guard.request_keys(path, "POST") == (kind,keys)  # noqa: S101
    assert change_guard.request_keys(path, "GET") is None  # noqa: S101


@pytest.mark.parametrize("path", ["/api/chain/entries/a/probe","/api/wireguard/peers/a/one-time","/api/wireguard/peers/a/config","/api/changes/a/confirm"])
def test_read_and_probe_actions_never_create_network_safety_snapshots(path: Any) -> Any:  # noqa: ANN401
    """test_read_and_probe_actions_never_create_network_safety_snapshots。."""
    assert change_guard.request_keys(path,"POST") is None  # noqa: S101


def test_node_mutation_arms_and_rollback_restores_only_changed_bucket(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_node_mutation_arms_and_rollback_restores_only_changed_bucket。."""
    before = config.load_state()
    result = post(client, "/api/nodes/vless-reality/enabled", {"enabled":False})
    assert result["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert config.load_state()["pending_change"]["keys"] == ["nodes"]  # noqa: S101
    assert "before" not in result["pending_change"]  # noqa: S101
    assert client.post("/api/chain/exit", json={}).status_code == 409  # noqa: PLR2004, S101
    state = config.load_state()
    state["routing"]["template"]="global"
    config.save_state(state)
    rollback(client)
    assert config.load_state()["nodes"] == before["nodes"]  # noqa: S101
    assert config.load_state()["routing"]["template"] == "global"  # noqa: S101


def test_repeat_safe_node_noop_and_legacy_call_are_compatible(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_repeat_safe_node_noop_and_legacy_call_are_compatible。."""
    body = post(client,"/api/nodes/vless-reality/enabled",{"enabled":True})
    assert body["pending_change"] is None  # noqa: S101
    assert client.post("/api/nodes/vless-reality/toggle").status_code == 200  # noqa: PLR2004, S101
    assert not config.load_state().get("pending_change")  # noqa: S101
    assert client.post("/api/nodes/vless-reality/enabled",json={"enabled":True},headers={"X-ZP-Confirm":"bogus"}).status_code == 409  # noqa: PLR2004, S101


def test_stale_guarded_request_is_rejected_before_mutation(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_stale_guarded_request_is_rejected_before_mutation。."""
    before=config.load_state()
    response=client.post("/api/nodes/vless-reality/enabled",json={"enabled":False},headers={**GUARD,"X-ZP-Revision":"stale"})
    assert response.status_code == 409  # noqa: PLR2004, S101
    assert config.load_state()["nodes"] == before["nodes"]  # noqa: S101
    assert not change_guard.active(config.load_state())  # noqa: S101


def test_async_node_completion_starts_confirmation_only_after_apply(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_async_node_completion_starts_confirmation_only_after_apply。."""
    monkeypatch.setenv("ZP_APPLY_ASYNC","1")
    entered,release = threading.Event(),threading.Event()
    def reapply(state: Any,**kwargs) -> Any:  # noqa: ANN003, ANN401, ARG001
        """reapply。."""
        assert not config.lock_held_here()  # noqa: S101
        entered.set()
        assert release.wait(3)  # noqa: S101
        return [{"ok":True,"name":"test"}]
    monkeypatch.setattr(apply,"reapply",reapply)
    body=post(client,"/api/nodes/vless-reality/enabled",{"enabled":False})
    try:
        assert entered.wait(2)  # noqa: S101
        assert body["pending_change"]["state"] == "applying"  # noqa: S101
        assert not body["pending_change"]["deadline"]  # noqa: S101
    finally:
        release.set()
    until=time.time()+3
    while time.time()<until and config.load_state()["pending_change"]["state"]=="applying":
        time.sleep(.02)
    assert config.load_state()["pending_change"]["state"]=="awaiting_confirmation"  # noqa: S101
    confirm(client)


def test_chain_exit_generation_rotation_disable_and_rollback(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_chain_exit_generation_rotation_disable_and_rollback。."""
    before=copy.deepcopy(config.load_state()["chain"])
    post(client,"/api/chain/exit",{"action":"generate"})
    rollback(client)
    assert config.load_state()["chain"]==before  # noqa: S101
    post(client,"/api/chain/exit",{"action":"generate"})
    confirm(client)
    original=copy.deepcopy(config.load_state()["chain"])
    post(client,"/api/chain/exit",{"action":"rotate"})
    assert config.load_state()["chain"]["exit"]["uuid"] != original["exit"]["uuid"]  # noqa: S101
    rollback(client)
    assert config.load_state()["chain"]==original  # noqa: S101
    post(client,"/api/chain/exit",{"action":"disable"})
    rollback(client)
    assert config.load_state()["chain"]["exit"]["enabled"]  # noqa: S101


def test_chain_add_update_pair_delete_and_compensating_rollback(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_chain_add_update_pair_delete_and_compensating_rollback。."""
    stub_probe(monkeypatch)
    before=copy.deepcopy(config.load_state()["chain"])
    body=post(client,"/api/chain/entries",{"code":code()})
    identity=body["chain"]["entries"][0]["id"]
    rollback(client)
    assert config.load_state()["chain"]==before  # noqa: S101
    body=post(client,"/api/chain/entries",{"code":code()})
    confirm(client)
    identity=body["chain"]["entries"][0]["id"]
    original=copy.deepcopy(config.load_state()["chain"])
    post(client,f"/api/chain/entries/{identity}",{"default_out":True})
    rollback(client)
    assert config.load_state()["chain"]==original  # noqa: S101
    post(client,f"/api/chain/entries/{identity}/pair",{"code":code("203.0.113.29")})
    rollback(client)
    assert config.load_state()["chain"]==original  # noqa: S101
    response=client.delete(f"/api/chain/entries/{identity}",headers=GUARD)
    assert response.status_code==200,response.text  # noqa: PLR2004, S101
    rollback(client)
    assert config.load_state()["chain"]==original  # noqa: S101


def test_chain_probe_concurrency_uses_commit_time_revision_check(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_chain_probe_concurrency_uses_commit_time_revision_check。."""
    revision=config.configuration_revision(config.load_state())
    def probe(*a,**kw) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """probe。."""
        state=config.load_state()
        state["nodes"]["vless-reality"]=False
        config.save_state(state)
        return {"ok":True,"probe_ok":True,"detail":"local test","ms":1}
    monkeypatch.setattr(chain,"probe_target",probe)
    response=client.post("/api/chain/entries",json={"code":code()},headers={**GUARD,"X-ZP-Revision":revision})
    assert response.status_code==409,response.text  # noqa: PLR2004, S101
    assert not config.load_state()["chain"]["entries"]  # noqa: S101
    assert not change_guard.active(config.load_state())  # noqa: S101


def test_hopping_uses_same_confirmation_and_restores_range(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_hopping_uses_same_confirmation_and_restores_range。."""
    before=config.load_state()
    post(client,"/api/hysteria/hopping")
    rollback(client)
    state=config.load_state()
    assert state["hysteria_hopping"]==before["hysteria_hopping"]  # noqa: S101
    assert state["hysteria_ports"]==before["hysteria_ports"]  # noqa: S101


def test_wireguard_enable_and_settings_restored_by_common_apply(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_wireguard_enable_and_settings_restored_by_common_apply。."""
    before=copy.deepcopy(config.load_state()["wireguard"])
    body=post(client,"/api/wireguard/settings",{"enabled":True})
    assert body["pending_change"]["state"]=="awaiting_confirmation"  # noqa: S101
    rollback(client)
    assert config.load_state()["wireguard"]["enabled"]==before["enabled"]  # noqa: S101
    post(client,"/api/wireguard/settings",{"enabled":True})
    confirm(client)
    before=copy.deepcopy(config.load_state()["wireguard"])
    post(client,"/api/wireguard/settings",{"mtu":1320})
    rollback(client)
    assert config.load_state()["wireguard"]["mtu"]==before["mtu"]  # noqa: S101


@pytest.mark.parametrize("action",["add","update","rotate","delete"])
def test_wireguard_peer_changes_restore_authorization_and_identity(client: Any,configured: Any,action: Any) -> Any:  # noqa: ANN401, ARG001
    """test_wireguard_peer_changes_restore_authorization_and_identity。."""
    client.post("/api/wireguard/settings",json={"enabled":True})
    initial=client.post("/api/wireguard/peers",json={"name":"original"}).json()
    peer_id=initial["peer_id"]
    before=copy.deepcopy(config.load_state()["wireguard"]["peers"])
    if action=="add":
        result=post(client,"/api/wireguard/peers",{"name":"temporary"})
    elif action=="update":
        result=post(client,f"/api/wireguard/peers/{peer_id}",{"enabled":False})
    elif action=="rotate":
        result=post(client,f"/api/wireguard/peers/{peer_id}/rotate")
    else:
        response=client.delete(f"/api/wireguard/peers/{peer_id}",headers=GUARD)
        assert response.status_code==200,response.text  # noqa: PLR2004, S101
        result=response.json()
    assert result["pending_change"]["state"]=="awaiting_confirmation"  # noqa: S101
    rollback(client)
    assert config.load_state()["wireguard"]["peers"]==before  # noqa: S101


def test_wireguard_sync_failure_and_exception_queue_recovery(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """failed。."""
    """test_wireguard_sync_failure_and_exception_queue_recovery。"""
    def failed(state: Any,**kwargs): return False,"sync failed"  # noqa: ANN003, ANN202, ANN401, ARG001
    monkeypatch.setattr(wireguard,"sync",failed)
    result=post(client,"/api/wireguard/settings",{"enabled":True})
    assert result["pending_change"]["state"]=="rollback_pending"  # noqa: S101
    assert not result["steps"][0]["ok"]  # noqa: S101
    monkeypatch.setattr(wireguard,"sync",lambda *a,**kw:(True,"restored"))  # noqa: ARG005
    rollback(client)
    monkeypatch.setattr(routes.services,"open_firewall_port",lambda *a,**kw: (_ for _ in ()).throw(ValueError("firewall failed")))  # noqa: ARG005
    response=client.post("/api/wireguard/settings",json={"enabled":True},headers=GUARD)
    assert response.status_code==409  # noqa: PLR2004, S101
    assert config.load_state()["pending_change"]["state"]=="rollback_pending"  # noqa: S101


def test_rollback_waits_for_wireguard_transaction_before_touching_state(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_rollback_waits_for_wireguard_transaction_before_touching_state。."""
    post(client,"/api/wireguard/settings",{"enabled":True})
    before=copy.deepcopy(config.load_state())
    entered,release=threading.Event(),threading.Event()
    def hold() -> Any:  # noqa: ANN401
        """hold。."""
        with wireguard.operation():
            entered.set()
            assert release.wait(3)  # noqa: S101
    worker=threading.Thread(target=hold)
    worker.start()
    try:
        assert entered.wait(2)  # noqa: S101
        with pytest.raises(wireguard.OperationBusy):
            routes.rollback_network_change(force=True)
        assert config.load_state()["wireguard"]==before["wireguard"]  # noqa: S101
        assert config.load_state()["pending_change"]["state"]=="awaiting_confirmation"  # noqa: S101
        response=client.post(f'/api/changes/{before["pending_change"]["id"]}/rollback')
        assert response.status_code==409,response.text  # noqa: PLR2004, S101
    finally:
        release.set()
    worker.join(2)
    rollback(client)


def test_pending_wireguard_guard_defers_expiry_bookkeeping(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_pending_wireguard_guard_defers_expiry_bookkeeping。."""
    from zeroproxy import main  # noqa: PLC0415
    client.post("/api/wireguard/settings",json={"enabled":True})
    peer_id=client.post("/api/wireguard/peers",json={"name":"expired"}).json()["peer_id"]
    state=config.load_state()
    wireguard.find_peer(state,peer_id)["expires_at"]=1
    config.save_state(state)
    post(client,"/api/wireguard/settings",{"mtu":1320})
    before=copy.deepcopy(config.load_state()["wireguard"])
    main._wireguard_once()  # noqa: SLF001
    assert config.load_state()["wireguard"]==before  # noqa: S101
    confirm(client)
    main._wireguard_once()  # noqa: SLF001
    assert wireguard.find_peer(config.load_state(),peer_id)["enabled"] is False  # noqa: S101


def test_guard_keeps_existing_pair_failure_compensation(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_guard_keeps_existing_pair_failure_compensation。."""
    stub_probe(monkeypatch)
    added=client.post("/api/chain/entries",json={"code":code()}).json()
    identity=added["chain"]["entries"][0]["id"]
    original=copy.deepcopy(config.load_state()["chain"])
    calls=[]
    def reapply(state: Any,**kw) -> Any:  # noqa: ANN003, ANN401, ARG001
        """reapply。."""
        calls.append(1)
        return [{"name":"apply","ok":len(calls)>1,"detail":"failed first apply" if len(calls)==1 else "restored"}]
    monkeypatch.setattr(apply,"reapply",reapply)
    result=post(client,f"/api/chain/entries/{identity}/pair",{"code":code("203.0.113.29")})
    assert result["pending_change"]["state"]=="rollback_pending"  # noqa: S101
    assert result["steps"][-1]["name"]=="恢复原配对参数" and result["steps"][-1]["ok"]  # noqa: PT018, S101
    assert config.load_state()["chain"]==original  # noqa: S101
    rollback(client)
    assert config.load_state()["chain"]==original  # noqa: S101


def test_backup_remains_available_during_network_confirmation(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_backup_remains_available_during_network_confirmation。."""
    post(client,"/api/nodes/vless-reality/enabled",{"enabled":False})
    response=client.post("/api/backup",json={"encrypt":0})
    assert response.status_code==200,response.text  # noqa: PLR2004, S101
    assert response.json()["checksum"]  # noqa: S101


def test_explicit_force_keeps_failed_probe_as_warning_not_automatic_revert(client: Any,configured: Any,monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_explicit_force_keeps_failed_probe_as_warning_not_automatic_revert。."""
    monkeypatch.setattr(chain,"probe_target",lambda *a,**kw:{"ok":False,"probe_ok":True,"detail":"unreachable"})  # noqa: ARG005
    result=post(client,"/api/chain/entries",{"code":code(),"force":True})
    assert result["pending_change"]["state"]=="awaiting_confirmation"  # noqa: S101
    assert result["chain"]["entries"][0]["last_probe"]["ok"] is False  # noqa: S101
    observation=next(s for s in result["steps"] if s.get("probe_observation"))
    assert observation["warning"] and observation["probe_ok"] is False  # noqa: PT018, S101
    assert observation["ok"]  # Accepted add, not a claim that the probe passed.  # noqa: S101
    confirm(client)
    assert config.load_state()["chain"]["entries"]  # noqa: S101


def test_repeated_rollback_attempts_never_override_external_configuration(client: Any,configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_repeated_rollback_attempts_never_override_external_configuration。."""
    post(client,"/api/nodes/vless-reality/enabled",{"enabled":False})
    state=config.load_state()
    state["nodes"]["trojan"]=False
    config.save_state(state)
    identity=state["pending_change"]["id"]
    for _ in range(2):
        response=client.post(f"/api/changes/{identity}/rollback")
        assert response.status_code==200,response.text  # noqa: PLR2004, S101
        assert response.json()["ok"] is False  # noqa: S101
        assert config.load_state()["nodes"]==state["nodes"]  # noqa: S101
    event=config.audit_view(config.load_state()["audit"][-1])
    assert event["action"]=="network_rollback_failed"  # noqa: S101
    assert event["ok"] is False and event["label"]=="网络回滚失败"  # noqa: PT018, S101
