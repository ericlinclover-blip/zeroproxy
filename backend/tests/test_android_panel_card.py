"""Native Android panel card and pairing QR regression checks."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import PASSWORD, USERNAME


APP = Path(__file__).resolve().parents[1] / "static" / "app"


def test_native_android_card_keeps_third_party_entry_and_exposes_download_metadata() -> None:
    src = (APP / "views" / "clients.js").read_text(encoding="utf-8")
    assert "function androidNativeCard" in src  # noqa: S101
    assert 'id="android-native-card"' in src  # noqa: S101
    assert "/api/android-app/download?prepare=1" in src  # noqa: S101
    assert 'id="btn-android-download"' in src  # noqa: S101
    assert 'id="btn-android-pair"' in src  # noqa: S101
    assert "androidPairInfo" in src  # noqa: S101
    assert "Android · sing-box" in src  # noqa: S101
    assert "ZeroProxy for Android" in src  # noqa: S101
    assert "SHA-256" in src  # noqa: S101


def test_pairing_qr_endpoint_uses_one_time_pair_code(
    client: Any, configured: Any,
) -> None:  # noqa: ANN401, ARG001
    login = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert login.status_code == 200, login.text  # noqa: PLR2004, S101
    pair = client.post("/api/devices/pair", json={"label": "Android"}).json()
    response = client.get(f"/api/devices/pair/{pair['code']}/qr?img=svg")
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    assert "image/svg+xml" in response.headers.get("content-type", "")  # noqa: S101
    assert "<svg" in response.text  # noqa: S101
