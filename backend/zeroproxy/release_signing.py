"""Ed25519 发布资产签名清单验签 (Wave 3 / Wave B 强制启用).

信任锚设计: 摘要不再只信下载镜像 —— 维护者私钥离线签名一份清单
(manifest), 面板/双端内置维护者公钥验签后, 才信任清单里的 SHA-256.
镜像可以同时供二进制与清单, 篡改任一都会验签/摘要失败 (fail-closed).

清单格式 (JSON):
    {
      "version": "5.6.0", "tag": "v5.6.0", "issued_at": 1767225600,
      "key_id": "zp-release-2026-01",
      "assets": {"ZeroProxy-windows-x64.exe": {"sha256": "<64hex>", "size": 123}},
      "signature": "<base64 Ed25519 签名, 签 canonical_json(去掉 signature 的清单)>"
    }

私钥永不进仓库/服务器; 生成与保管见 docs/release-signing.md.
TRUSTED_KEYS 为空时 verify_manifest 一律 fail-closed (返回 False),
启用签名发布前由维护者填入公钥 (公钥可公开).
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# key_id -> {"public_key_b64": str, "valid_from": int, "valid_until": int|None,
#            "revoked": bool}
# 轮换: 新钥匙加新条目并与旧钥匙重叠一个发布周期, 旧钥匙过期/吊销后置 revoked.
TRUSTED_KEYS: dict[str, dict] = {
    # 维护者公钥 (2026-01 轮换代际, 可公开; 私钥离线本机 0600).
    "zp-release-2026-01": {
        "public_key_b64": "vytpnT+1jLrqzsam5TV8emLQ7HoN/Fcm2jmgrcRqM/A=",
        "valid_from": 1798356845,
        "valid_until": None,
        "revoked": False,
    },
}

MODE_ENFORCE = "enforce"
MODE_SHADOW = "shadow"
VALID_MODES = (MODE_ENFORCE, MODE_SHADOW)

_SHA256 = re.compile(r"[a-f0-9]{64}")


def effective_mode(state: dict | None = None, *, state_path: str | Path | None = None) -> str:
    """解析当前生效的签名验证模式: 仅当显式设为 'shadow' 时降级, 其余一律 fail-closed 为 'enforce'。."""
    raw = ""
    if isinstance(state, dict):
        rs = state.get("release_signing")
        if isinstance(rs, dict):
            raw = str(rs.get("mode") or "").strip().lower()
    else:
        path_str = str(state_path) if state_path is not None else ""
        if not path_str:
            try:
                from .config import paths  # noqa: PLC0415

                path_str = str(paths()["state"])
            except Exception:  # noqa: BLE001 - 异常一律 fail-closed
                path_str = ""
        if path_str and os.path.isfile(path_str):  # noqa: PTH113
            try:
                with open(path_str, encoding="utf-8") as fh:  # noqa: PTH123
                    doc = json.load(fh)
                if isinstance(doc, dict) and isinstance(doc.get("release_signing"), dict):
                    raw = str(doc["release_signing"].get("mode") or "").strip().lower()
            except (OSError, ValueError, TypeError):
                raw = ""
    return MODE_SHADOW if raw == MODE_SHADOW else MODE_ENFORCE


def canonical_bytes(manifest: dict) -> bytes:
    """签名覆盖的规范字节: 去掉 signature 字段后 sort_keys 紧凑 JSON."""
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _check_assets_shape(assets: object) -> tuple[bool, str, str]:
    if not isinstance(assets, dict) or not assets:
        return False, "manifest_malformed", "签名清单缺少资产摘要列表"
    for info in assets.values():
        if not isinstance(info, dict) or not _SHA256.fullmatch(str(info.get("sha256") or "")):
            return False, "manifest_malformed", "签名清单中的 SHA-256 摘要格式无效"
        if not isinstance(info.get("size"), int) or info["size"] <= 0:
            return False, "manifest_malformed", "签名清单中的资产大小字段无效"
    return True, "ok", ""


def verify_manifest_detailed(  # noqa: C901, PLR0911
    manifest: object,
    *,
    now: int | None = None,
    trusted: dict[str, dict] | None = None,
    expected_version: str | None = None,
) -> tuple[bool, str, str]:
    """验签 + 钥匙有效期/吊销/版本匹配检查, 返回 (是否通过, 原因码, 人话说明)。任何异常一律 fail-closed。."""
    if not isinstance(manifest, dict):
        return False, "manifest_missing", "发布签名清单 (manifest.json) 缺失或格式无效"
    try:
        keys = TRUSTED_KEYS if trusted is None else trusted
        key_id = str(manifest.get("key_id") or "")
        entry = keys.get(key_id)
        if not entry:
            return (
                False,
                "unknown_key",
                f"签名公钥 {key_id or '(空)'} 不在受信任清单 TRUSTED_KEYS 中",
            )
        if entry.get("revoked"):
            return False, "key_revoked", f"签名公钥 {key_id} 已被吊销"
        ts = int(time.time()) if now is None else now
        issued = int(manifest.get("issued_at") or 0)
        if issued <= 0 or issued > ts + 86400:  # 未来签发 (容 1 天时钟偏差) 拒绝
            return False, "issued_invalid", "签名清单签发时间戳异常 (早于纪元或超前于当前时间)"
        if issued < int(entry.get("valid_from") or 0):
            return False, "key_not_yet_valid", f"签名清单签发时间早于公钥 {key_id} 生效时间"
        valid_until = entry.get("valid_until")
        if valid_until is not None and issued > int(valid_until):
            return False, "key_expired", f"签名公钥 {key_id} 已过期"
        shape_ok, shape_code, shape_msg = _check_assets_shape(manifest.get("assets"))
        if not shape_ok:
            return False, shape_code, shape_msg
        public = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(str(entry["public_key_b64"]), validate=True),
        )
        signature = base64.b64decode(str(manifest.get("signature") or ""), validate=True)
        public.verify(signature, canonical_bytes(manifest))
        want_ver = str(expected_version or "").strip().lstrip("vV")
        if want_ver:
            got_ver = str(manifest.get("version") or "").strip().lstrip("vV")
            if got_ver != want_ver:
                return (
                    False,
                    "version_mismatch",
                    f"签名清单版本 (v{got_ver or '未知'}) 与期望版本 (v{want_ver}) 不一致",
                )
    except (InvalidSignature, ValueError, TypeError, KeyError, binascii.Error):
        return False, "bad_signature", "Ed25519 签名校验失败, 清单可能已被篡改"
    return True, "ok", "Ed25519 签名校验通过"


def verify_manifest(
    manifest: dict,
    *,
    now: int | None = None,
    trusted: dict[str, dict] | None = None,
    expected_version: str | None = None,
) -> bool:
    """验签 + 钥匙有效期/吊销/版本匹配检查. 任何异常/缺失一律 False (fail-closed)."""
    ok, _code, _msg = verify_manifest_detailed(
        manifest, now=now, trusted=trusted, expected_version=expected_version,
    )
    return ok


def _hash_and_size(data_or_path: bytes | str | Path) -> tuple[str, int]:
    if isinstance(data_or_path, (bytes, bytearray, memoryview)):
        raw = bytes(data_or_path)
        return hashlib.sha256(raw).hexdigest(), len(raw)
    path = Path(data_or_path)
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while chunk := fh.read(262144):
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


def asset_digest_ok(manifest: dict, name: str, data: bytes) -> bool:
    """清单已验签前提下, 核对单个资产的 size+sha256."""
    info = (manifest.get("assets") or {}).get(name) or {}
    return (
        info.get("size") == len(data)
        and info.get("sha256") == hashlib.sha256(data).hexdigest()
    )


def verify_asset_detailed(  # noqa: PLR0913
    manifest: object,
    name: str,
    data_or_path: bytes | str | Path,
    *,
    now: int | None = None,
    trusted: dict[str, dict] | None = None,
    expected_version: str | None = None,
) -> tuple[bool, str, str]:
    """fail-closed 组合验签: 清单 Ed25519 验签 + 版本匹配 + 单个资产 size/sha256 核对, 返回人话说明。."""
    ok, code, msg = verify_manifest_detailed(
        manifest, now=now, trusted=trusted, expected_version=expected_version,
    )
    if not ok:
        return False, code, msg
    assert isinstance(manifest, dict)  # noqa: S101
    assets = manifest.get("assets") or {}
    info = assets.get(name)
    if not isinstance(info, dict):
        return False, "asset_missing", f"签名清单中未声明资产 {name}"
    try:
        actual_sha, actual_size = _hash_and_size(data_or_path)
    except OSError as exc:
        return False, "asset_read_error", f"无法读取待校验资产 {name}: {exc}"
    if actual_size != info.get("size") or actual_sha != info.get("sha256"):
        return (
            False,
            "digest_mismatch",
            f"资产 {name} 的 SHA-256 或大小与签名清单不一致, 文件可能已被篡改",
        )
    return True, "ok", "Ed25519 签名与资产摘要校验通过"


def require_signed_asset(manifest: dict, name: str, data: bytes, **kw: object) -> bool:
    """fail-closed 组合闸门: 验签通过且资产摘要匹配才 True.

    镜像只供摘要/清单时也走这里: 无有效签名一律拒绝安装.
    """
    return verify_manifest(manifest, **kw) and asset_digest_ok(manifest, name, data)  # type: ignore[arg-type]


def _cli(argv: list[str] | None = None) -> int:
    """供 upgrade.sh / 运维脚本调用的只读验签子命令 (仅用内置公钥或测试显式注入公钥)。."""
    parser = argparse.ArgumentParser(prog="python3 -m zeroproxy.release_signing")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_mode = sub.add_parser("mode", help="输出当前本地配置生效的签名模式 (enforce/shadow)")
    p_mode.add_argument("--state-file", default="")

    p_ver = sub.add_parser("verify-file", help="验签 manifest.json 并核对指定资产文件")
    p_ver.add_argument("--manifest", required=True)
    p_ver.add_argument("--asset-name", required=True)
    p_ver.add_argument("--asset-file", required=True)
    p_ver.add_argument("--trusted-json", default="")
    p_ver.add_argument("--expected-version", default="")

    args = parser.parse_args(argv)
    if args.cmd == "mode":
        print(effective_mode(state_path=args.state_file or None))  # noqa: T201
        return 0

    trusted: dict[str, dict] | None = None
    if args.trusted_json:
        try:
            loaded = json.loads(Path(args.trusted_json).read_text(encoding="utf-8"))
            trusted = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            trusted = {}

    manifest: object = None
    mpath = Path(args.manifest)
    if mpath.is_file():
        try:
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None

    ok, code, msg = verify_asset_detailed(
        manifest,
        args.asset_name,
        args.asset_file,
        trusted=trusted,
        expected_version=args.expected_version or None,
    )
    if ok:
        print(msg)  # noqa: T201
        return 0
    print(f"{code}: {msg}", file=sys.stderr)  # noqa: T201
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
