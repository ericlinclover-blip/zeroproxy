// Wave B2-5: AppModels 纯逻辑单测 —— 配对解析 / 字节格式化 / 遥测曲线 / 凭据编解码。
//
// ZPM1 主路径向量用 Python 按面板 _mac_connect_bundle (routes/clients.py:137) 的
// 同一规格独立预算 (紧凑 JSON → base64url 去填充 + sha256 hex 前 6 位), 测试与
// 解析器互为独立印证; 变体用 makeZPM1 helper 现场构造。
//
// DeviceCredential 的字面 JSON 钉住钥匙串里已存数据的键名 (KeychainStore 用默认
// JSONEncoder 的 camelCase): 改属性名 → 旧凭据解码失败 → 用户变成「未绑定」。
import CryptoKit
import XCTest

@testable import ZeroProxyMac

// MARK: - 测试向量 (Python 独立预算, 勿手改)

/// V1 常规安全配对: i=0, d 非空 → domain 取 d。
private let zpm1Normal = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjowLCJkIjoicGFuZWwuZXhhbXBsZS5jb20ifQ~35851b"
/// V1 的校验和改错一位 → invalidChecksum。
private let zpm1BadChecksum = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjowLCJkIjoicGFuZWwuZXhhbXBsZS5jb20ifQ~000000"
/// V2 insecure + d 空串 → domain 回退 URL(p).host。
private let zpm1InsecureEmptyDomain = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjoxLCJkIjoiIn0~42c111"
/// V4 d 键整体缺失 → domain 回退 URL(p).host。
private let zpm1MissingDomainKey = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjowfQ~b5b39b"
/// V5 p 带尾三斜杠 → normalizeBaseURL 剥净。
private let zpm1TrailingSlashes = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbS8vLyIsImMiOiJhYmMxMjNYWVoiLCJpIjowLCJkIjoicGFuZWwuZXhhbXBsZS5jb20ifQ~7f3b91"
/// base64url 的 `-` (标准 b64 的 `+`, domain「举」U+4E3E) → 反向映射必须还原成 `+` 才能解码。
private let zpm1Base64Dash = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjowLCJkIjoi5Li-In0~94f3d1"
/// base64url 的 `_` (标准 b64 的 `/`, domain「丿」U+4E3F); 该码去填充后长度 %4==3, 同时钉补位逻辑。
private let zpm1Base64Underscore = "ZPM1~eyJ2IjoxLCJwIjoiaHR0cHM6Ly9wYW5lbC5leGFtcGxlLmNvbSIsImMiOiJhYmMxMjNYWVoiLCJpIjowLCJkIjoi5Li_In0~3dfe3a"
/// deep link (面板 deep_link 的 urlencode 形态)。
private let deepLink = "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com&code=abc123XYZ&insecure=0"

/// 按面板规格现场构造 ZPM1 码 (helper 与解析器互为格式印证)。
private func makeZPM1(payloadJSON: String) -> String {
    let raw = Data(payloadJSON.utf8)
    let b64 = raw.base64EncodedString()
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
    let digest = SHA256.hash(data: raw).map { String(format: "%02x", $0) }.joined()
    return "ZPM1~\(b64)~\(digest.prefix(6))"
}

// MARK: - ZPM1 码路径

final class PairingTicketZPM1Tests: XCTestCase {
    func testNormalCodeParsesToTicket() throws {
        let t = try PairingTicket.parse(text: zpm1Normal)
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
        XCTAssertEqual(t.code, "abc123XYZ")
        XCTAssertFalse(t.insecureTLS)
        XCTAssertEqual(t.domain, "panel.example.com")
    }

    func testInsecureFlagAndEmptyDomainFallback() throws {
        let t = try PairingTicket.parse(text: zpm1InsecureEmptyDomain)
        XCTAssertTrue(t.insecureTLS)
        // d 为空串 → 回退 panel 的 host
        XCTAssertEqual(t.domain, "panel.example.com")
    }

