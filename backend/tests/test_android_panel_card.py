"""Native Android panel card and pairing QR regression checks."""
from __future__ import annotations

import json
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


def test_android_unpublished_status_has_english_translation() -> None:
    routes = Path(__file__).resolve().parents[1] / "zeroproxy" / "routes" / "clients.py"
    message = "Android 客户端安装包暂未发布到服务器，请先生成并发布 APK。"
    assert message in routes.read_text(encoding="utf-8")  # noqa: S101

    src = (APP / "lib" / "i18n-dict.js").read_text(encoding="utf-8")
    blob = src.split("export const DICT = Object.freeze(", 1)[1].split("\n});", 1)[0]
    blob = "\n".join(
        line for line in blob.splitlines() if not line.lstrip().startswith("//")
    )
    dictionary = json.loads(blob.strip().rstrip(",") + "}")
    assert dictionary.get(message) == (  # noqa: S101
        "The Android installer has not been published on the server; "
        "generate and publish an APK first."
    )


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
