# ruff: noqa: D103, D415, SLF001, ARG001, S101
"""Mac 客户端自更新回退与服务端缓存投毒修复回归测试。

覆盖:
1. 候选下载地址严格绑定 v{__version__} Tag, 严禁回退 /releases/latest/download/;
2. Ed25519 清单验签强制校验 manifest.version == expected_version (旧版清单报 version_mismatch);
3. 被旧版 ZIP (Info.plist=1.3.15) 或旧版 manifest 投毒的本地缓存会自动清理自愈, 绝不放行;
4. 资产或签名清单未就绪时, /c/report 不下发 mac_app 且 /c/mac/app/latest 返回 ready=False, version="";
5. 资产版本匹配 + 签名清单就绪后, 心跳与 /latest 正常就绪且 /download 正常分发;
6. 启动预热覆盖 Mac arm64 自更新 ZIP。
"""
from __future__ import annotations

import base64
import hashlib
import json
import plistlib
import time
import zipfile
from typing import TYPE_CHECKING, Any

from conftest import PASSWORD, USERNAME
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typing_extensions import Self

from zeroproxy import __mac_app_version__, __version__, release_signing, update
from zeroproxy.routes import clients as clients_route

if TYPE_CHECKING:
    from pathlib import Path


def _ephemeral_key(key_id: str = "test-self-update") -> tuple[Ed25519PrivateKey, dict[str, dict]]:
    private = Ed25519PrivateKey.generate()
    pub_b64 = base64.b64encode(
        private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw),
    ).decode()
    trusted = {
        key_id: {
            "public_key_b64": pub_b64,
            "valid_from": 0,
            "valid_until": None,
            "revoked": False,
        },
    }
    return private, trusted