    func testMissingDomainKeyFallsBackToPanelHost() throws {
        let t = try PairingTicket.parse(text: zpm1MissingDomainKey)
        XCTAssertEqual(t.domain, "panel.example.com")
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testTrailingSlashesStrippedFromPanelURL() throws {
        let t = try PairingTicket.parse(text: zpm1TrailingSlashes)
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
    }

    func testBase64URLDashMapsBackToPlus() throws {
        let t = try PairingTicket.parse(text: zpm1Base64Dash)
        XCTAssertEqual(t.domain, "举")
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testBase64URLUnderscoreMapsBackToSlashAndRepads() throws {
        let t = try PairingTicket.parse(text: zpm1Base64Underscore)
        XCTAssertEqual(t.domain, "丿")
    }

    func testHelperBuiltCodesRoundTrip() throws {
        for host in ["a.example.com", "panel.test.local", "192.168.1.1"] {
            let payload = "{\"v\":1,\"p\":\"https://\(host)\",\"c\":\"xyz789\",\"i\":0,\"d\":\"\(host)\"}"
            let t = try PairingTicket.parse(text: makeZPM1(payloadJSON: payload))
            XCTAssertEqual(t.panelURL, "https://\(host)")
            XCTAssertEqual(t.code, "xyz789")
            XCTAssertEqual(t.domain, host)
        }
    }

    func testWrongChecksumThrowsInvalidChecksum() {
        XCTAssertThrowsError(try PairingTicket.parse(text: zpm1BadChecksum)) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .invalidChecksum)
        }
    }

