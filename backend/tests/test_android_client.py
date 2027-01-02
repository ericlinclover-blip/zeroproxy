"""Native Android APK distribution and device update endpoints."""
from __future__ import annotations

import hashlib
from pathlib import Path  # noqa: TC003
from typing import Any

from conftest import PASSWORD, USERNAME


def _login(client: Any) -> None:  # noqa: ANN401
    response = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101


def _pair_phone(client: Any) -> dict[str, Any]:  # noqa: ANN401
    _login(client)
    pair = client.post("/api/devices/pair", json={"label": "Android phone"}).json()
    registered = client.post(
        "/c/pair",
        json={
            "code": pair["code"],
            "kind": "phone",
            "hostname": "Android-phone",
            "arch": "arm64",
            "os": "Android",
            "version": "0.1.0",
        },
    )
    assert registered.status_code == 200, registered.text  # noqa: PLR2004, S101
    return registered.json()


def test_android_panel_download_requires_auth_and_returns_metadata(
    client: Any, configured: Any, tmp_path: Path, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """The panel Android download endpoint requires login and returns verified metadata."""
    from zeroproxy import __android_app_version__  # noqa: PLC0415
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    client.post("/api/logout")
    assert client.get("/api/android-app/download").status_code == 401  # noqa: PLR2004, S101

    _login(client)
    apk = tmp_path / "ZeroProxy-android-arm64.apk"
    apk.write_bytes(b"PK\x03\x04" + b"0" * 2048)
    monkeypatch.setattr(clients_route, "_resolve_android_app_archive", lambda: apk)

    metadata = client.get("/api/android-app/download?prepare=1")
    assert metadata.status_code == 200, metadata.text  # noqa: PLR2004, S101
    body = metadata.json()
    assert body["ready"] is True  # noqa: S101
    assert body["version"] == __android_app_version__  # noqa: S101
    assert body["filename"] == clients_route._ANDROID_APP_NAME  # noqa: S101, SLF001
    assert body["size"] == apk.stat().st_size  # noqa: S101
    assert body["sha256"] == hashlib.sha256(apk.read_bytes()).hexdigest()  # noqa: S101

    download = client.get("/api/android-app/download")
    assert download.status_code == 200, download.text  # noqa: PLR2004, S101
    assert download.content.startswith(b"PK\x03\x04")  # noqa: S101
    assert "application/vnd.android.package-archive" in download.headers.get("content-type", "")  # noqa: S101


def test_android_device_update_endpoints_enforce_secret(
    client: Any, configured: Any, tmp_path: Path, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """Device Android update endpoints enforce bearer-secret authorization."""
    from zeroproxy import __android_app_version__  # noqa: PLC0415
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    device = _pair_phone(client)
    apk = tmp_path / "ZeroProxy-android-arm64.apk"
    apk.write_bytes(b"PK\x03\x04" + b"0" * 2048)
    monkeypatch.setattr(
        clients_route, "_desktop_update_ready", lambda *_args, **_kwargs: (True, apk, None, ""),
    )
    monkeypatch.setattr(clients_route, "_resolve_android_app_archive", lambda: apk)
    headers = {"Authorization": f"Bearer {device['secret']}"}

    latest = client.get(f"/c/android/app/latest?device={device['id']}", headers=headers)
    assert latest.status_code == 200, latest.text  # noqa: PLR2004, S101
    body = latest.json()
    assert body["ready"] is True  # noqa: S101
    assert body["version"] == __android_app_version__  # noqa: S101
    assert body["target_version"] == __android_app_version__  # noqa: S101
    assert body["asset_name"] == clients_route._ANDROID_APP_NAME  # noqa: S101, SLF001
    assert body["download_path"] == "/c/android/app/download"  # noqa: S101

    download = client.get(f"/c/android/app/download?device={device['id']}", headers=headers)
    assert download.status_code == 200, download.text  # noqa: PLR2004, S101
    assert download.content.startswith(b"PK\x03\x04")  # noqa: S101
    assert client.get(  # noqa: S101
        f"/c/android/app/latest?device={device['id']}", headers={"Authorization": "Bearer wrong"},
    ).status_code == 403  # noqa: PLR2004
    assert client.get(  # noqa: S101
        f"/c/android/app/download?device={device['id']}", headers={"Authorization": "Bearer wrong"},
    ).status_code == 403  # noqa: PLR2004
