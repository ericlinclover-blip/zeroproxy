"""Ed25519 发布资产签名清单验签 (Wave 3, P0-08 终态).

信任锚设计: 摘要不再只信下载镜像 —— 维护者私钥离线签名一份清单
(manifest), 面板/双端内置维护者公钥验签后, 才信任清单里的 SHA-256.
镜像可以同时供二进制与清单, 篡改任一都会验签/摘要失败 (fail-closed).

清单格式 (JSON):
    {
      "version": "5.5.0", "tag": "v5.5.0", "issued_at": 1767225600,
      "key_id": "zp-release-2026-01",
      "assets": {"ZeroProxy-windows-x64.exe": {"sha256": "<64hex>", "size": 123}},
      "signature": "<base64 Ed25519 签名, 签 canonical_json(去掉 signature 的清单)>"
    }

私钥永不进仓库/服务器; 生成与保管见 docs/release-signing.md.
TRUSTED_KEYS 为空时 verify_manifest 一律 fail-closed (返回 False),
启用签名发布前由维护者填入公钥 (公钥可公开).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# key_id -> {"public_key_b64": str, "valid_from": int, "valid_until": int|None,
#            "revoked": bool}
# 轮换: 新钥匙加新条目并与旧钥匙重叠一个发布周期, 旧钥匙过期/吊销后置 revoked.
TRUSTED_KEYS: dict[str, dict] = {
    # Wave A 影子启用 (v5.5.2): 维护者公钥 (2026-01 轮换代际, 可公开; 私钥离线本机 0600).
    "zp-release-2026-01": {
        "public_key_b64": "vytpnT+1jLrqzsam5TV8emLQ7HoN/Fcm2jmgrcRqM/A=",
        "valid_from": 1798356845,
        "valid_until": None,
        "revoked": False,
    },
}

_SHA256 = re.compile(r"[a-f0-9]{64}")


def canonical_bytes(manifest: dict) -> bytes:
    """签名覆盖的规范字节: 去掉 signature 字段后 sort_keys 紧凑 JSON."""
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def verify_manifest(manifest: dict, *, now: int | None = None,  # noqa: PLR0911
                    trusted: dict[str, dict] | None = None) -> bool:
    """验签 + 钥匙有效期/吊销检查. 任何异常/缺失一律 False (fail-closed)."""
    try:
        keys = TRUSTED_KEYS if trusted is None else trusted
        entry = keys.get(str(manifest.get("key_id") or ""))
        if not entry or entry.get("revoked"):
            return False
        ts = int(time.time()) if now is None else now
        issued = int(manifest.get("issued_at") or 0)
        if issued <= 0 or issued > ts + 86400:  # 未来签发 (容 1 天时钟偏差) 拒绝
            return False
        if issued < int(entry.get("valid_from") or 0):
            return False
        valid_until = entry.get("valid_until")
        if valid_until is not None and issued > int(valid_until):
            return False
        assets = manifest.get("assets")
        if not isinstance(assets, dict) or not assets:
            return False
        for info in assets.values():
            if not isinstance(info, dict) or not _SHA256.fullmatch(str(info.get("sha256") or "")):
                return False
            if not isinstance(info.get("size"), int) or info["size"] <= 0:
                return False
        public = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(str(entry["public_key_b64"]), validate=True))
        signature = base64.b64decode(str(manifest.get("signature") or ""), validate=True)
        public.verify(signature, canonical_bytes(manifest))
    except (InvalidSignature, ValueError, TypeError, KeyError, binascii.Error):
        return False
    return True


def asset_digest_ok(manifest: dict, name: str, data: bytes) -> bool:
    """清单已验签前提下, 核对单个资产的 size+sha256."""
    info = (manifest.get("assets") or {}).get(name) or {}
    return (info.get("size") == len(data)
            and info.get("sha256") == hashlib.sha256(data).hexdigest())


def require_signed_asset(manifest: dict, name: str, data: bytes, **kw: object) -> bool:
    """fail-closed 组合闸门: 验签通过且资产摘要匹配才 True.

    镜像只供摘要/清单时也走这里: 无有效签名一律拒绝安装.
    """
    return verify_manifest(manifest, **kw) and asset_digest_ok(manifest, name, data)  # type: ignore[arg-type]