    func testNonBase64PayloadThrowsInvalidChecksum() {
        // 坏 base64 走的是 invalidChecksum (提示「复制不完整」), 不是 unrecognized
        XCTAssertThrowsError(try PairingTicket.parse(text: "ZPM1~####~abc123")) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .invalidChecksum)
        }
    }

    func testChecksumPassesButJSONMalformedThrowsInvalidChecksum() {
        // P3-4: 校验和通过但 payload JSON 坏 —— 裸 DecodingError 的 errorDescription
        // 为 nil (用户侧只见空白提示), 归入 invalidChecksum。makeZPM1 现场构造:
        // payload 本身不是 JSON, 但 base64 与校验和自洽, 必过校验和关卡、卡在 JSON。
        XCTAssertThrowsError(
            try PairingTicket.parse(text: makeZPM1(payloadJSON: "not json at all"))
        ) { error in
            let e = error as? PairingTicket.ParseError
            XCTAssertEqual(e, .invalidChecksum)
            XCTAssertNotNil(e?.errorDescription)
        }
    }

    func testUppercaseChecksumPrefixIsAccepted() throws {
        let upper = zpm1Normal.replacingOccurrences(of: "35851b", with: "35851B")
        let t = try PairingTicket.parse(text: upper)
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testSurroundingWhitespaceIsTrimmed() throws {
        let t = try PairingTicket.parse(text: "  \n" + zpm1Normal + " \t ")
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testWrongShapeThrowsUnrecognized() {
        // 注意「ZPM1~onlytwo~parts」不在此列: 它是形状合法的三段码 (守卫只查
        // 段数与前缀), 内容解码/校验失败走 invalidChecksum —— 见上面两个测试。
        for bad in ["", "   ", "ZPM1~onlytwo", "ZPM1~a~b~c~d", "ZPM2~a~b", "not a pairing code"] {
            XCTAssertThrowsError(try PairingTicket.parse(text: bad), "should reject: \(bad)") { error in
                XCTAssertEqual(error as? PairingTicket.ParseError, .unrecognized)
            }
        }
    }

    func testMissingInsecureKeyDefaultsToSecure() throws {
        // wire payload 整体缺 i 键 → 钉 (decoded.i ?? 0) == 1 的 nil 分支
        // (AppModels.swift:214): 老面板不发 i 键时默认安全, 不能崩也不能误判 insecure。
        let payload = "{\"v\":1,\"p\":\"https://panel.example.com\",\"c\":\"abc123XYZ\",\"d\":\"panel.example.com\"}"
        let t = try PairingTicket.parse(text: makeZPM1(payloadJSON: payload))
        XCTAssertFalse(t.insecureTLS)
        XCTAssertEqual(t.domain, "panel.example.com")
    }
}

// MARK: - zeroproxy:// deep link 路径

final class PairingTicketDeepLinkTests: XCTestCase {
    func testDeepLinkParsesToTicket() throws {
        let t = try PairingTicket.parse(text: deepLink)
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
        XCTAssertEqual(t.code, "abc123XYZ")
        XCTAssertFalse(t.insecureTLS)
        XCTAssertEqual(t.domain, "panel.example.com")
    }

    func testUppercaseSchemeIsAccepted() throws {
        let t = try PairingTicket.parse(text: deepLink.replacingOccurrences(of: "zeroproxy://", with: "ZEROPROXY://"))
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testInsecureFlagOnlyWhenExactly1() throws {
        let base = "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com&code=abc123XYZ"
        XCTAssertTrue(try PairingTicket.parse(text: base + "&insecure=1").insecureTLS)
        XCTAssertFalse(try PairingTicket.parse(text: base + "&insecure=0").insecureTLS)
        XCTAssertFalse(try PairingTicket.parse(text: base + "&insecure=yes").insecureTLS)
        XCTAssertFalse(try PairingTicket.parse(text: base).insecureTLS) // 缺省 → false
    }

    func testPanelTrailingSlashIsNormalized() throws {
        let t = try PairingTicket.parse(text: "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com%2F%2F&code=abc&insecure=0")
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
    }

    func testWrongSchemeOrMissingFieldsThrowsUnrecognized() {
        for bad in [
            "https://panel.example.com/pair?panel=x&code=y",          // scheme 不对
            "zeroproxy://pair?code=abc123XYZ",                        // 缺 panel
            "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example.com", // 缺 code
            "zeroproxy://pair?panel=notaurl&code=abc123XYZ",          // panel 无 host
            "zeroproxy://pair?panel=&code=abc123XYZ",                 // panel 空串
        ] {
            XCTAssertThrowsError(try PairingTicket.parse(text: bad), "should reject: \(bad)") { error in
                XCTAssertEqual(error as? PairingTicket.ParseError, .unrecognized)
            }
        }
    }
}

// MARK: - JSON 配置档路径 (内联 `{` 文本 + 文件 URL)

final class PairingTicketProfileFileTests: XCTestCase {
    private var tmpDir: URL!

    override func setUpWithError() throws {
        tmpDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("zp-ticket-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tmpDir, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tmpDir)
    }

    private func writeProfile(_ json: String, name: String = "profile.zpconnect") throws -> URL {
        let url = tmpDir.appendingPathComponent(name)
        try Data(json.utf8).write(to: url)
        return url
    }

    private static func profile(
        panel: String = "https://panel.example.com",
        domain: String = "panel.example.com",
        code: String = "abc123XYZ",
        insecure: Bool = false,
        expiresAt: Int? = nil
    ) -> String {
        var fields = ["\"panel\":\"\(panel)\"", "\"code\":\"\(code)\""]
        fields.append("\"domain\":\"\(domain)\"")
        fields.append("\"insecure\":\(insecure)")
        if let expiresAt { fields.append("\"expires_at\":\(expiresAt)") }
        return "{\"format\":\"zeroproxy-mac-connect\",\"version\":1," + fields.joined(separator: ",") + "}"
    }

    func testInlineJSONProfileParses() throws {
        let future = Int(Date().timeIntervalSince1970) + 86_400
        let t = try PairingTicket.parse(text: Self.profile(expiresAt: future))
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
        XCTAssertEqual(t.code, "abc123XYZ")
        XCTAssertEqual(t.domain, "panel.example.com")
        XCTAssertFalse(t.insecureTLS)
    }

    func testProfileFileViaFileURLParses() throws {
        let future = Int(Date().timeIntervalSince1970) + 86_400
        let url = try writeProfile(Self.profile(insecure: true, expiresAt: future))
        let t = try PairingTicket.parse(url: url)
        XCTAssertTrue(t.insecureTLS)
        XCTAssertEqual(t.code, "abc123XYZ")
    }

    func testExpiredProfileThrowsExpired() throws {
        let past = Int(Date().timeIntervalSince1970) - 3_600
        let url = try writeProfile(Self.profile(expiresAt: past))
        XCTAssertThrowsError(try PairingTicket.parse(url: url)) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .expired)
        }
    }

    func testZeroOrMissingExpiresAtIsNotExpired() throws {
        // expires_at=0 与缺省都表示「不过期」(解析器判 exp > 0 才比较)
        let zero = try writeProfile(Self.profile(expiresAt: 0), name: "zero.zpconnect")
        XCTAssertEqual(try PairingTicket.parse(url: zero).code, "abc123XYZ")
        let none = try writeProfile(Self.profile(expiresAt: nil), name: "none.zpconnect")
        XCTAssertEqual(try PairingTicket.parse(url: none).code, "abc123XYZ")
    }

    func testMalformedOrIncompleteProfileThrowsUnrecognized() throws {
        let garbage = try writeProfile("{not json at all", name: "garbage.zpconnect")
        XCTAssertThrowsError(try PairingTicket.parse(url: garbage)) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .unrecognized)
        }
        let noPanel = try writeProfile("{\"code\":\"abc\"}", name: "nopanel.zpconnect")
        XCTAssertThrowsError(try PairingTicket.parse(url: noPanel)) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .unrecognized)
        }
        let emptyCode = try writeProfile("{\"panel\":\"https://panel.example.com\",\"code\":\"\"}", name: "empty.zpconnect")
        XCTAssertThrowsError(try PairingTicket.parse(url: emptyCode)) { error in
            XCTAssertEqual(error as? PairingTicket.ParseError, .unrecognized)
        }
    }

    func testProfileDomainFallbackAndNormalization() throws {
        // domain 空串 → 回退 panel 的 host; panel 尾斜杠 → 剥净
        let url = try writeProfile(Self.profile(panel: "https://panel.example.com///", domain: ""))
        let t = try PairingTicket.parse(url: url)
        XCTAssertEqual(t.panelURL, "https://panel.example.com")
        XCTAssertEqual(t.domain, "panel.example.com")
    }
}

