//! Ed25519 发布签名清单强制验签（与后端 release_signing.py 及 Mac ReleaseSigning.swift 协议 1:1 对齐）。
//!
//! 信任锚内置维护者公钥（可公开，私钥永不进仓库/客户端）。
//! 默认严格 fail-closed：签名清单缺失、未知公钥、密钥吊销/过期、签名无效、
//! 资产 SHA-256 或大小不匹配一律拒绝安装。
//! 紧急逃生：本地 `%LOCALAPPDATA%\ZeroProxy\signing-mode.json`
//! 显式写入 `{"mode":"shadow"}` 时可临时降级为仅记录不拦截。

use base64::Engine;
use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

pub const WINDOWS_ASSET_NAME: &str = "ZeroProxy-windows-x64.exe";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrustedKey {
    pub key_id: &'static str,
    pub public_key_b64: &'static str,
    pub valid_from: i64,
    pub valid_until: Option<i64>,
    pub revoked: bool,
}

pub const DEFAULT_TRUSTED_KEYS: &[TrustedKey] = &[TrustedKey {
    key_id: "zp-release-2026-01",
    public_key_b64: "vytpnT+1jLrqzsam5TV8emLQ7HoN/Fcm2jmgrcRqM/A=",
    valid_from: 1_798_356_845,
    valid_until: None,
    revoked: false,
}];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SigningMode {
    Enforce,
    Shadow,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AssetEntry {
    pub sha256: String,
    pub size: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VerifiedManifest {
    pub version: String,
    pub tag: String,
    pub key_id: String,
    pub issued_at: i64,
    pub assets: BTreeMap<String, AssetEntry>,
}

/// 读取本地逃生配置 (`signing-mode.json`)；仅显式 `"mode": "shadow"` 才降级，其余一律 Enforce。
pub fn effective_signing_mode(config_path: Option<&Path>) -> SigningMode {
    let fallback = crate::platform::credential_store::app_dir().join("signing-mode.json");
    let path = config_path.unwrap_or(&fallback);
    let Ok(text) = std::fs::read_to_string(path) else {
        return SigningMode::Enforce;
    };
    let Ok(val) = serde_json::from_str::<Value>(&text) else {
        return SigningMode::Enforce;
    };
    match val.get("mode").and_then(Value::as_str) {
        Some(raw) if raw.trim().eq_ignore_ascii_case("shadow") => SigningMode::Shadow,
        _ => SigningMode::Enforce,
    }
}

fn canonicalize_value(v: &Value) -> Value {
    match v {
        Value::Object(map) => {
            let mut sorted: Vec<(&String, &Value)> = map.iter().collect();
            sorted.sort_by(|a, b| a.0.cmp(b.0));
            let mut out = Map::new();
            for (k, val) in sorted {
                out.insert(k.clone(), canonicalize_value(val));
            }
            Value::Object(out)
        }
        Value::Array(arr) => Value::Array(arr.iter().map(canonicalize_value).collect()),
        other => other.clone(),
    }
}

/// 签名覆盖的规范字节：移除顶层 signature 后按 key 字典序紧凑 JSON（与 Python canonical_bytes 字节级一致）。
pub fn canonical_bytes(manifest: &Value) -> Result<Vec<u8>, String> {
    let Some(obj) = manifest.as_object() else {
        return Err("签名清单格式无效（非 JSON 对象）".to_string());
    };
    let mut pairs: Vec<(&String, &Value)> = obj
        .iter()
        .filter(|(k, _)| k.as_str() != "signature")
        .collect();
    pairs.sort_by(|a, b| a.0.cmp(b.0));
    let mut body = Map::new();
    for (k, v) in pairs {
        body.insert(k.clone(), canonicalize_value(v));
    }
    serde_json::to_vec(&Value::Object(body)).map_err(|e| format!("序列化规范清单失败: {e}"))
}

fn now_secs() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn is_valid_sha256_hex(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

pub fn verify_manifest(
    manifest: Option<&Value>,
    now: Option<i64>,
    trusted: Option<&[TrustedKey]>,
) -> Result<VerifiedManifest, String> {
    let Some(manifest) = manifest else {
        return Err("发布签名清单（manifest.json）缺失或无法获取，已拒绝安装".to_string());
    };
    let Some(obj) = manifest.as_object() else {
        return Err("发布签名清单格式无效，已拒绝安装".to_string());
    };

    let keys = trusted.unwrap_or(DEFAULT_TRUSTED_KEYS);
    let key_id = obj.get("key_id").and_then(Value::as_str).unwrap_or("");
    let Some(entry) = keys.iter().find(|k| k.key_id == key_id) else {
        let shown = if key_id.is_empty() { "空" } else { key_id };
        return Err(format!("签名公钥（{shown}）不在受信任列表，已拒绝安装"));
    };
    if entry.revoked {
        return Err(format!("签名公钥（{key_id}）已被吊销，已拒绝安装"));
    }

    let ts = now.unwrap_or_else(now_secs);
    let issued = obj.get("issued_at").and_then(Value::as_i64).unwrap_or(0);
    if issued <= 0 || issued > ts.saturating_add(86_400) {
        return Err("签名清单签发时间戳异常，已拒绝安装".to_string());
    }
    if issued < entry.valid_from {
        return Err(format!("签名清单签发时间早于公钥（{key_id}）生效时间，已拒绝安装"));
    }
    if let Some(until) = entry.valid_until {
        if issued > until {
            return Err(format!("签名公钥（{key_id}）已过期，已拒绝安装"));
        }
    }

    let Some(raw_assets) = obj.get("assets").and_then(Value::as_object) else {
        return Err("签名清单缺少资产摘要列表，已拒绝安装".to_string());
    };
    if raw_assets.is_empty() {
        return Err("签名清单资产摘要列表为空，已拒绝安装".to_string());
    }
    let mut assets = BTreeMap::new();
    for (name, item) in raw_assets {
        let sha = item
            .get("sha256")
            .and_then(Value::as_str)
            .unwrap_or("");
        let size = item.get("size").and_then(Value::as_u64).unwrap_or(0);
        if !is_valid_sha256_hex(sha) || size == 0 {
            return Err("签名清单中的资产摘要格式无效，已拒绝安装".to_string());
        }
        assets.insert(
            name.clone(),
            AssetEntry {
                sha256: sha.to_string(),
                size,
            },
        );
    }

    let sig_b64 = obj.get("signature").and_then(Value::as_str).unwrap_or("");
    let sig_bytes = base64::engine::general_purpose::STANDARD
        .decode(sig_b64)
        .map_err(|_| "Ed25519 签名编码无效，已拒绝安装".to_string())?;
    let sig_arr: [u8; 64] = sig_bytes
        .try_into()
        .map_err(|_| "Ed25519 签名长度无效，已拒绝安装".to_string())?;
    let signature = Signature::from_bytes(&sig_arr);

    let pub_bytes = base64::engine::general_purpose::STANDARD
        .decode(entry.public_key_b64)
        .map_err(|_| "内置公钥编码异常".to_string())?;
    let pub_arr: [u8; 32] = pub_bytes
        .try_into()
        .map_err(|_| "内置公钥长度异常".to_string())?;
    let verifying_key =
        VerifyingKey::from_bytes(&pub_arr).map_err(|_| "内置公钥无效".to_string())?;

    let canonical = canonical_bytes(manifest)?;
    verifying_key
        .verify(&canonical, &signature)
        .map_err(|_| "Ed25519 签名校验失败，更新清单可能已被篡改，已拒绝安装".to_string())?;

    Ok(VerifiedManifest {
        version: obj
            .get("version")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        tag: obj
            .get("tag")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        key_id: key_id.to_string(),
        issued_at: issued,
        assets,
    })
}

/// 下载前预检（默认 Enforce 下缺失/无效签名清单直接拒绝下载）。
pub fn preflight_asset(
    manifest: Option<&Value>,
    asset_name: &str,
    mode: SigningMode,
    now: Option<i64>,
    trusted: Option<&[TrustedKey]>,
) -> Result<Option<AssetEntry>, String> {
    match verify_manifest(manifest, now, trusted) {
        Ok(verified) => match verified.assets.get(asset_name) {
            Some(entry) => Ok(Some(entry.clone())),
            None if mode == SigningMode::Shadow => Ok(None),
            None => Err(format!("签名清单中未包含资产 {asset_name}，已拒绝安装")),
        },
        Err(_) if mode == SigningMode::Shadow => Ok(None),
        Err(e) => Err(e),
    }
}

/// 下载后核对签名清单与实际文件的 SHA-256 + 大小。
pub fn verify_asset_digest(
    manifest: Option<&Value>,
    asset_name: &str,
    actual_sha256: &str,
    actual_size: u64,
    mode: SigningMode,
    now: Option<i64>,
    trusted: Option<&[TrustedKey]>,
) -> Result<(), String> {
    match verify_manifest(manifest, now, trusted) {
        Err(_) if mode == SigningMode::Shadow => Ok(()),
        Err(e) => Err(e),
        Ok(verified) => {
            let Some(expected) = verified.assets.get(asset_name) else {
                return if mode == SigningMode::Shadow {
                    Ok(())
                } else {
                    Err(format!("签名清单中未包含资产 {asset_name}，已拒绝安装"))
                };
            };
            if expected.size != actual_size || expected.sha256 != actual_sha256.to_ascii_lowercase()
            {
                return if mode == SigningMode::Shadow {
                    Ok(())
                } else {
                    Err(format!(
                        "更新包 {asset_name} 的 SHA-256 或大小与签名清单不一致（可能已被篡改），已拒绝安装"
                    ))
                };
            }
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};
    use serde_json::json;

    fn make_signed_manifest(seed: [u8; 32], key_id: &'static str, sha: &str, size: u64) -> (Value, Vec<TrustedKey>) {
        let sk = SigningKey::from_bytes(&seed);
        let pub_b64 = base64::engine::general_purpose::STANDARD.encode(sk.verifying_key().to_bytes());
        let pub_static: &'static str = Box::leak(pub_b64.into_boxed_str());
        let mut m = json!({
            "version": "5.6.0",
            "tag": "v5.6.0",
            "issued_at": 1_798_366_835i64,
            "key_id": key_id,
            "assets": {
                "ZeroProxy-windows-x64.exe": { "sha256": sha, "size": size }
            }
        });
        let canon = canonical_bytes(&m).unwrap();
        let sig = sk.sign(&canon);
        let sig_b64 = base64::engine::general_purpose::STANDARD.encode(sig.to_bytes());
        m.as_object_mut()
            .unwrap()
            .insert("signature".to_string(), json!(sig_b64));
        let keys = vec![TrustedKey {
            key_id,
            public_key_b64: pub_static,
            valid_from: 0,
            valid_until: None,
            revoked: false,
        }];
        (m, keys)
    }

    #[test]
    fn real_v560_manifest_verifies_with_builtin_public_key() {
        // 实发 v5.6.0 公开签名清单 + 内置公钥交叉验签，证明 Python <-> Rust canonical_bytes 字节级一致
        let raw = r#"{
          "version": "5.6.0",
          "tag": "v5.6.0",
          "issued_at": 1798366835,
          "key_id": "zp-release-2026-01",
          "assets": {
            "SHA256SUMS": {
              "sha256": "771d0ddb465e8fb3d6e12759f793b0277a434114e1f46691ad126d4be05903a5",
              "size": 13343
            },
            "ZeroProxy-macOS-arm64.dmg": {
              "sha256": "646c4374115ae69dd2ee331a31dfa6c192fa79a4d2d9c5262073370a90869123",
              "size": 33787472
            },
            "ZeroProxy-macOS-arm64.zip": {
              "sha256": "6734dd8cd0f2205dfb8e8020f38a29166613122a1a7bb1f3b2fae9d01990868c",
              "size": 29540611
            },
            "ZeroProxy-windows-x64.exe": {
              "sha256": "758ab348313e4ab9883d032ecc05044c5018bf75dc5ec8cb006ff6c854fa760c",
              "size": 24109552
            },
            "zpcore-amd64-1.4.4.gz": {
              "sha256": "9fa72b9ce5ae7ca6ce77050a6046b5a3b5b1a0d2cdc0a107cf3a2cac35e87c29",
              "size": 3225593
            },
            "zpcore-arm64-1.4.4.gz": {
              "sha256": "170bbef5a84aa8a1092a40ff24065301580f0ab3094691790db5580e0e876c04",
              "size": 2902735
            },
            "zpcore-armv6-1.4.4.gz": {
              "sha256": "0009e123c64a0a726d444aaa9662c7d53638baa48cf9426ecccb2d47e3fa6cb3",
              "size": 3121080
            },
            "zpcore-armv7-1.4.4.gz": {
              "sha256": "16397297e5da4923f26b747901f9d05ca4d2a4869352d830e9967442adbf6d37",
              "size": 3113279
            },
            "zpcore-mips-1.4.4.gz": {
              "sha256": "54a3deed2bc151c152d49dc3dfb80ca4ef5bc37c7f273d31d8b7480b39f4822d",
              "size": 3040218
            },
            "zpcore-mipsle-1.4.4.gz": {
              "sha256": "41dcb4c3d4e34d8df15fabc7a337047170d58f73b77c0b7a62f23ab8bd76138f",
              "size": 3020051
            }
          },
          "signature": "abaARgXPMMf2jGUze3TNepBmWJcKE/h89DCDUV1yGaHyx9CFGNYJHmYtAsybL/i2iFosEQuitEPifcu4AL3fBw=="
        }"#;
        let val: Value = serde_json::from_str(raw).unwrap();
        let verified = verify_manifest(Some(&val), Some(1_798_367_000), None).unwrap();
        assert_eq!(verified.version, "5.6.0");
        assert_eq!(verified.key_id, "zp-release-2026-01");
        assert!(verify_asset_digest(
            Some(&val),
            WINDOWS_ASSET_NAME,
            "758ab348313e4ab9883d032ecc05044c5018bf75dc5ec8cb006ff6c854fa760c",
            24_109_552,
            SigningMode::Enforce,
            Some(1_798_367_000),
            None,
        )
        .is_ok());
    }

    #[test]
    fn valid_tampered_missing_unknown_and_shadow_escape_hatch() {
        let sha = "a".repeat(64);
        let (m, keys) = make_signed_manifest([7u8; 32], "test-win-key", &sha, 2048);

        // 1) 合法签名通过
        assert!(verify_asset_digest(
            Some(&m),
            WINDOWS_ASSET_NAME,
            &sha,
            2048,
            SigningMode::Enforce,
            Some(1_798_367_000),
            Some(&keys),
        )
        .is_ok());

        // 2) 篡改资产摘要拒绝
        assert!(verify_asset_digest(
            Some(&m),
            WINDOWS_ASSET_NAME,
            &"b".repeat(64),
            2048,
            SigningMode::Enforce,
            Some(1_798_367_000),
            Some(&keys),
        )
        .is_err());

        // 3) 清单缺失拒绝
        assert!(verify_asset_digest(
            None,
            WINDOWS_ASSET_NAME,
            &sha,
            2048,
            SigningMode::Enforce,
            Some(1_798_367_000),
            Some(&keys),
        )
        .is_err());

        // 4) 未知公钥拒绝
        assert!(verify_asset_digest(
            Some(&m),
            WINDOWS_ASSET_NAME,
            &sha,
            2048,
            SigningMode::Enforce,
            Some(1_798_367_000),
            Some(&[]),
        )
        .is_err());

        // 5) 逃生开关 shadow 降级放行 + 本地配置文件解析默认 enforce
        let dir = tempfile::tempdir().unwrap();
        let cfg = dir.path().join("signing-mode.json");
        assert_eq!(effective_signing_mode(Some(&cfg)), SigningMode::Enforce);
        std::fs::write(&cfg, r#"{"mode":"shadow"}"#).unwrap();
        assert_eq!(effective_signing_mode(Some(&cfg)), SigningMode::Shadow);
        assert!(verify_asset_digest(
            None,
            WINDOWS_ASSET_NAME,
            &sha,
            2048,
            effective_signing_mode(Some(&cfg)),
            Some(1_798_367_000),
            Some(&keys),
        )
        .is_ok());
    }
}
