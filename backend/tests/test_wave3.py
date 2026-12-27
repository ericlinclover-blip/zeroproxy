"""Wave 3 回归: PERF-2 快路径 / PERF-6 生产轮数钉死 / Ed25519 签名清单."""
from __future__ import annotations

import base64
import hashlib
import pathlib
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from zeroproxy import config, crypto, main, release_signing


def test_production_pbkdf2_iterations_pinned() -> None:
    """PERF-6: 测试降轮只动 fixture, 生产常量仍 60 万 (读源码常量定义)."""
    source = pathlib.Path(crypto.__file__).read_text()
    assert "PBKDF2_ITERATIONS = 600_000" in source  # noqa: S101


def test_pbkdf2_rounds_bounds() -> None:
    """轮数上下界."""
    with pytest.raises(ValueError, match="out of range"):
        crypto.hash_password("x" * 12, iterations=3_000_000)
    assert crypto.verify_password("pw", "pbkdf2$99999999$00$00") is False  # noqa: S101


def test_state_signature_changes_with_file(home) -> None:  # noqa: ANN001, ARG001
    """签名随状态文件变化."""
    sig1 = main._state_signature()  # noqa: SLF001
    config.save_state(config.load_state())
    sig2 = main._state_signature()  # noqa: SLF001
    assert sig1 != sig2  # noqa: S101
    assert main._state_signature() == sig2  # noqa: S101, SLF001


def _signed_manifest() -> tuple[dict, dict, bytes]:
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    data = b"fake-asset-bytes"
    manifest = {
        "version": "5.5.0", "tag": "v5.5.0", "issued_at": int(time.time()),
        "key_id": "test-key",
        "assets": {"a.bin": {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}},
    }
    manifest["signature"] = base64.b64encode(
        private.sign(release_signing.canonical_bytes(manifest))).decode()
    trusted = {"test-key": {"public_key_b64": public_b64, "valid_from": 0}}
    return manifest, trusted, data


def test_release_signing_roundtrip_and_tamper() -> None:
    """验签往返与篡改拒绝."""
    manifest, trusted, data = _signed_manifest()
    assert release_signing.verify_manifest(manifest, trusted=trusted)  # noqa: S101
    assert release_signing.require_signed_asset(manifest, "a.bin", data, trusted=trusted)  # noqa: S101
    tampered = dict(manifest, version="9.9.9")
    assert not release_signing.verify_manifest(tampered, trusted=trusted)  # noqa: S101
    assert not release_signing.require_signed_asset(manifest, "a.bin", b"evil", trusted=trusted)  # noqa: S101


def test_release_signing_fail_closed_without_trusted_keys(monkeypatch) -> None:  # noqa: ANN001
    """无信任钥匙 fail-closed (空表时才拒; 内置 zp-release-2026-01 后靠 monkeypatch 清空复验)."""
    manifest, _trusted, data = _signed_manifest()
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", {})
    assert not release_signing.verify_manifest(manifest)  # noqa: S101
    assert not release_signing.require_signed_asset(manifest, "a.bin", data)  # noqa: S101


def test_release_signing_revoked_and_expired_key() -> None:
    """吊销/过期钥匙拒绝."""
    manifest, trusted, _data = _signed_manifest()
    revoked = {"test-key": {**trusted["test-key"], "revoked": True}}
    assert not release_signing.verify_manifest(manifest, trusted=revoked)  # noqa: S101
    expired = {"test-key": {**trusted["test-key"], "valid_until": 1}}
    assert not release_signing.verify_manifest(manifest, trusted=expired)  # noqa: S101