// MARK: - ByteFormatter

final class ByteFormatterTests: XCTestCase {
    func testSpeedTiers() {
        XCTAssertEqual(ByteFormatter.speed(0), "0 B/s")
        XCTAssertEqual(ByteFormatter.speed(512), "512 B/s")
        XCTAssertEqual(ByteFormatter.speed(1023), "1023 B/s")
        XCTAssertEqual(ByteFormatter.speed(1024), "1.0 KB/s")
        XCTAssertEqual(ByteFormatter.speed(1536), "1.5 KB/s")
        XCTAssertEqual(ByteFormatter.speed(1_048_576), "1.0 MB/s")
        XCTAssertEqual(ByteFormatter.speed(1_073_741_824), "1.00 GB/s")
        XCTAssertEqual(ByteFormatter.speed(5_368_709_120), "5.00 GB/s")
    }

    func testSpeedNegativeClampsToZero() {
        XCTAssertEqual(ByteFormatter.speed(-5), "0 B/s")
    }

    func testSpeedRoundingAtTierEdges() {
        // 档位下沿的取整行为钉住: 1048575 B/s 落在 KB 档, %.1f 进位成 "1024.0"
        XCTAssertEqual(ByteFormatter.speed(1_048_575), "1024.0 KB/s")
        XCTAssertEqual(ByteFormatter.speed(1_073_741_823), "1024.0 MB/s")
    }

    func testCompactSpeedTiers() {
        XCTAssertEqual(ByteFormatter.compactSpeed(0), "0K")
        XCTAssertEqual(ByteFormatter.compactSpeed(512), "0K")
        XCTAssertEqual(ByteFormatter.compactSpeed(1024), "1K")
        XCTAssertEqual(ByteFormatter.compactSpeed(2048), "2K")
        XCTAssertEqual(ByteFormatter.compactSpeed(1_048_576), "1.0M")
        XCTAssertEqual(ByteFormatter.compactSpeed(10_485_760), "10M")
        XCTAssertEqual(ByteFormatter.compactSpeed(1_073_741_824), "1.0G")
    }

    func testCompactSpeedNegativeClampsToZeroK() {
        XCTAssertEqual(ByteFormatter.compactSpeed(-100), "0K")
    }

    func testDurationNilAndFutureClampToZero() {
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        XCTAssertEqual(ByteFormatter.duration(nil, now: now), "00:00")
        // since 在未来 (时钟回拨/时区跳变) → max(0, ·) 钳制
        XCTAssertEqual(ByteFormatter.duration(now.addingTimeInterval(100), now: now), "00:00")
    }

    func testDurationFormatting() {
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        XCTAssertEqual(ByteFormatter.duration(now.addingTimeInterval(-45), now: now), "00:45")
        XCTAssertEqual(ByteFormatter.duration(now.addingTimeInterval(-61), now: now), "01:01")
        XCTAssertEqual(ByteFormatter.duration(now.addingTimeInterval(-3661), now: now), "1:01:01")
        XCTAssertEqual(ByteFormatter.duration(now.addingTimeInterval(-86_399), now: now), "23:59:59")
    }
}

