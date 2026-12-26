#!/usr/bin/env python3
"""ZeroProxy 发布资产 Ed25519 签名工具 (维护者本地运行, 私钥永不进仓库).

用法见 docs/release-signing.md: keygen / sign / verify 三个子命令.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from zeroproxy.release_signing import canonical_bytes, verify_manifest


def cmd_keygen(args: argparse.Namespace) -> int:
    """生成钥匙对: 私钥 0600 落盘, 公钥打印待填入 TRUSTED_KEYS."""
    key_path = Path(args.key).expanduser()
    if key_path.exists() and not args.force:
        print(f"私钥文件已存在: {key_path} (拒绝覆盖, 轮换请用新路径)", file=sys.stderr)  # noqa: T201
        return 2
    private = Ed25519PrivateKey.generate()
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    public_b64 = base64.b64encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    print(f"私钥已写: {key_path} (0600, 勿进仓库/勿上传)")  # noqa: T201
    print(f"公钥 base64 (填入 TRUSTED_KEYS): {public_b64}")  # noqa: T201
    return 0


def cmd_sign(args: argparse.Namespace) -> int:
    """对资产目录签名产出 manifest.json."""
    private = serialization.load_pem_private_key(
        Path(args.key).expanduser().read_bytes(), password=None)
    assets = {}
    for path in sorted(Path(args.assets_dir).iterdir()):
        if path.is_file() and path.name != "manifest.json":
            data = path.read_bytes()
            assets[path.name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    if not assets:
        print("资产目录为空", file=sys.stderr)  # noqa: T201
        return 2
    manifest = {
        "version": args.version, "tag": args.tag,
        "issued_at": int(time.time()), "key_id": args.key_id, "assets": assets,
    }
    manifest["signature"] = base64.b64encode(
        private.sign(canonical_bytes(manifest))).decode()  # type: ignore[union-attr]
    Path(args.out).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(f"已签名 {len(assets)} 个资产 -> {args.out}")  # noqa: T201
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """用给定公钥验签清单."""
    manifest = json.loads(Path(args.manifest).read_text())
    trusted = {manifest.get("key_id", ""): {"public_key_b64": args.pubkey, "valid_from": 0}}
    ok = verify_manifest(manifest, trusted=trusted)
    print("验签通过" if ok else "验签失败 (fail-closed, 拒绝信任该清单)")  # noqa: T201
    return 0 if ok else 1


def main() -> int:
    """CLI 入口."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("keygen")
    p.add_argument("--key", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_keygen)
    p = sub.add_parser("sign")
    p.add_argument("--key", required=True)
    p.add_argument("--key-id", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--assets-dir", required=True)
    p.add_argument("--out", default="manifest.json")
    p.set_defaults(fn=cmd_sign)
    p = sub.add_parser("verify")
    p.add_argument("--manifest", required=True)
    p.add_argument("--pubkey", required=True)
    p.set_defaults(fn=cmd_verify)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
