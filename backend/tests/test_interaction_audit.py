"""Behavior regressions from the 2026-11-16 interaction/functional audit.."""  # noqa: CPY001, INP001.
import json  # noqa: I001
import os
import threading
import urllib.error
from pathlib import Path

import pytest
from starlette.requests import Request

from zeroproxy import apply, config, crypto, devices, routes, services
from typing import Any


def _seed_configured_panel() -> dict:
    """Write a logged-in panel state without the nginx setup step CI cannot run."""
    state = config.load_state()
    state["configured"] = True
    state["domain"] = "proxy.example.com"
    state["uuid"] = state["uuid"] or crypto.new_vless_uuid()
    if not state["reality"]["private_key"]:
        private_key, public_key, short_id = crypto.new_reality_keys()
        state["reality"]["private_key"] = private_key
        state["reality"]["public_key"] = public_key
        state["reality"]["short_id"] = short_id
    state["subscription_token"] = state["subscription_token"] or "subscription-token-for-tests"
    state["trojan_password"] = state["trojan_password"] or "trojan-password"
    state["hysteria_password"] = state["hysteria_password"] or "hysteria-password"
    state["admin"] = {"username": "admin", "password_hash": crypto.hash_password("s3cretpass-2026")}
    config.save_state(state)
    return config.load_state()