// MARK: - TelemetrySnapshot

final class TelemetrySnapshotTests: XCTestCase {
    func testCombinedSpeedSumsBothDirections() {
        var s = TelemetrySnapshot()
        s.upBytesPerSec = 100
        s.downBytesPerSec = 50
        XCTAssertEqual(s.combinedSpeed, 150.0)
    }

    func testCombinedSpeedNegativeClampsToZero() {
        var s = TelemetrySnapshot()
        s.upBytesPerSec = -10
        s.downBytesPerSec = -5
        XCTAssertEqual(s.combinedSpeed, 0.0)
        s.upBytesPerSec = -10
        s.downBytesPerSec = 5
        XCTAssertEqual(s.combinedSpeed, 0.0) // 和为负 → 钳 0, 不是负速度
    }

    func testActivityLevelZeroAtAndBelowThreshold() {
        var s = TelemetrySnapshot()
        s.upBytesPerSec = 0
        XCTAssertEqual(s.activityLevel, 0.0)
        // 5242 B/s ≈ 0.004999 MB/s ≤ 0.005 → 0 (阈值下沿)
        s.upBytesPerSec = 5242
        XCTAssertEqual(s.activityLevel, 0.0)
    }

    func testActivityLevelJustAboveThresholdIsPositive() {
        var s = TelemetrySnapshot()
        s.upBytesPerSec = 5243 // 越过 0.005 MB/s 阈值 → 离开 0
        XCTAssertGreaterThan(s.activityLevel, 0.0)
        XCTAssertLessThan(s.activityLevel, 0.05)
    }

    func testActivityLevelSaturatesAtOne() {
        var s = TelemetrySnapshot()
        s.upBytesPerSec = 7 * 1_048_576 // 7 MB/s: log10(64)/1.8 ≈ 1.003 → 封顶 1.0
        XCTAssertEqual(s.activityLevel, 1.0)
        s.upBytesPerSec = 100 * 1_048_576 // 再大也钉在 1.0
        XCTAssertEqual(s.activityLevel, 1.0)
    }

    func testActivityLevelIsMonotonicAndBounded() {
        var previous = -1.0
        for i in 0...500 {
            var s = TelemetrySnapshot()
            s.upBytesPerSec = Int64(i) * 20_000
            let level = s.activityLevel
            XCTAssertGreaterThanOrEqual(level, 0.0)
            XCTAssertLessThanOrEqual(level, 1.0)
            XCTAssertGreaterThanOrEqual(level, previous) // 非降: 速度越大呼吸越亮
            previous = level
        }
    }
}

// MARK: - DeviceCredential 持久化契约

final class DeviceCredentialCodableTests: XCTestCase {
    private func sample() -> DeviceCredential {
        DeviceCredential(
            deviceId: "dev-1", secret: "sec-1",
            panelURL: "https://panel.example.com", domain: "panel.example.com",
            deviceName: "测试 Mac", insecureTLS: false, configRev: "rev-1"
        )
    }

    func testRoundTrip() throws {
        let data = try JSONEncoder().encode(sample())
        XCTAssertEqual(try JSONDecoder().decode(DeviceCredential.self, from: data), sample())
    }

    func testLiteralJSONKeysAreTheKeychainContract() throws {
        // KeychainStore 用默认 JSONEncoder 的 camelCase 键名存进钥匙串 ——
        // 这段字面 JSON 就是「用户机器上已有的数据」。改任何属性名, 这里必须红:
        // 旧凭据解码失败 → load() 返回 nil → 用户平白变成「未绑定」。
        let json = """
        {"deviceId":"dev-1","secret":"sec-1","panelURL":"https://panel.example.com","domain":"panel.example.com","deviceName":"测试 Mac","insecureTLS":false,"configRev":"rev-1"}
        """
        let c = try JSONDecoder().decode(DeviceCredential.self, from: Data(json.utf8))
        XCTAssertEqual(c.deviceId, "dev-1")
        XCTAssertEqual(c.secret, "sec-1")
        XCTAssertEqual(c.panelURL, "https://panel.example.com")
        XCTAssertEqual(c.domain, "panel.example.com")
        XCTAssertEqual(c.deviceName, "测试 Mac")
        XCTAssertFalse(c.insecureTLS)
        XCTAssertEqual(c.configRev, "rev-1")
    }

