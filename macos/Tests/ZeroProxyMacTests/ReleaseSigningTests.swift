import CryptoKit
import Foundation
import XCTest
@testable import ZeroProxyMac

final class ReleaseSigningTests: XCTestCase {
    private func makeSignedManifest(
        keyId: String = "test-mac-key",
        assetName: String = "ZeroProxy-macOS-arm64.zip",
        sha256: String = String(repeating: "a", count: 64),
        size: Int64 = 4096,
        issuedAt: Int64 = 1_798_366_835
    ) throws -> (Data, [String: ReleaseSigning.TrustedKey]) {
        let priv = Curve25519.Signing.PrivateKey()
        let pubB64 = priv.publicKey.rawRepresentation.base64EncodedString()
        var body: [String: Any] = [
            "version": "5.6.0",
            "tag": "v5.6.0",
            "issued_at": issuedAt,
            "key_id": keyId,
            "assets": [
                assetName: ["sha256": sha256, "size": size],
            ],
        ]
        let canonical = try ReleaseSigning.canonicalBytes(of: body)
        let sig = try priv.signature(for: canonical)
        body["signature"] = sig.base64EncodedString()
        let data = try JSONSerialization.data(withJSONObject: body, options: [.sortedKeys, .withoutEscapingSlashes])
        let trusted: [String: ReleaseSigning.TrustedKey] = [
            keyId: ReleaseSigning.TrustedKey(
                keyId: keyId,
                publicKeyB64: pubB64,
                validFrom: 0,
                validUntil: nil,
                revoked: false
            ),
        ]
        return (data, trusted)
    }

    private func assertSuccess(
        _ res: Result<Void, ReleaseSigning.VerificationFailure>,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        if case .failure(let err) = res {
            XCTFail("Expected success, got \(err)", file: file, line: line)
        }
    }

    private func assertFailure(
        _ res: Result<Void, ReleaseSigning.VerificationFailure>,
        _ expected: ReleaseSigning.VerificationFailure,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        switch res {
        case .success:
            XCTFail("Expected failure \(expected), got success", file: file, line: line)
        case .failure(let err):
            XCTAssertEqual(err, expected, file: file, line: line)
        }
    }

    func testRealV560ManifestVerifiesWithBuiltinPublicKey() {
        // 实发 v5.6.0 公开签名清单 + 内置公钥交叉验签，证明 Python <-> Swift canonicalBytes 字节级一致
        let raw = """
        {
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
        }
        """
        let data = Data(raw.utf8)
        let res = ReleaseSigning.verifyAsset(
            manifestData: data,
            assetName: "ZeroProxy-macOS-arm64.zip",
            actualSha256: "6734dd8cd0f2205dfb8e8020f38a29166613122a1a7bb1f3b2fae9d01990868c",
            actualSize: 29_540_611,
            mode: .enforce,
            now: 1_798_367_000
        )
        assertSuccess(res)
    }

    func testValidTamperedMissingUnknownAndShadowEscapeHatch() throws {
        let sha = String(repeating: "a", count: 64)
        let (data, trusted) = try makeSignedManifest(sha256: sha, size: 4096)

        // 1) 合法签名通过
        assertSuccess(
            ReleaseSigning.verifyAsset(
                manifestData: data,
                assetName: "ZeroProxy-macOS-arm64.zip",
                actualSha256: sha,
                actualSize: 4096,
                mode: .enforce,
                now: 1_798_367_000,
                trustedKeys: trusted
            )
        )

        // 2) 篡改资产拒绝
        let tampered = ReleaseSigning.verifyAsset(
            manifestData: data,
            assetName: "ZeroProxy-macOS-arm64.zip",
            actualSha256: String(repeating: "b", count: 64),
            actualSize: 4096,
            mode: .enforce,
            now: 1_798_367_000,
            trustedKeys: trusted
        )
        assertFailure(tampered, .digestMismatch("ZeroProxy-macOS-arm64.zip"))

        // 3) 清单缺失拒绝
        let missing = ReleaseSigning.verifyAsset(
            manifestData: nil,
            assetName: "ZeroProxy-macOS-arm64.zip",
            actualSha256: sha,
            actualSize: 4096,
            mode: .enforce,
            now: 1_798_367_000,
            trustedKeys: trusted
        )
        assertFailure(missing, .manifestMissing)

        // 4) 未知公钥拒绝
        let unknown = ReleaseSigning.verifyAsset(
            manifestData: data,
            assetName: "ZeroProxy-macOS-arm64.zip",
            actualSha256: sha,
            actualSize: 4096,
            mode: .enforce,
            now: 1_798_367_000,
            trustedKeys: [:]
        )
        assertFailure(unknown, .unknownKey("test-mac-key"))

        // 5) 逃生开关 shadow 降级可用 + 本地配置文件默认 enforce
        let tmpDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: tmpDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmpDir) }
        let cfgURL = tmpDir.appendingPathComponent("signing-mode.json")
        XCTAssertEqual(ReleaseSigning.effectiveMode(configURL: cfgURL), .enforce)
        try Data(#"{"mode":"shadow"}"#.utf8).write(to: cfgURL)
        XCTAssertEqual(ReleaseSigning.effectiveMode(configURL: cfgURL), .shadow)
        assertSuccess(
            ReleaseSigning.verifyAsset(
                manifestData: nil,
                assetName: "ZeroProxy-macOS-arm64.zip",
                actualSha256: sha,
                actualSize: 4096,
                mode: ReleaseSigning.effectiveMode(configURL: cfgURL),
                now: 1_798_367_000,
                trustedKeys: trusted
            )
        )
    }
}
