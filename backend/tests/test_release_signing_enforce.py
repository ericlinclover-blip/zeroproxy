"""Wave B: Ed25519 强制验签回归测试。.

覆盖全部 5 项验收场景:
1. 合法签名通过 (含实发 v5.6.0 清单交叉验签 + 桌面资产放行并缓存清单);
2. 篡改资产拒绝 (fail-closed, 删除临时文件并人话报错);
3. 清单缺失拒绝 (fail-closed);
4. 未知公钥拒绝 (key_id 不在 TRUSTED_KEYS);
5. 逃生开关降级可用 (本地配置 / API 切换 shadow 放行, 开关变更写审计日志)。
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import TYPE_CHECKING, Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typing_extensions import Self

from zeroproxy import config, release_signing, update

if TYPE_CHECKING:
    from pathlib import Path


def _ephemeral_key(key_id: str = "test-enforce") -> tuple[Ed25519PrivateKey, dict[str, dict]]:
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
    key_id: str = "test-enforce",
    version: str = "5.6.0",
) -> dict:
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


def _fake_dmg() -> bytes:
    return (b"\x00" * 2048) + b"koly" + (b"\x00" * 508)


class _FakeResp:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, _size: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_default_signing_mode_is_enforce(home: Path) -> None:  # noqa: ARG001
    """默认配置与损坏/缺失配置一律 fail-closed 为 enforce。."""
    assert release_signing.effective_mode() == "enforce"  # noqa: S101
    assert release_signing.effective_mode({}) == "enforce"  # noqa: S101
    assert release_signing.effective_mode({"release_signing": {"mode": "invalid"}}) == "enforce"  # noqa: S101
    assert release_signing.effective_mode({"release_signing": {"mode": "shadow"}}) == "shadow"  # noqa: S101


def test_real_v560_manifest_verifies_against_builtin_key() -> None:
    """实发 v5.6.0 公开签名清单用内置 zp-release-2026-01 公钥验签通过。."""
    manifest = {
        "version": "5.6.0",
        "tag": "v5.6.0",
        "issued_at": 1798366835,
        "key_id": "zp-release-2026-01",
        "assets": {
            "SHA256SUMS": {
                "sha256": "771d0ddb465e8fb3d6e12759f793b0277a434114e1f46691ad126d4be05903a5",
                "size": 13343,
            },
            "ZeroProxy-macOS-arm64.dmg": {
                "sha256": "646c4374115ae69dd2ee331a31dfa6c192fa79a4d2d9c5262073370a90869123",
                "size": 33787472,
            },
            "ZeroProxy-macOS-arm64.zip": {
                "sha256": "6734dd8cd0f2205dfb8e8020f38a29166613122a1a7bb1f3b2fae9d01990868c",
                "size": 29540611,
            },
            "ZeroProxy-windows-x64.exe": {
                "sha256": "758ab348313e4ab9883d032ecc05044c5018bf75dc5ec8cb006ff6c854fa760c",
                "size": 24109552,
            },
            "zpcore-amd64-1.4.4.gz": {
                "sha256": "9fa72b9ce5ae7ca6ce77050a6046b5a3b5b1a0d2cdc0a107cf3a2cac35e87c29",
                "size": 3225593,
            },
            "zpcore-arm64-1.4.4.gz": {
                "sha256": "170bbef5a84aa8a1092a40ff24065301580f0ab3094691790db5580e0e876c04",
                "size": 2902735,
            },
            "zpcore-armv6-1.4.4.gz": {
                "sha256": "0009e123c64a0a726d444aaa9662c7d53638baa48cf9426ecccb2d47e3fa6cb3",
                "size": 3121080,
            },
            "zpcore-armv7-1.4.4.gz": {
                "sha256": "16397297e5da4923f26b747901f9d05ca4d2a4869352d830e9967442adbf6d37",
                "size": 3113279,
            },
            "zpcore-mips-1.4.4.gz": {
                "sha256": "54a3deed2bc151c152d49dc3dfb80ca4ef5bc37c7f273d31d8b7480b39f4822d",
                "size": 3040218,
            },
            "zpcore-mipsle-1.4.4.gz": {
                "sha256": "41dcb4c3d4e34d8df15fabc7a337047170d58f73b77c0b7a62f23ab8bd76138f",
                "size": 3020051,
            },
        },
        "signature": "abaARgXPMMf2jGUze3TNepBmWJcKE/h89DCDUV1yGaHyx9CFGNYJHmYtAsybL/i2iFosEQuitEPifcu4AL3fBw==",
    }
    ok, code, _msg = release_signing.verify_manifest_detailed(manifest, now=1798367000)
    assert ok is True  # noqa: S101
    assert code == "ok"  # noqa: S101


def test_enforce_verify_release_asset_four_outcomes(
    home: Path, tmp_path: Path, monkeypatch: Any,  # noqa: ARG001, ANN401
) -> None:
    """verify_release_asset 覆盖: 合法通过 / 篡改资产拒绝 / 清单缺失拒绝 / 未知公钥拒绝 / 逃生降级可用。."""
    private, trusted = _ephemeral_key("k1")
    good_bytes = _fake_dmg()
    asset_file = tmp_path / "ZeroProxy-macOS-amd64.dmg"
    asset_file.write_bytes(good_bytes)
    manifest = _sign_manifest(private, {"ZeroProxy-macOS-amd64.dmg": good_bytes}, key_id="k1")
    url = "https://example.invalid/releases/download/v5.6.0/ZeroProxy-macOS-amd64.dmg"

    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    monkeypatch.setattr(
        update.urllib.request, "urlopen", lambda *_a, **_k: _FakeResp(json.dumps(manifest).encode()),
    )

    # 1) 合法签名通过
    ok, _msg, returned = update.verify_release_asset(url, "ZeroProxy-macOS-amd64.dmg", asset_file)
    assert ok is True  # noqa: S101
    assert returned == manifest  # noqa: S101

    # 2) 篡改资产拒绝
    tampered_file = tmp_path / "tampered.dmg"
    tampered_file.write_bytes(good_bytes + b"X")
    ok, msg, returned = update.verify_release_asset(url, "ZeroProxy-macOS-amd64.dmg", tampered_file)
    assert ok is False  # noqa: S101
    assert "篡改" in msg or "不一致" in msg  # noqa: S101
    assert returned is None  # noqa: S101

    # 3) 未知公钥拒绝
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", {})
    ok, msg, _ = update.verify_release_asset(url, "ZeroProxy-macOS-amd64.dmg", asset_file)
    assert ok is False  # noqa: S101
    assert "TRUSTED_KEYS" in msg  # noqa: S101

    # 4) 清单缺失拒绝
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)

    def _missing(*_a: object, **_k: object) -> Any:  # noqa: ANN401
        err_msg = "404"
        raise OSError(err_msg)

    monkeypatch.setattr(update.urllib.request, "urlopen", _missing)
    ok, msg, _ = update.verify_release_asset(url, "ZeroProxy-macOS-amd64.dmg", asset_file)
    assert ok is False  # noqa: S101
    assert "缺失" in msg  # noqa: S101

    # 5) 逃生开关 shadow 降级放行
    ok, msg, _ = update.verify_release_asset(
        url, "ZeroProxy-macOS-amd64.dmg", asset_file, mode="shadow",
    )
    assert ok is True  # noqa: S101
    assert "影子模式" in msg  # noqa: S101


def test_mac_archive_enforce_blocks_tampered_and_caches_valid_manifest(
    home: Path, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """强制模式下: 篡改安装包被拒且不落缓存; 合法签名放行并缓存 manifest 供客户端拉取。."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    private, trusted = _ephemeral_key("k-mac")
    good_bytes = _fake_dmg()
    manifest = _sign_manifest(
        private,
        {"ZeroProxy-macOS-amd64.dmg": good_bytes},
        key_id="k-mac",
        version=update.current_version(),
    )

    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    monkeypatch.setattr(
        update.urllib.request, "urlopen", lambda *_a, **_k: _FakeResp(json.dumps(manifest).encode()),
    )

    # 篡改下载内容 → 强制拒收且缓存文件被删
    def _bad_dl(_url: str, dest: Path, _fmt: str) -> bool:
        dest.write_bytes(b"\x01" * 2048 + b"koly" + b"\x00" * 508)
        return True

    monkeypatch.setattr(clients_route, "_download_archive_to", _bad_dl)
    assert clients_route._resolve_mac_app_archive("amd64", "dmg") is None  # noqa: SLF001, S101
    cached = home / "data" / "mac-app" / f"ZeroProxy-macOS-amd64-v{update.current_version()}.dmg"
    assert not cached.exists()  # noqa: S101

    # 合法内容 → 放行且缓存 manifest-vX.Y.Z.json
    def _good_dl(_url: str, dest: Path, _fmt: str) -> bool:
        dest.write_bytes(good_bytes)
        return True

    monkeypatch.setattr(clients_route, "_download_archive_to", _good_dl)
    got = clients_route._resolve_mac_app_archive("amd64", "dmg")  # noqa: SLF001
    assert got == cached  # noqa: S101
    assert (home / "data" / "mac-app" / f"manifest-v{update.current_version()}.json").is_file()  # noqa: S101