    func testSnakeCaseJSONIsRejected() throws {
        // 键名契约的反向钉: snake_case 不是钥匙串格式, 解码必须失败
        let json = """
        {"device_id":"d","secret":"s","panel_url":"p","domain":"dm","device_name":"n","insecure_tls":false,"config_rev":"r"}
        """
        XCTAssertThrowsError(try JSONDecoder().decode(DeviceCredential.self, from: Data(json.utf8)))
    }

    func testDeviceIdFormsAValidSubscriptionURL() throws {
        // PanelClient.swift:105 用裸插值拼订阅 URL: "\(panelURL)/c/sub/\(deviceId)?..."。
        // 钉当前字母数字 deviceId 形态可构造 URL; 后端若改用含 # / 空格 / CJK 的
        // deviceId, URL(string:) 返回 nil → ClientError.badURL, 这里先红提醒编码。
        let c = sample()
        let base = "\(c.panelURL)/c/sub/\(c.deviceId)?format=singbox-next&rules=\(RoutingMode.smart.rawValue)"
        let url = try XCTUnwrap(URL(string: base))
        XCTAssertEqual(url.scheme, "https")
        XCTAssertEqual(url.host, "panel.example.com")
        XCTAssertEqual(url.path, "/c/sub/dev-1")
        XCTAssertEqual(url.query, "format=singbox-next&rules=smart")
        let withExit = "\(c.panelURL)/c/sub/\(c.deviceId)?format=singbox-next&rules=\(RoutingMode.smart.rawValue)&exit=\(ExitMode.entry.rawValue)"
        let exitURL = try XCTUnwrap(URL(string: withExit))
        XCTAssertEqual(exitURL.query, "format=singbox-next&rules=smart&exit=entry")
        XCTAssertNil(ExitMode.follow.queryValue)
        XCTAssertEqual(ExitMode.entry.queryValue, "entry")
    }
}

// MARK: - ConnectionPhase 状态机谓词

final class ConnectionPhaseTests: XCTestCase {
    func testIsActiveOnlyForConnectedAndReconnecting() {
        XCTAssertTrue(ConnectionPhase.connected.isActive)
        XCTAssertTrue(ConnectionPhase.reconnecting.isActive)
        let inactive: [ConnectionPhase] = [.unpaired, .disconnected, .pairing, .connecting, .disconnecting, .error("x")]
        for phase in inactive { XCTAssertFalse(phase.isActive, "\(phase)") }
    }

    func testIsBusyForTransientPhases() {
        let busy: [ConnectionPhase] = [.pairing, .connecting, .disconnecting, .reconnecting]
        for phase in busy { XCTAssertTrue(phase.isBusy, "\(phase)") }
        let idle: [ConnectionPhase] = [.unpaired, .disconnected, .connected, .error("x")]
        for phase in idle { XCTAssertFalse(phase.isBusy, "\(phase)") }
    }

    func testErrorSubtitleCarriesTheMessage() {
        XCTAssertEqual(ConnectionPhase.error("boom").subtitle, "boom")
    }
}

// MARK: - wire 枚举 rawValue

final class WireEnumTests: XCTestCase {
    func testRoutingModeRawValuesAreTheSubURLContract() throws {
        // /c/sub/{id}?rules=<rawValue> (PanelClient.swift:105) —— 改名 = 后端契约断
        XCTAssertEqual(RoutingMode.smart.rawValue, "smart")
        XCTAssertEqual(RoutingMode.precision.rawValue, "precision")
        XCTAssertEqual(RoutingMode.global.rawValue, "global")
        XCTAssertEqual(ExitMode.follow.rawValue, "follow")
        XCTAssertEqual(ExitMode.landing.rawValue, "landing")
        let data = try JSONEncoder().encode(RoutingMode.precision)
        XCTAssertEqual(try JSONDecoder().decode(RoutingMode.self, from: data), .precision)
    }

    func testTakeoverModeRawValuesRoundTrip() throws {
        XCTAssertEqual(TakeoverMode.smartProxy.rawValue, "smartProxy")
        XCTAssertEqual(TakeoverMode.enhancedTun.rawValue, "enhancedTun")
        let data = try JSONEncoder().encode(TakeoverMode.enhancedTun)
        XCTAssertEqual(try JSONDecoder().decode(TakeoverMode.self, from: data), .enhancedTun)
    }
}
