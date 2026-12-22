from pathlib import Path  # noqa: D100, I001

import pytest
import yaml

from zeroproxy import config, hysteria_config, services
from typing import Any


@pytest.mark.parametrize("mode", hysteria_config.BBR_PROFILES)
def test_bbr_settings_are_guarded_and_rollback_restores_generated_config(client: Any, configured: Any, mode: Any) -> Any:  # noqa: ANN401, ARG001
    """test_bbr_settings_are_guarded_and_rollback_restores_generated_config。."""
    conf = Path(config.paths()["hysteria_config"])
    original = conf.read_text()
    assert "congestion" not in yaml.safe_load(original)  # noqa: S101
    initial = client.get("/api/dashboard").json()
    response = client.post("/api/settings", json={"hysteria_congestion": mode})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    applied = response.json()
    assert applied["pending_change"]["state"] == "awaiting_confirmation"  # noqa: S101
    assert applied["hysteria_congestion"] == mode  # noqa: S101
    assert applied["configuration_revision"] != initial["configuration_revision"]  # noqa: S101
    assert applied["subscription_formats"] == initial["subscription_formats"]  # noqa: S101
    config_data = yaml.safe_load(conf.read_text())
    assert config_data["congestion"] == {"type": "bbr", "bbrProfile": mode}  # noqa: S101
    assert config_data["ignoreClientBandwidth"] is True  # noqa: S101
    rollback = client.post(f'/api/changes/{applied["pending_change"]["id"]}/rollback')
    assert rollback.status_code == 200, rollback.text  # noqa: PLR2004, S101
    assert rollback.json()["hysteria_congestion"] == "negotiated"  # noqa: S101
    assert conf.read_text() == original  # noqa: S101


@pytest.mark.parametrize("version", ["", "v2.7.9", "v2.8.0-beta.1"])
def test_unsupported_core_rejects_bbr_before_mutating_state(client: Any, configured: Any, monkeypatch: Any, version: Any) -> Any:  # noqa: ANN401, ARG001
    """test_unsupported_core_rejects_bbr_before_mutating_state。."""
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "service_version", lambda _: version)
    response = client.post("/api/settings", json={"hysteria_congestion": "standard"})
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert "2.8.0" in response.json()["error"]  # noqa: S101
    assert config.load_state()["hysteria_congestion"] == "negotiated"  # noqa: S101


def test_invalid_bbr_mode_is_rejected(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_invalid_bbr_mode_is_rejected。."""
    response = client.post("/api/settings", json={"hysteria_congestion": "invalid"})
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert config.load_state()["hysteria_congestion"] == "negotiated"  # noqa: S101


def test_legacy_state_keeps_client_bandwidth_negotiation() -> Any:  # noqa: ANN401
    """test_legacy_state_keeps_client_bandwidth_negotiation。."""
    assert config.state_from({})["hysteria_congestion"] == "negotiated"  # noqa: S101
    assert not hysteria_config.congestion_error("negotiated", "")  # noqa: S101
    assert not hysteria_config.congestion_error("standard", "v2.8.0")  # noqa: S101
    assert not hysteria_config.congestion_error("conservative", "v2.14.0")  # noqa: S101
