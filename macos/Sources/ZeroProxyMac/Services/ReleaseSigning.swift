import CryptoKit
import Foundation

/// Ed25519 发布签名清单验签（与后端 release_signing.py 协议 1:1 对齐）。
///
/// 信任锚内置维护者公钥（可公开，私钥永不进仓库/客户端）。
/// 默认严格 fail-closed：签名清单缺失、未知公钥、密钥吊销/过期、签名无效、
/// 资产 SHA-256 或大小不匹配一律拒绝安装。
/// 紧急逃生：本地 `~/Library/Application Support/ZeroProxyMac/signing-mode.json`
/// 显式写入 `{"mode":"shadow"}` 时可临时降级为仅记录不拦截。
enum ReleaseSigning {
    struct TrustedKey: Equatable {
        let keyId: String
        let publicKeyB64: String
        let validFrom: Int64
        let validUntil: Int64?
        let revoked: Bool
    }

    enum SigningMode: String, Equatable {
        case enforce
        case shadow
    }

    enum VerificationFailure: LocalizedError, Equatable {
        case manifestMissing
        case unknownKey(String)
        case keyRevoked(String)
        case keyExpired(String)
        case malformedManifest(String)
        case invalidSignature
        case assetMissing(String)
        case digestMismatch(String)

        var errorDescription: String? {
            switch self {
            case .manifestMissing:
                return "发布签名清单（manifest.json）缺失或无法获取，已拒绝安装"
            case .unknownKey(let kid):
                return "签名公钥（\(kid.isEmpty ? "空" : kid)）不在受信任列表，已拒绝安装"
            case .keyRevoked(let kid):
                return "签名公钥（\(kid)）已被吊销，已拒绝安装"
            case .keyExpired(let detail):
                return "签名清单不在公钥有效期内（\(detail)），已拒绝安装"
            case .malformedManifest(let detail):
                return "发布签名清单格式无效（\(detail)），已拒绝安装"
            case .invalidSignature:
                return "Ed25519 签名校验失败，更新清单可能已被篡改，已拒绝安装"
            case .assetMissing(let name):
                return "签名清单中未包含资产 \(name)，已拒绝安装"
            case .digestMismatch(let name):
                return "更新包 \(name) 的 SHA-256 或大小与签名清单不一致（可能已被篡改），已拒绝安装"
            }
        }
    }

    struct AssetEntry: Equatable {
        let sha256: String
        let size: Int64
    }

    struct VerifiedManifest: Equatable {
        let version: String
        let tag: String
        let keyId: String
        let issuedAt: Int64
        let assets: [String: AssetEntry]
    }

    static let defaultTrustedKeys: [String: TrustedKey] = [
        "zp-release-2026-01": TrustedKey(
            keyId: "zp-release-2026-01",
            publicKeyB64: "vytpnT+1jLrqzsam5TV8emLQ7HoN/Fcm2jmgrcRqM/A=",
            validFrom: 1_798_356_845,
            validUntil: nil,
            revoked: false
        ),
    ]

    static func defaultModeConfigURL() -> URL {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        return support.appendingPathComponent("signing-mode.json")
    }

    /// 读取本地逃生配置；仅显式 `"mode": "shadow"` 才降级，其余（缺失/损坏/未知）一律 enforce。
    static func effectiveMode(configURL: URL? = nil) -> SigningMode {
        let url = configURL ?? defaultModeConfigURL()
        guard let data = try? Data(contentsOf: url),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let raw = obj["mode"] as? String else {
            return .enforce
        }
        return raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "shadow"
            ? .shadow
            : .enforce
    }

    /// 签名覆盖的规范字节：移除顶层 signature 后递归键排序、无多余空格、不转义 `/`（与 Python canonical_bytes 字节级一致）。
    static func canonicalBytes(of manifest: [String: Any]) throws -> Data {
        var body = manifest
        body.removeValue(forKey: "signature")
        guard JSONSerialization.isValidJSONObject(body) else {
            throw VerificationFailure.malformedManifest("非法 JSON 结构")
        }
        return try JSONSerialization.data(
            withJSONObject: body,
            options: [.sortedKeys, .withoutEscapingSlashes]
        )
    }

