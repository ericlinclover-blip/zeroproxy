"""Wave A: Ed25519 签名影子启用 —— 信任锚 + 影子模式接线 (只记录不拦截)。.

覆盖: TRUSTED_KEYS 已含 zp-release-2026-01 (有效/未过期/未吊销); 影子验签
通过记日志、篡改清单验签失败记日志但下载流程照常完成; 无 manifest 时行为不变。
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typing_extensions import Self

from zeroproxy import release_signing, update


def _ephemeral_key() -> tuple[Ed25519PrivateKey, dict[str, dict]]:
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    trusted = {"test-shadow": {"public_key_b64": public_b64, "valid_from": 0,
                               "valid_until": None, "revoked": False}}
    return private, trusted


def _signed_manifest(private: Ed25519PrivateKey) -> dict:
    data = b"installer-bytes"
    manifest = {
        "version": "5.5.2", "tag": "v5.5.2", "issued_at": int(time.time()),
        "key_id": "test-shadow",
        "assets": {"ZeroProxy-macOS-arm64.dmg": {
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}},
    }
    manifest["signature"] = base64.b64encode(
        private.sign(release_signing.canonical_bytes(manifest))).decode()
    return manifest


class _FakeResp:
    """最小 urlopen 响应 (只实现 read + 上下文管理器)。."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, _size: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _log_text(home: Any) -> str:  # noqa: ANN401
    path = home / "data" / update.SIGNING_SHADOW_LOG
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_trusted_keys_contains_release_2026_key() -> None:
    """信任锚: zp-release-2026-01 已内置, 公钥 32 字节, 有效且未吊销。."""
    entry = release_signing.TRUSTED_KEYS["zp-release-2026-01"]
    raw = base64.b64decode(entry["public_key_b64"], validate=True)
    assert len(raw) == 32  # noqa: PLR2004, S101
    assert entry["valid_from"] > 0  # noqa: S101
    assert entry["valid_until"] is None  # noqa: S101
    assert entry["revoked"] is False  # noqa: S101


def test_shadow_verify_manifest_logs_pass(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """签名清单验签通过: 返回 True, 日志记「通过」。."""
    private, trusted = _ephemeral_key()
    manifest = _signed_manifest(private)
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    ok = update.shadow_verify_manifest(manifest, source="test")
    assert ok is True  # noqa: S101
    assert "验签通过" in _log_text(home)  # noqa: S101


def test_shadow_verify_manifest_tampered_logs_fail_but_never_raises(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """篡改清单: 返回 False, 日志记「失败」并注明影子模式不拦截。."""
    private, trusted = _ephemeral_key()
    tampered = dict(_signed_manifest(private), version="9.9.9")
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    assert update.shadow_verify_manifest(tampered, source="test") is False  # noqa: S101
    text = _log_text(home)
    assert "验签失败" in text  # noqa: S101
    assert "不拦截" in text  # noqa: S101


def test_shadow_verify_manifest_missing_is_noop(home: Any) -> None:  # noqa: ANN401
    """无 manifest (None/非 dict): 返回 None 且不写日志 —— 行为不变。."""
    assert update.shadow_verify_manifest(None) is None  # noqa: S101
    assert update.shadow_verify_manifest("not-a-dict") is None  # type: ignore[arg-type]  # noqa: S101
    assert _log_text(home) == ""  # noqa: S101


def test_manifest_url_for_derives_sibling_manifest() -> None:
    """由 Release 资产地址推出同目录 manifest.json。."""
    url = "https://github.com/o/r/releases/download/v5.5.2/ZeroProxy-macOS-arm64.dmg"
    assert update.manifest_url_for(url) == (  # noqa: S101
        "https://github.com/o/r/releases/download/v5.5.2/manifest.json")
    assert update.manifest_url_for("nourl") == ""  # noqa: S101


def test_shadow_check_release_manifest_verifies_signed_manifest(
    home: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """影子钩子: 取到签名清单 → 验签通过记日志, 返回 True。."""
    private, trusted = _ephemeral_key()
    body = json.dumps(_signed_manifest(private)).encode()
    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *_a, **_k: _FakeResp(body))
    monkeypatch.setattr(update, "_SHADOW_MANIFEST_SEEN", {})
    ok = update.shadow_check_release_manifest(
        "https://example.invalid/releases/download/v5.5.2/ZeroProxy-macOS-arm64.dmg")
    assert ok is True  # noqa: S101
    assert "验签通过" in _log_text(home)  # noqa: S101


def test_shadow_check_missing_manifest_leaves_behaviour_unchanged(
    home: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """清单取不到 (404/网络): 返回 None, 不写日志, 不抛错。."""
    def _boom(*_a: object, **_k: object) -> Any:  # noqa: ANN401
        msg = "not found"
        raise OSError(msg)

    monkeypatch.setattr(update.urllib.request, "urlopen", _boom)
    monkeypatch.setattr(update, "_SHADOW_MANIFEST_SEEN", {})
    assert update.shadow_check_release_manifest("https://example.invalid/x/a.dmg") is None  # noqa: S101
    assert _log_text(home) == ""  # noqa: S101


def _fake_dmg_bytes() -> bytes:
    """合法 UDIF dmg 样本: > 1024 字节且尾部 512 字节以 koly 魔数开头的尾部标记。."""
    head = b"\x00" * 2048
    trailer = b"koly" + b"\x00" * 508
    return head + trailer


def test_tampered_manifest_does_not_block_mac_app_download(
    home: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """逃生开关 shadow 模式下: 篡改清单只记日志不拦截下载; 默认 enforce 见 test_release_signing_enforce.py。."""
    from zeroproxy import config  # noqa: PLC0415
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    state = config.load_state()
    state["release_signing"] = {"mode": "shadow"}
    config.save_state(state)

    private, trusted = _ephemeral_key()
    tampered = dict(_signed_manifest(private), version="9.9.9")
    body = json.dumps(tampered).encode()

    def _fake_download(_url: str, dest: Any, _fmt: str) -> bool:  # noqa: ANN401
        dest.write_bytes(_fake_dmg_bytes())
        return True

    monkeypatch.setattr(release_signing, "TRUSTED_KEYS", trusted)
    monkeypatch.setattr(update, "_SHADOW_MANIFEST_SEEN", {})
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *_a, **_k: _FakeResp(body))
    monkeypatch.setattr(clients_route, "_download_archive_to", _fake_download)
    # amd64 在仓库 macos/dist 里没有本地包, 会走 Release 下载分支
    archive = clients_route._resolve_mac_app_archive("amd64", "dmg")  # noqa: SLF001
    assert archive is not None  # noqa: S101
    assert archive.is_file()  # noqa: S101
    text = _log_text(home)
    assert "验签失败" in text  # noqa: S101
    assert "不拦截" in text  # noqa: S101
