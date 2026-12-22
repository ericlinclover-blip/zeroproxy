"""Control-channel liveness and data-plane evidence expire independently.."""  # noqa: CPY001, INP001.
from zeroproxy import devices  # noqa: I001
from typing import Any


def test_subscription_cannot_renew_control_channel(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_subscription_cannot_renew_control_channel。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"actual": True, "actual_at": 850, "control_seen": 850,
              "last_seen": 850, "report": {"covered": "full"}, "report_at": 850}
    devices.touch({}, device, {"downloaded_rev": "new"}, heartbeat=False)
    assert device["last_seen"] == 1000  # noqa: PLR2004, S101
    assert device["control_seen"] == 850  # noqa: PLR2004, S101
    assert not devices.online(device)  # noqa: S101
    view = devices.device_view(device)
    assert view["connection_state"] == "offline"  # noqa: S101
    assert not view["connected"]  # noqa: S101
    assert not view["running"]  # noqa: S101


def test_heartbeat_without_evidence_cannot_revalidate_old_state(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_heartbeat_without_evidence_cannot_revalidate_old_state。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"desired": True, "actual": True, "actual_at": 850,
              "control_seen": 850, "report": {"covered": "full"}, "report_at": 850}
    devices.touch({}, device, {"version": "new"})
    view = devices.device_view(device)
    assert view["online"]  # noqa: S101
    assert view["connection_state"] == "stale"  # noqa: S101
    assert not view["running"]  # noqa: S101
    assert not view["connected"]  # noqa: S101


def test_recovery_requires_fresh_running_and_coverage_reports(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_recovery_requires_fresh_running_and_coverage_reports。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"desired": True, "control_seen": 800, "actual": False}
    devices.touch({}, device, {"actual": True, "report": {"covered": "full"}})
    view = devices.device_view(device)
    assert view["connection_state"] == "online"  # noqa: S101
    assert view["state_fresh"]  # noqa: S101
    assert view["connected"]  # noqa: S101
    assert devices.device_view(device, now=1091)["connected"] is False  # noqa: S101


def test_local_override_does_not_claim_panel_is_syncing(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_local_override_does_not_claim_panel_is_syncing。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"desired": True}
    devices.touch({}, device, {"actual": False, "report": {"override": "off", "covered": "none"}})
    view = devices.device_view(device)
    assert view["control"] == "local"  # noqa: S101
    assert not view["syncing"]  # noqa: S101


def test_new_registration_waits_for_first_heartbeat(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_new_registration_waits_for_first_heartbeat。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"last_seen": 1000, "control_seen": 0, "actual": False}
    view = devices.device_view(device)
    assert view["connection_state"] == "waiting"  # noqa: S101
    assert not view["online"]  # noqa: S101


def test_legacy_subscription_migrates_using_actual_evidence(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_legacy_subscription_migrates_using_actual_evidence。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"last_seen": 990, "actual_at": 800, "actual": True}
    devices.touch({}, device, {"downloaded_rev": "new"}, heartbeat=False)
    assert device["control_seen"] == 800  # noqa: PLR2004, S101
    assert not devices.online(device)  # noqa: S101


def test_subscription_endpoint_cannot_mask_lost_heartbeat(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_subscription_endpoint_cannot_mask_lost_heartbeat。."""
    from zeroproxy import config  # noqa: PLC0415
    code = client.post("/api/devices/pair", json={}).json()["code"]
    paired = client.post("/c/pair", json={"code": code}).json()
    now = devices._now()  # noqa: SLF001
    with config.locked():
        state = config.load_state()
        device = devices.find(state, paired["id"])
        device.update(control_seen=now - 100, actual_at=now - 100,
                      actual=True, report={"covered": "full"}, report_at=now - 100)
        config.save_state(state)
    response = client.get(f"/c/sub/{paired['id']}", headers={"Authorization": f"Bearer {paired['secret']}"})
    assert response.status_code == 200  # noqa: PLR2004, S101
    item = client.get("/api/devices").json()["devices"]["items"][0]
    assert not item["online"]  # noqa: S101
    assert not item["connected"]  # noqa: S101


def test_fresh_stop_does_not_require_old_coverage_evidence(monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_fresh_stop_does_not_require_old_coverage_evidence。."""
    monkeypatch.setattr(devices, "_now", lambda: 1000)
    device = {"desired": False, "control_seen": 800, "actual": True,
              "report_at": 800, "report": {"covered": "full"}}
    devices.touch({}, device, {"actual": False})
    view = devices.device_view(device)
    assert view["state_fresh"]  # noqa: S101
    assert view["connection_state"] == "online"  # noqa: S101
    assert not view["running"]  # noqa: S101
    assert not view["taking_over"]  # noqa: S101


def test_legacy_download_records_the_revision_served_after_rollback(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_legacy_download_records_the_revision_served_after_rollback。."""
    from pathlib import Path  # noqa: PLC0415

    from zeroproxy import config  # noqa: PLC0415

    code = client.post("/api/devices/pair", json={}).json()["code"]
    paired = client.post("/c/pair", json={"code": code}).json()
    url = f"/c/sub/{paired['id']}"
    auth = {"Authorization": f"Bearer {paired['secret']}"}
    original = client.get(url, headers=auth)
    assert original.status_code == 200  # noqa: PLR2004, S101
    with config.locked():
        state = config.load_state()
        served_revision = devices.config_rev(state)
        good = {key: state[key] for key in config.RUNTIME_FIELDS}
        config.atomic_write_json(str(Path(config.paths()["data_dir"]) / "runtime-last-good.json"), good)
        state["domain"] = "new.example.com"
        state["runtime"].update(status="failed", rollback_state="restored")
        desired_revision = devices.config_rev(state)
        assert desired_revision != served_revision  # noqa: S101
        devices.find(state, paired["id"])["downloaded_rev"] = ""
        config.save_state(state)
    legacy = client.get(url, headers=auth)
    assert legacy.status_code == 200  # noqa: PLR2004, S101
    assert legacy.content == original.content  # noqa: S101
    assert devices.find(config.load_state(), paired["id"])["downloaded_rev"] == served_revision  # noqa: S101
    assert client.get(url, headers=auth, params={"expected_rev": desired_revision}).status_code == 503  # noqa: PLR2004, S101