    static func verifyManifest(
        data manifestData: Data?,
        now: Int64? = nil,
        trustedKeys: [String: TrustedKey] = defaultTrustedKeys
    ) -> Result<VerifiedManifest, VerificationFailure> {
        guard let manifestData, !manifestData.isEmpty else {
            return .failure(.manifestMissing)
        }
        guard let rawObj = try? JSONSerialization.jsonObject(with: manifestData) as? [String: Any] else {
            return .failure(.malformedManifest("无法解析 JSON"))
        }

        let keyId = (rawObj["key_id"] as? String) ?? ""
        guard let keyEntry = trustedKeys[keyId] else {
            return .failure(.unknownKey(keyId))
        }
        if keyEntry.revoked {
            return .failure(.keyRevoked(keyId))
        }

        let ts = now ?? Int64(Date().timeIntervalSince1970)
        guard let issuedNum = rawObj["issued_at"] as? NSNumber else {
            return .failure(.keyExpired("缺少签发时间"))
        }
        let issued = issuedNum.int64Value
        if issued <= 0 || issued > ts + 86_400 {
            return .failure(.keyExpired("签发时间戳异常"))
        }
        if issued < keyEntry.validFrom {
            return .failure(.keyExpired("早于公钥生效时间"))
        }
        if let until = keyEntry.validUntil, issued > until {
            return .failure(.keyExpired("公钥已过期"))
        }

        guard let rawAssets = rawObj["assets"] as? [String: Any], !rawAssets.isEmpty else {
            return .failure(.malformedManifest("缺少资产列表"))
        }
        var parsedAssets: [String: AssetEntry] = [:]
        for (name, val) in rawAssets {
            guard let item = val as? [String: Any],
                  let sha = item["sha256"] as? String,
                  isValidSha256Hex(sha),
                  let sizeNum = item["size"] as? NSNumber else {
                return .failure(.malformedManifest("资产条目格式非法"))
            }
            let sz = sizeNum.int64Value
            if sz <= 0 {
                return .failure(.malformedManifest("资产大小必须大于 0"))
            }
            parsedAssets[name] = AssetEntry(sha256: sha, size: sz)
        }

        guard let sigB64 = rawObj["signature"] as? String,
              let sigData = Data(base64Encoded: sigB64),
              let pubData = Data(base64Encoded: keyEntry.publicKeyB64),
              let pubKey = try? Curve25519.Signing.PublicKey(rawRepresentation: pubData),
              let canonical = try? canonicalBytes(of: rawObj) else {
            return .failure(.invalidSignature)
        }

        guard pubKey.isValidSignature(sigData, for: canonical) else {
            return .failure(.invalidSignature)
        }

        return .success(VerifiedManifest(
            version: (rawObj["version"] as? String) ?? "",
            tag: (rawObj["tag"] as? String) ?? "",
            keyId: keyId,
            issuedAt: issued,
            assets: parsedAssets
        ))
    }

    /// 预检清单与目标资产条目（下载前 fail-closed）。
    static func preflight(
        manifestData: Data?,
        assetName: String,
        mode: SigningMode = effectiveMode(),
        now: Int64? = nil,
        trustedKeys: [String: TrustedKey] = defaultTrustedKeys
    ) -> Result<AssetEntry?, VerificationFailure> {
        switch verifyManifest(data: manifestData, now: now, trustedKeys: trustedKeys) {
        case .success(let verified):
            if let entry = verified.assets[assetName] {
                return .success(entry)
            }
            if mode == .shadow {
                return .success(nil)
            }
            return .failure(.assetMissing(assetName))
        case .failure(let err):
            if mode == .shadow {
                return .success(nil)
            }
            return .failure(err)
        }
    }

    /// 下载完成后核对清单 Ed25519 签名与资产实际 SHA-256 + 字节大小。
    static func verifyAsset(
        manifestData: Data?,
        assetName: String,
        actualSha256: String,
        actualSize: Int64,
        mode: SigningMode = effectiveMode(),
        now: Int64? = nil,
        trustedKeys: [String: TrustedKey] = defaultTrustedKeys
    ) -> Result<Void, VerificationFailure> {
        switch verifyManifest(data: manifestData, now: now, trustedKeys: trustedKeys) {
        case .failure(let err):
            return mode == .shadow ? .success(()) : .failure(err)
        case .success(let verified):
            guard let expected = verified.assets[assetName] else {
                return mode == .shadow ? .success(()) : .failure(.assetMissing(assetName))
            }
            if expected.size != actualSize || expected.sha256 != actualSha256.lowercased() {
                return mode == .shadow ? .success(()) : .failure(.digestMismatch(assetName))
            }
            return .success(())
        }
    }

    private static func isValidSha256Hex(_ s: String) -> Bool {
        guard s.count == 64 else { return false }
        return s.unicodeScalars.allSatisfy { sc in
            (sc.value >= 48 && sc.value <= 57) || (sc.value >= 97 && sc.value <= 102)
        }
    }
}