def test_signing_mode_api_escape_hatch_audits_changes(
    client: Any, configured: Any, home: Path,  # noqa: ANN401, ARG001
) -> None:
    """POST /api/update/signing-mode 切换模式写入审计日志, GET /api/update 如实回显。."""
    assert client.post("/api/update/signing-mode", json={"mode": "bogus"}).status_code == 400  # noqa: PLR2004, S101

    r1 = client.post("/api/update/signing-mode", json={"mode": "shadow"})
    assert r1.status_code == 200  # noqa: PLR2004, S101
    assert r1.json()["mode"] == "shadow"  # noqa: S101
    assert release_signing.effective_mode(config.load_state()) == "shadow"  # noqa: S101

    state = config.load_state()
    actions = [e["action"] for e in state.get("audit", [])]
    assert "release_signing_mode" in actions  # noqa: S101

    r2 = client.post("/api/update/signing-mode", json={"mode": "enforce"})
    assert r2.status_code == 200  # noqa: PLR2004, S101
    assert r2.json()["mode"] == "enforce"  # noqa: S101
    assert release_signing.effective_mode(config.load_state()) == "enforce"  # noqa: S101


def test_release_signing_cli_verify_file_and_mode(tmp_path: Path) -> None:
    """upgrade.sh 依赖的 python3 -m zeroproxy.release_signing CLI 契约覆盖。."""
    private, trusted = _ephemeral_key("cli-key")
    sums = tmp_path / "SHA256SUMS"
    sums.write_bytes(b"deadbeef  backend/zeroproxy/main.py\n")
    manifest = _sign_manifest(private, {"SHA256SUMS": sums.read_bytes()}, key_id="cli-key")

    mpath = tmp_path / "manifest.json"
    tpath = tmp_path / "trusted.json"
    mpath.write_text(json.dumps(manifest), encoding="utf-8")
    tpath.write_text(json.dumps(trusted), encoding="utf-8")

    # 合法签名返回 0
    rc = release_signing._cli([  # noqa: SLF001
        "verify-file",
        "--manifest", str(mpath),
        "--asset-name", "SHA256SUMS",
        "--asset-file", str(sums),
        "--trusted-json", str(tpath),
    ])
    assert rc == 0  # noqa: S101

    # 篡改 SHA256SUMS 返回非 0
    sums.write_bytes(b"tampered\n")
    rc_bad = release_signing._cli([  # noqa: SLF001
        "verify-file",
        "--manifest", str(mpath),
        "--asset-name", "SHA256SUMS",
        "--asset-file", str(sums),
        "--trusted-json", str(tpath),
    ])
    assert rc_bad != 0  # noqa: S101

    # 清单缺失返回非 0
    rc_miss = release_signing._cli([  # noqa: SLF001
        "verify-file",
        "--manifest", str(tmp_path / "missing.json"),
        "--asset-name", "SHA256SUMS",
        "--asset-file", str(sums),
        "--trusted-json", str(tpath),
    ])
    assert rc_miss != 0  # noqa: S101