def _sign_manifest(
    private: Ed25519PrivateKey,
    assets: dict[str, bytes],
    *,
    version: str,
    key_id: str = "test-self-update",
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "version": version,
        "tag": f"v{version}",
        "issued_at": int(time.time()),
        "key_id": key_id,
        "assets": {
            name: {"sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}
            for name, blob in assets.items()
        },
    }
    manifest["signature"] = base64.b64encode(
        private.sign(release_signing.canonical_bytes(manifest)),
    ).decode()
    return manifest


def _make_mac_zip(path: Path, app_version: str, bundle_id: str = "ai.inco.zeroproxy") -> bytes:
    """构造带合法 Info.plist 且大于 _MIN_ARCHIVE_BYTES 的测试 Mac ZIP。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    plist_bytes = plistlib.dumps(
        {
            "CFBundleIdentifier": bundle_id,
            "CFBundleShortVersionString": app_version,
            "CFBundleVersion": app_version,
        },
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("ZeroProxy.app/Contents/Info.plist", plist_bytes)
        zf.writestr("ZeroProxy.app/Contents/MacOS/ZeroProxy", b"0" * 2048)
    return path.read_bytes()


class _FakeResp:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, _size: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _pair_mac(client: Any) -> dict[str, Any]:  # noqa: ANN401
    res = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 200, res.text  # noqa: PLR2004
    pair = client.post("/api/devices/pair", json={"label": "Mac"}).json()
    reg = client.post(
        "/c/pair",
        json={
            "code": pair["code"],
            "kind": "desktop",
            "hostname": "MacBook",
            "arch": "arm64",
            "os": "macOS 15",
            "version": "1.3.15",
        },
    ).json()
    assert reg.get("secret"), reg
    return reg


def test_candidate_urls_never_use_releases_latest(monkeypatch: Any) -> None:  # noqa: ANN401
    monkeypatch.delenv("ZP_MAC_APP_URL", raising=False)
    monkeypatch.delenv("ZP_WINDOWS_APP_URL", raising=False)
    mac_urls = clients_route._mac_app_candidate_urls("ZeroProxy-macOS-arm64.zip")
    win_urls = clients_route._windows_app_candidate_urls()
    assert mac_urls
    assert win_urls
    for url in mac_urls + win_urls:
        assert "/latest/" not in url, f"禁止使用 /releases/latest/ 回退: {url}"
        assert f"/releases/download/v{__version__}/" in url


def test_manifest_version_mismatch_is_rejected(tmp_path: Path) -> None:
    private, trusted = _ephemeral_key()
    blob = b"sample-release-asset"
    old_manifest = _sign_manifest(private, {"SHA256SUMS": blob}, version="5.6.0")

    ok_same, code_same, _ = release_signing.verify_manifest_detailed(
        old_manifest, trusted=trusted, expected_version="5.6.0",
    )
    assert ok_same is True
    assert code_same == "ok"

    ok_diff, code_diff, msg_diff = release_signing.verify_manifest_detailed(
        old_manifest, trusted=trusted, expected_version="5.6.1",
    )
    assert ok_diff is False
    assert code_diff == "version_mismatch"
    assert "5.6.0" in msg_diff
    assert "5.6.1" in msg_diff

    # CLI --expected-version 同样拦截旧版本清单
    asset_file = tmp_path / "SHA256SUMS"
    asset_file.write_bytes(blob)
    mpath = tmp_path / "manifest.json"
    tpath = tmp_path / "trusted.json"
    mpath.write_text(json.dumps(old_manifest), encoding="utf-8")
    tpath.write_text(json.dumps(trusted), encoding="utf-8")
    rc_bad = release_signing._cli([
        "verify-file",
        "--manifest", str(mpath),
        "--asset-name", "SHA256SUMS",
        "--asset-file", str(asset_file),
        "--trusted-json", str(tpath),
        "--expected-version", "5.6.1",
    ])
    assert rc_bad != 0


def test_poisoned_mac_zip_and_old_manifest_self_heal(
    home: Path, tmp_path: Path, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """被旧版 1.3.15 ZIP 与旧版 5.6.0 manifest 污染的缓存必须自动清理并拒绝下发。"""
    private, trusted = _ephemeral_key()
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    # 隔离本地开发机可能存在的 macos/dist 构建产物
    monkeypatch.setattr(clients_route, "__file__", str(tmp_path / "a" / "b" / "c" / "clients.py"))

    cache_dir = home / "data" / "mac-app"
    poisoned_zip = cache_dir / f"ZeroProxy-macOS-arm64-v{__version__}.zip"
    old_bytes = _make_mac_zip(poisoned_zip, app_version="1.3.0")
    old_manifest = _sign_manifest(
        private, {"ZeroProxy-macOS-arm64.zip": old_bytes}, version="5.0.0",
    )
    poisoned_manifest = cache_dir / f"manifest-v{__version__}.json"
    poisoned_manifest.write_text(json.dumps(old_manifest), encoding="utf-8")

    # 1) 读取缓存时自动识别旧版本 ZIP 与旧版本 manifest 并清理
    assert clients_route._existing_mac_app_archive("arm64", "zip") is None
    assert not poisoned_zip.exists()
    assert clients_route._load_cached_manifest("mac-app") is None
    assert not poisoned_manifest.exists()

    # 2) 重新下载时若上游吐回旧版 ZIP (包内 1.3.0 != __mac_app_version__), 同样拒收删文件
    good_manifest = _sign_manifest(
        private, {"ZeroProxy-macOS-arm64.zip": old_bytes}, version=__version__,
    )
    monkeypatch.setattr(
        update.urllib.request, "urlopen",
        lambda *_a, **_k: _FakeResp(json.dumps(good_manifest).encode()),
    )

    def _dl_old(_url: str, dest: Path, _fmt: str) -> bool:
        dest.write_bytes(old_bytes)
        return True

    monkeypatch.setattr(clients_route, "_download_archive_to", _dl_old)
    assert clients_route._resolve_mac_app_archive("arm64", "zip") is None
    assert not poisoned_zip.exists()


def test_unready_asset_or_manifest_suppresses_update_prompt_until_ready(
    client: Any, configured: Any, home: Path, tmp_path: Path, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """资产或签名清单未就绪时不提示更新; 两者齐全且版本一致后才广播并分发。"""
    monkeypatch.setenv("ZP_DESKTOP_PREWARM", "0")
    monkeypatch.setattr(clients_route, "__file__", str(tmp_path / "a" / "b" / "c" / "clients.py"))
    private, trusted = _ephemeral_key()
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)

    reg = _pair_mac(client)
    headers = {"Authorization": f"Bearer {reg['secret']}"}

    # 阶段 1: 既无 ZIP 也无 manifest → 心跳不带 mac_app, /latest 返回 ready=False, version=""
    hb1 = client.post("/c/report", headers=headers, json={"device": reg["id"], "actual": False, "version": "1.3.15"})
    assert hb1.status_code == 200  # noqa: PLR2004
    assert "mac_app" not in hb1.json()
    latest1 = client.get(f"/c/mac/app/latest?device={reg['id']}&arch=arm64", headers=headers).json()
    assert latest1["ready"] is False
    assert latest1["version"] == ""
    assert latest1["reason"]

    # 阶段 2: 有正确版本 ZIP 但缺少 manifest (enforce 模式) → 仍不提示更新
    cache_dir = home / "data" / "mac-app"
    good_zip = cache_dir / f"ZeroProxy-macOS-arm64-v{__version__}.zip"
    good_bytes = _make_mac_zip(good_zip, app_version=__mac_app_version__)
    hb2 = client.post("/c/report", headers=headers, json={"device": reg["id"], "actual": False, "version": "1.3.15"})
    assert "mac_app" not in hb2.json()
    latest2 = client.get(f"/c/mac/app/latest?device={reg['id']}&arch=arm64", headers=headers).json()
    assert latest2["ready"] is False
    assert latest2["version"] == ""

    # 阶段 3: 写入版本匹配且签名有效的 manifest → 立刻就绪, 心跳与 /latest 均下发新版本
    manifest = _sign_manifest(
        private, {"ZeroProxy-macOS-arm64.zip": good_bytes}, version=__version__,
    )
    (cache_dir / f"manifest-v{__version__}.json").write_text(json.dumps(manifest), encoding="utf-8")

    hb3 = client.post("/c/report", headers=headers, json={"device": reg["id"], "actual": False, "version": "1.3.15"})
    assert hb3.status_code == 200  # noqa: PLR2004
    assert hb3.json()["mac_app"]["ready"] is True
    assert hb3.json()["mac_app"]["version"] == __mac_app_version__
    assert hb3.json()["mac_app"]["sha256"] == hashlib.sha256(good_bytes).hexdigest()

    latest3 = client.get(f"/c/mac/app/latest?device={reg['id']}&arch=arm64", headers=headers).json()
    assert latest3["ready"] is True
    assert latest3["version"] == __mac_app_version__
    assert latest3["manifest"]["version"] == __version__

    dl = client.get(f"/c/mac/app/download?device={reg['id']}&arch=arm64", headers=headers)
    assert dl.status_code == 200  # noqa: PLR2004
    assert dl.content == good_bytes


def test_prewarm_includes_mac_arm64_zip(monkeypatch: Any) -> None:  # noqa: ANN401
    monkeypatch.setenv("ZP_DESKTOP_PREWARM", "1")
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(clients_route, "_resolve_windows_app_archive", tmp_dummy_path)
    monkeypatch.setattr(
        clients_route,
        "_resolve_mac_app_archive",
        lambda arch, fmt="dmg": seen.append((arch, fmt)) or tmp_dummy_path(),
    )
    clients_route._warm_desktop_archives()
    assert ("arm64", "zip") in seen


def tmp_dummy_path() -> Any:  # noqa: ANN401
    return object()
