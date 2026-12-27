// Wave 2-A P0 回归单测: P0-05 (networksetup Enabled: Yes 解析)、P1-25 (空 bypass/自环/PAC)、P1-31 (ZPM1 校验和长度/hex + http/https 白名单)。
import CryptoKit
import XCTest

@testable import ZeroProxyMac

final class Wave2AMacP0Tests: XCTestCase {
    // MARK: - P0-05: networksetup 真实输出解析

    func testParseEndpointAcceptsRealNetworkSetupYesNoAndBoolVariants() {
        let realSample = """
        Enabled: Yes
        Server: 10.0.0.8
        Port: 8080
        Authenticated Proxy Enabled: 0
        """
        let ep = SystemProxyManager.parseEndpointOutput(realSample)
        XCTAssertTrue(ep.enabled)
        XCTAssertEqual(ep.server, "10.0.0.8")
        XCTAssertEqual(ep.port, "8080")

        let disabledSample = """
        Enabled: No
        Server:
        Port: 0
        Authenticated Proxy Enabled: 0
        """
        let off = SystemProxyManager.parseEndpointOutput(disabledSample)
        XCTAssertFalse(off.enabled)
        XCTAssertEqual(off.server, "")
        XCTAssertEqual(off.port, "")

        XCTAssertTrue(SystemProxyManager.parseEnabledValue("yes"))
        XCTAssertTrue(SystemProxyManager.parseEnabledValue("YES"))
        XCTAssertTrue(SystemProxyManager.parseEnabledValue("1"))
        XCTAssertTrue(SystemProxyManager.parseEnabledValue("true"))
        XCTAssertFalse(SystemProxyManager.parseEnabledValue("No"))
        XCTAssertFalse(SystemProxyManager.parseEnabledValue("0"))

        let local = SystemProxyManager.ProxyEndpoint(enabled: true, server: "127.0.0.1", port: "2080")
        XCTAssertTrue(SystemProxyManager.endpointPointsTo(local, host: "127.0.0.1", port: 2080))
        XCTAssertFalse(SystemProxyManager.endpointPointsTo(local, host: "127.0.0.1", port: 7890))
        XCTAssertFalse(SystemProxyManager.endpointPointsTo(off, host: "127.0.0.1", port: 2080))
    }

    // MARK: - P1-25: 空 bypass 用 Empty、自环 127.0.0.1:2080 过滤、PAC 解析

    func testRestoreBypassUsesEmptySentinelWhenOriginalWasEmpty() {
        XCTAssertEqual(
            SystemProxyManager.restoreBypassArgs(service: "Wi-Fi", bypass: []),
            ["-setproxybypassdomains", "Wi-Fi", "Empty"]
        )
        XCTAssertEqual(
            SystemProxyManager.restoreBypassArgs(service: "Wi-Fi", bypass: ["*.local", "10.0.0.0/8"]),
            ["-setproxybypassdomains", "Wi-Fi", "*.local", "10.0.0.0/8"]
        )
    }

    func testSanitizeSnapshotFiltersOwnLoopbackProxyOnly() {
        let own = SystemProxyManager.ProxyEndpoint(enabled: true, server: "127.0.0.1", port: "2080")
        let userLocal = SystemProxyManager.ProxyEndpoint(enabled: true, server: "127.0.0.1", port: "7890")
        let corp = SystemProxyManager.ProxyEndpoint(enabled: true, server: "proxy.corp.local", port: "3128")
        let pac = SystemProxyManager.AutoProxySnapshot(enabled: true, url: "http://proxy.corp.local/wpad.dat")
        let snap = SystemProxyManager.ServiceSnapshot(
            web: own,
            secureWeb: userLocal,
            socks: corp,
            bypass: [],
            autoProxy: pac
        )
        let cleaned = SystemProxyManager.sanitizeSnapshotForLoopback(snap, ownPort: 2080)
        XCTAssertFalse(cleaned.web.enabled)
        XCTAssertEqual(cleaned.web.server, "")
        XCTAssertTrue(cleaned.secureWeb.enabled)
        XCTAssertEqual(cleaned.secureWeb.port, "7890")
        XCTAssertTrue(cleaned.socks.enabled)
        XCTAssertEqual(cleaned.autoProxy, pac)
    }

    func testParseAutoProxyURLOutput() {
        let pacOn = """
        URL: http://corp.local/proxy.pac
        Enabled: Yes
        """
        let parsedOn = SystemProxyManager.parseAutoProxyOutput(pacOn)
        XCTAssertTrue(parsedOn.enabled)
        XCTAssertEqual(parsedOn.url, "http://corp.local/proxy.pac")

        let pacOff = """
        URL: (null)
        Enabled: No
        """
        let parsedOff = SystemProxyManager.parseAutoProxyOutput(pacOff)
        XCTAssertFalse(parsedOff.enabled)
        XCTAssertEqual(parsedOff.url, "")
    }

    // MARK: - P1-31: ZPM1 空/短/非 hex 校验和拒收 + http/https 白名单

    func testZPM1RejectsEmptyShortAndNonHexChecksums() {
        let payload = "{\"v\":1,\"p\":\"https://panel.example.com\",\"c\":\"abc123\",\"i\":0,\"d\":\"panel.example.com\"}"
        let raw = Data(payload.utf8)
        let b64 = raw.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
        let digest = SHA256.hash(data: raw).map { String(format: "%02x", $0) }.joined()

        for bad in [
            "ZPM1~\(b64)~",                         // 空校验和绕过
            "ZPM1~\(b64)~\(digest.prefix(5))",      // 短于 6 位
            "ZPM1~\(b64)~zzzzzz",                   // 非十六进制
        ] {
            XCTAssertThrowsError(try PairingTicket.parse(text: bad), "must reject: \(bad)") { err in
                XCTAssertEqual(err as? PairingTicket.ParseError, .invalidChecksum)
            }
        }
    }

    func testPanelURLWhitelistRejectsNonHttpSchemesAndControlChars() {
        let badSchemes = [
            "file://localhost/Applications/Calculator.app",
            "ssh://root@example.com",
            "smb://10.0.0.1/share",
            "javascript:alert(1)",
            "https://panel.example.com\n/evil",
        ]
        for bad in badSchemes {
            XCTAssertFalse(PairingTicket.isSafePanelURL(bad), "must reject: \(bad)")
            let encoded = bad.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? bad
            let link = "zeroproxy://pair?panel=\(encoded)&code=abc123"
            XCTAssertThrowsError(try PairingTicket.parse(text: link), "deep link must reject: \(bad)")

            let json = "{\"panel\":\"\(bad.replacingOccurrences(of: "\n", with: "\\n"))\",\"code\":\"abc123\"}"
            XCTAssertThrowsError(try PairingTicket.parse(text: json), "profile JSON must reject: \(bad)")

            let raw = Data("{\"v\":1,\"p\":\"\(bad.replacingOccurrences(of: "\n", with: "\\n"))\",\"c\":\"abc123\",\"i\":0}".utf8)
            let b64 = raw.base64EncodedString()
                .replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_")
                .replacingOccurrences(of: "=", with: "")
            let digest = SHA256.hash(data: raw).map { String(format: "%02x", $0) }.joined()
            XCTAssertThrowsError(try PairingTicket.parse(text: "ZPM1~\(b64)~\(digest.prefix(6))"), "ZPM1 must reject: \(bad)")
        }
        XCTAssertTrue(PairingTicket.isSafePanelURL("https://panel.example.com:8899"))
        XCTAssertTrue(PairingTicket.isSafePanelURL("http://127.0.0.1:8899"))
    }
}