def test_domain_failure_and_concurrent_apply_finish_without_lock_inversion(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_domain_failure_and_concurrent_apply_finish_without_lock_inversion。."""
    probing = threading.Event()
    ordinary_started = threading.Event()
    results = []
    monkeypatch.setattr(routes, "_APPLY_RUN_LOCK", threading.RLock())
    monkeypatch.setattr(services, "install_cert", lambda _: (True, "certificate", {"type": "letsencrypt"}))
    monkeypatch.setattr(services, "is_prod", lambda: True)

    def reapply(state: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401, ARG001
        """reapply。."""
        assert not config.lock_held_here(), "service operations must not hold the configuration lock"  # noqa: S101
        return [{"name": "apply", "ok": True, "detail": "ready"}]

    def probe(*args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """probe。."""
        assert not config.lock_held_here()  # noqa: S101
        probing.set()
        assert ordinary_started.wait(2)  # noqa: S101
        return False, "unreachable"

    monkeypatch.setattr(apply, "reapply", reapply)
    monkeypatch.setattr(services, "probe_public_panel", probe)

    def domain() -> Any:  # noqa: ANN401
        """domain。."""
        results.append(routes._domain_pipeline("new.example.com"))  # noqa: SLF001

    def ordinary() -> Any:  # noqa: ANN401
        """ordinary。."""
        assert probing.wait(2)  # noqa: S101
        ordinary_started.set()
        routes._run_apply_job("audit-no-job")  # noqa: SLF001

    workers = [threading.Thread(target=fn, daemon=True) for fn in (domain, ordinary)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(4)
    assert not any(worker.is_alive() for worker in workers)  # noqa: S101
    assert results and "已回滚" in results[0][1]  # noqa: PT018, S101
    assert config.load_state()["domain"] == "proxy.example.com"  # noqa: S101


def test_domain_does_not_claim_successful_rollback_on_rollback_failure(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_domain_does_not_claim_successful_rollback_on_rollback_failure。."""
    monkeypatch.setattr(services, "install_cert", lambda _: (True, "certificate", {"type": "letsencrypt"}))
    monkeypatch.setattr(apply, "reapply", lambda *a, **k: [{"name": "restart", "ok": False, "detail": "broken"}])  # noqa: ARG005
    steps, error = routes._domain_pipeline("new.example.com")  # noqa: SLF001
    assert "回滚未完成" in error  # noqa: S101
    assert "已回滚" not in error  # noqa: S101
    assert steps[-1]["ok"] is False  # noqa: S101


@pytest.mark.parametrize("online,covered,actual,expected", [  # noqa: PT006
    (False, "full", True, False), (True, "", True, False),
    (True, "none", True, False), (True, "lan_tcp", True, True),
    (True, "full", False, False), (True, "lan", True, True),
])
def test_device_connection_requires_fresh_coverage(online: Any, covered: Any, actual: Any, expected: Any) -> Any:  # noqa: ANN401
    """test_device_connection_requires_fresh_coverage。."""
    view = devices.device_view({"desired": True, "actual": actual,
                               "last_seen": 1000 if online else 1,
                               "control_seen": 1000 if online else 1,
                               "actual_at": 1000, "report_at": 1000,
                               "report": {"covered": covered}}, now=1010)
    assert view["connected"] is expected  # noqa: S101
    assert view["taking_over"] is expected  # noqa: S101


def test_device_control_owner_survives_matching_desired_value() -> Any:  # noqa: ANN401
    """test_device_control_owner_survives_matching_desired_value。."""
    view = devices.device_view({"desired": True, "actual": True,
                               "last_seen": 1000, "report": {"override": "on", "covered": "full"}}, now=1010)
    assert view["control"] == "local"  # noqa: S101


def test_job_journal_recovers_interrupted_task_without_credentials(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_job_journal_recovers_interrupted_task_without_credentials。."""
    cookie = client.cookies.get(routes.SESSION_COOKIE)
    request = Request({"type": "http", "headers": [(b"cookie", f"{routes.SESSION_COOKIE}={cookie}".encode())]})
    job_id, _ = routes._new_job(request, 7, "start")  # noqa: SLF001
    path = Path(config.paths()["data_dir"]) / "apply-jobs.json"
    contents = path.read_text()
    assert cookie not in contents  # noqa: S101
    assert os.stat(path).st_mode & 0o777 == 0o600  # noqa: PLR2004, PTH116, S101
    with routes._APPLY_JOBS_LOCK:  # noqa: SLF001
        routes._APPLY_JOBS.pop(job_id)  # noqa: SLF001
    response = client.get(f"/api/apply/job?id={job_id}")
    assert response.status_code == 200  # noqa: PLR2004, S101
    assert response.json()["state"] == "interrupted"  # noqa: S101
    assert "不会自动重复执行" in response.json()["error"]  # noqa: S101
    assert client.get("/api/dashboard").json()["recent_jobs"][0]["id"] == job_id  # noqa: S101


def test_expired_session_cannot_read_even_its_own_job(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_expired_session_cannot_read_even_its_own_job。."""
    cookie = client.cookies.get(routes.SESSION_COOKIE)
    request = Request({"type": "http", "headers": [(b"cookie", f"{routes.SESSION_COOKIE}={cookie}".encode())]})
    job_id, _ = routes._new_job(request, 1, "start")  # noqa: SLF001
    routes._finish_job(job_id, [], "")  # noqa: SLF001
    with config.locked():
        state = config.load_state()
        state["sessions"][cookie]["expires"] = 0
        config.save_state(state)
    assert client.get(f"/api/apply/job?id={job_id}").status_code == 401  # noqa: PLR2004, S101


def test_explicit_node_state_is_repeat_safe_and_rejects_stale_changes(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_explicit_node_state_is_repeat_safe_and_rejects_stale_changes。."""
    calls = []
    def landed(state: Any, request: Any, **kwargs) -> Any:  # noqa: ANN003, ANN401, ARG001
        """landed。."""
        calls.append(state["nodes"]["trojan"])
        config.save_state(state)
        return {"steps": []}
    monkeypatch.setattr(routes, "_landing_body", landed)
    initial = client.get("/api/dashboard").json()["configuration_revision"]
    assert client.post("/api/nodes/trojan/enabled", json={"enabled": False, "expected_revision": initial}).status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/nodes/trojan/enabled", json={"enabled": False}).status_code == 200  # noqa: PLR2004, S101
    assert client.post("/api/nodes/trojan/enabled", json={"enabled": False, "expected_revision": initial}).status_code == 200  # noqa: PLR2004, S101
    assert calls == [False]  # noqa: S101
    stale = client.post("/api/nodes/trojan/enabled", json={"enabled": True, "expected_revision": initial})
    assert stale.status_code == 409  # noqa: PLR2004, S101
    assert config.load_state()["nodes"]["trojan"] is False  # noqa: S101


@pytest.mark.parametrize("code,status,ok", [(401, "auth_required", None), (403, "restricted", False),  # noqa: PT006
                                          (404, "unknown", None), (405, "unknown", None),
                                          (429, "rate_limited", None), (503, "error", None)])
def test_endpoint_http_response_never_claims_service_unlock(monkeypatch: Any, code: Any, status: Any, ok: Any) -> Any:  # noqa: ANN401
    """test_endpoint_http_response_never_claims_service_unlock。."""
    def reject(*args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """reject。."""
        msg = "https://example.com"
        raise urllib.error.HTTPError(msg, code, "response", {}, None)
    monkeypatch.setattr(services.urllib.request, "urlopen", reject)
    result = services._endpoint_evidence("Test", "ai", "https://example.com", 1)  # noqa: SLF001
    assert result["http_status"] == code  # noqa: S101
    assert result["status"] == status  # noqa: S101
    assert result["ok"] is ok  # noqa: S101
    assert result["location"] == "server-direct"  # noqa: S101


def test_offline_endpoint_checks_are_unknown_not_fake_success(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_offline_endpoint_checks_are_unknown_not_fake_success。."""
    monkeypatch.setenv("ZP_PUBLIC_IP", "0")
    result = services.unlock_probe(force=True)
    assert result["simulated"] is True  # noqa: S101
    assert all(item["ok"] is None and item["status"] == "unknown" for item in result["items"])  # noqa: S101


def test_failed_apply_preserves_last_good_revision_and_files(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_failed_apply_preserves_last_good_revision_and_files。."""
    for name in ("ensure_reality_settings", "gen_xray", "gen_nginx", "gen_hysteria", "gen_wireguard", "restart_services", "verify_listeners"):
        monkeypatch.setattr(apply, name, lambda *a, **k: (True, "ready"))  # noqa: ARG005
    monkeypatch.setattr(apply, "ensure_cert_files", lambda *a, **k: (True, "ready"))  # noqa: ARG005
    before = config.load_state()
    assert not apply.failures(apply.reapply(before))  # noqa: S101
    before = config.load_state()
    good = Path(config.paths()["data_dir"]) / "runtime-last-good.json"
    original = good.read_bytes()
    assert os.stat(good).st_mode & 0o777 == 0o600  # noqa: PLR2004, PTH116, S101
    old_revision = before["runtime"]["applied_revision"]
    before["ports"]["reality"] = 12345
    config.save_state(before)
    monkeypatch.setattr(apply, "gen_xray", lambda *a, **k: (False, "invalid configuration"))  # noqa: ARG005
    assert apply.failures(apply.reapply(before))  # noqa: S101
    state = config.load_state()
    assert state["runtime"]["status"] == "failed"  # noqa: S101
    assert state["runtime"]["applied_revision"] == old_revision  # noqa: S101
    assert good.read_bytes() == original  # noqa: S101
    assert state["runtime"]["rollback_state"] == "unchanged"  # noqa: S101
    assert apply.subscription_state(state)["ports"]["reality"] != 12345  # noqa: PLR2004, S101
    assert config.configuration_revision(state) != old_revision  # noqa: S101


def test_configuration_revision_ignores_telemetry_but_tracks_desired(home: Any) -> Any:  # noqa: ANN401, ARG001
    """test_configuration_revision_ignores_telemetry_but_tracks_desired。."""
    state = config.load_state()
    original = config.configuration_revision(state)
    state.update(traffic={"total": 123}, updated_at=1234, runtime={"status": "failed"})
    state["sessions"]["irrelevant"] = {"expires": 1234}
    assert config.configuration_revision(state) == original  # noqa: S101
    state["nodes"]["trojan"] = not state["nodes"]["trojan"]
    assert config.configuration_revision(state) != original  # noqa: S101


def test_independent_credentials_render_and_revoke_without_panel_process(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_independent_credentials_render_and_revoke_without_panel_process。."""
    import subprocess  # noqa: PLC0415

    import yaml  # noqa: PLC0415

    from zeroproxy import device_credentials, hysteria_config, xray_config  # noqa: PLC0415
    with config.locked():
        state = config.load_state()
        pair = devices.create_pair_code(state)
        device, _, error = devices.register(state, {"code": pair["code"], "hostname": "test-router"})
        assert not error  # noqa: S101
        device_credentials.enable(device)
        credentials = dict(device["dataplane"])
        master = state["hysteria_password"]
        config.save_state(state)
    cfg = xray_config.build_xray_config(state)
    ordinary = [i for i in cfg["inbounds"] if i["tag"] in config.XRAY_NODE_IDS]
    assert ordinary  # noqa: S101
    for inbound in ordinary:
        key = "password" if inbound["protocol"] == "trojan" else "id"
        expected = credentials["trojan_password"] if key == "password" else credentials["uuid"]
        assert any(user.get(key) == expected for user in inbound["settings"]["clients"])  # noqa: S101
    isolated = device_credentials.subscription_state(state, device)
    assert isolated["uuid"] == credentials["uuid"] != state["uuid"]  # noqa: S101
    hysteria_config.write_hysteria_config(state)
    auth_config = yaml.safe_load(Path(config.paths()["hysteria_config"]).read_text())["auth"]
    assert auth_config["type"] == "command"  # noqa: S101
    auth_script = auth_config["command"]
    def authenticate(secret: Any) -> Any:  # noqa: ANN401
        """authenticate。."""
        return subprocess.run([auth_script, "127.0.0.1:1234", secret, "1"], capture_output=True, text=True, check=False)  # noqa: S603
    assert authenticate(master).stdout.strip() == "main"  # noqa: S101
    assert authenticate(credentials["hysteria_password"]).stdout.strip() == device["id"]  # noqa: S101
    invalid = authenticate("$(touch /tmp/never-execute-this)")
    assert invalid.returncode != 0 and not invalid.stdout  # noqa: PT018, S101
    devices.remove(state, device["id"])
    hysteria_config.write_hysteria_config(state)
    assert authenticate(credentials["hysteria_password"]).returncode != 0  # noqa: S101
    assert authenticate(master).returncode == 0  # noqa: S101
    cfg = xray_config.build_xray_config(state)
    assert credentials["uuid"] not in json.dumps(cfg)  # noqa: S101
    assert credentials["trojan_password"] not in json.dumps(cfg)  # noqa: S101


def test_runtime_restore_keeps_current_admin_and_devices(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_runtime_restore_keeps_current_admin_and_devices。."""
    from zeroproxy import device_credentials  # noqa: PLC0415
    initial = config.load_state()
    snapshot = {key: initial.get(key) for key in config.RUNTIME_FIELDS}
    snapshot["ports"]["reality"] = 12346
    config.atomic_write_json(str(Path(config.paths()["data_dir"]) / "runtime-last-good.json"), snapshot)
    with config.locked():
        state = config.load_state()
        pair = devices.create_pair_code(state)
        device, _, _ = devices.register(state, {"code": pair["code"], "hostname": "keep"})
        device_credentials.enable(device)
        config.save_state(state)
    seen = []
    monkeypatch.setattr(apply, "reapply", lambda state, **kwargs: seen.append(state) or [])  # noqa: ARG005
    response = client.post("/api/apply/rollback")
    assert response.status_code == 200 and response.json()["ok"]  # noqa: PLR2004, PT018, S101
    assert seen[0]["admin"] == initial["admin"]  # noqa: S101
    assert seen[0]["devices"]["items"][0]["id"] == device["id"]  # noqa: S101
    assert seen[0]["ports"]["reality"] == 12346  # noqa: PLR2004, S101


def test_restart_failure_restores_previous_files_but_keeps_failed_desired(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_restart_failure_restores_previous_files_but_keeps_failed_desired。."""
    for name in ("ensure_reality_settings", "gen_xray", "gen_nginx", "gen_hysteria", "gen_wireguard", "restart_services", "verify_listeners"):
        monkeypatch.setattr(apply, name, lambda *a, **k: (True, "ready"))  # noqa: ARG005
    monkeypatch.setattr(apply, "ensure_cert_files", lambda *a, **k: (True, "ready"))  # noqa: ARG005
    initial = config.load_state()
    assert not apply.failures(apply.reapply(initial))  # noqa: S101
    desired = config.load_state()
    desired["ports"]["reality"] = 12347
    config.save_state(desired)
    calls = []
    def restart(state: Any, *args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """restart。."""
        calls.append(state["ports"]["reality"])
        return (False, "new startup failed") if len(calls) == 1 else (True, "old configuration restored")
    monkeypatch.setattr(apply, "restart_services", restart)
    steps = apply.reapply(desired)
    assert apply.failures(steps)  # noqa: S101
    assert calls == [12347, initial["ports"]["reality"]]  # noqa: S101
    after = config.load_state()
    assert after["ports"]["reality"] == 12347  # noqa: PLR2004, S101
    assert after["runtime"]["rollback_state"] == "restored"  # noqa: S101
    assert apply.subscription_state(after)["ports"]["reality"] == initial["ports"]["reality"]  # noqa: S101
    token = after["subscription_token"]
    dash = client.get("/api/dashboard").json()
    reality = next(node for node in dash["nodes"] if node["id"] == "vless-reality")
    assert reality["port"] == initial["ports"]["reality"]  # noqa: S101
    assert f":{initial['ports']['reality']}" in (reality.get("share_link") or "")  # noqa: S101
    sub = client.get(f"/sub/{token}?format=clash")
    assert sub.status_code == 200  # noqa: PLR2004, S101
    assert "12347" not in sub.text  # noqa: S101


def test_failed_rollback_does_not_publish_unconfirmed_desired_subscription(client: Any) -> Any:  # noqa: ANN401
    """回滚失败时，订阅不能改发尚未确认在跑的期望端口。."""
    state = _seed_configured_panel()
    good_port = state["ports"]["reality"]
    token = state["subscription_token"]
    config.atomic_write_json(str(Path(config.paths()["data_dir"]) / "runtime-last-good.json"), state)
    state["ports"]["reality"] = 12345
    state["runtime"] = {"status": "failed", "rollback_state": "failed"}
    config.save_state(state)
    client.post("/api/login", json={"username": "admin", "password": "s3cretpass-2026"})
    served = apply.subscription_state(config.load_state())
    assert served["ports"]["reality"] == good_port  # noqa: S101
    sub = client.get(f"/sub/{token}?format=clash")
    assert sub.status_code == 200  # noqa: PLR2004, S101
    assert "12345" not in sub.text  # noqa: S101
    dash = client.get("/api/dashboard").json()
    reality = next(node for node in dash["nodes"] if node["id"] == "vless-reality")
    assert reality["port"] == good_port  # noqa: S101
    assert "12345" not in (reality.get("share_link") or "")  # noqa: S101


def test_device_credentials_api_waits_for_successful_application_and_retries(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_device_credentials_api_waits_for_successful_application_and_retries。."""
    import yaml  # noqa: PLC0415

    from zeroproxy import device_credentials  # noqa: PLC0415
    with config.locked():
        state = config.load_state()
        pair = devices.create_pair_code(state)
        device, secret, _ = devices.register(state, {"code": pair["code"], "hostname": "api-router"})
        config.save_state(state)
    original_gen = apply.gen_xray
    monkeypatch.setattr(apply, "gen_xray", lambda *a, **k: (False, "audit invalid candidate"))  # noqa: ARG005
    url = f"/api/devices/{device['id']}/credentials"
    failed = client.post(url)
    assert failed.status_code == 200  # noqa: PLR2004, S101
    assert any(not step["ok"] for step in failed.json()["steps"])  # noqa: S101
    sub = f"/c/sub/{device['id']}?k={secret}"
    assert client.get(sub).status_code == 503  # noqa: PLR2004, S101
    monkeypatch.setattr(apply, "gen_xray", original_gen)
    monkeypatch.setattr(apply, "ensure_reality_settings", lambda *a, **k: (True, "ready"))  # noqa: ARG005
    success = client.post(url)
    assert success.status_code == 200  # noqa: PLR2004, S101
    assert not apply.failures(success.json()["steps"])  # noqa: S101
    state = config.load_state()
    assert state["runtime"]["credentials_revision"] == device_credentials.revision(state)  # noqa: S101
    credentials = devices.find(state, device["id"])["dataplane"]
    response = client.get(sub)
    assert response.status_code == 200  # noqa: PLR2004, S101
    proxies = yaml.safe_load(response.text)["proxies"]
    assert any(proxy.get("uuid") == credentials["uuid"] for proxy in proxies)  # noqa: S101
    assert all(proxy.get("uuid") != state["uuid"] for proxy in proxies)  # noqa: S101
    performance = client.get(f"/c/perf/config?id={device['id']}&k={secret}")
    assert performance.status_code == 200  # noqa: PLR2004, S101
    assert credentials["uuid"] in performance.text and state["uuid"] not in performance.text  # noqa: PT018, S101
    removed = client.delete(f"/api/devices/{device['id']}")
    assert removed.status_code == 200 and not apply.failures(removed.json()["steps"])  # noqa: PLR2004, PT018, S101
    assert client.get(sub).status_code == 403  # noqa: PLR2004, S101
    assert credentials["uuid"] not in Path(config.paths()["xray_config"]).read_text()  # noqa: S101


def test_device_template_changes_revision_and_overrides_install_url(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_device_template_changes_revision_and_overrides_install_url。."""
    with config.locked():
        state = config.load_state()
        pair = devices.create_pair_code(state)
        device, secret, _ = devices.register(state, {"code": pair["code"], "hostname": "template-router"})
        config.save_state(state)
    previous = devices.config_rev(config.load_state())
    assert client.post(f"/api/devices/{device['id']}", json={"template": "global"}).status_code == 200  # noqa: PLR2004, S101
    assert devices.config_rev(config.load_state()) != previous  # noqa: S101
    response = client.get(f"/c/sub/{device['id']}?k={secret}&rules=smart")
    assert response.status_code == 200 and "分流模板: global" in response.text  # noqa: PLR2004, PT018, S101
    report = client.post("/c/report", json={"device": device["id"], "k": secret}).json()
    assert report["template"] == "global"  # noqa: S101
    performance = client.get(f"/c/perf/config?id={device['id']}&k={secret}&tpl=smart")
    assert performance.status_code == 200  # noqa: PLR2004, S101
    assert "global" in performance.text  # noqa: S101
