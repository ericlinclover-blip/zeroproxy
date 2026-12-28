import Foundation
import XCTest
@testable import ZeroProxyMac

final class Wave2BMacP1Tests: XCTestCase {
    // P1-10: patchConfig 必须保留 AI 中央大脑在 🚀 节点选择 中指定的默认节点
    func testPatchConfigPreservesPreferredDefaultAndFallsBackWhenEmpty() throws {
        let engine = SingBoxEngine()

        // 1. 服务端已指定 AI 首选节点 Trojan -> 必须保留, 不得覆写为 ♻️ 自动选择
        let withPreferred: [String: Any] = [
            "outbounds": [
                ["type": "urltest", "tag": "♻️ 自动选择", "outbounds": ["Trojan", "Reality"]],
                ["type": "selector", "tag": "🚀 节点选择", "outbounds": ["♻️ 自动选择", "Trojan", "Reality", "direct"], "default": "Trojan"],
            ],
            "route": ["rules": []],
        ]
        let raw1 = try JSONSerialization.data(withJSONObject: withPreferred)
        let patched1 = try engine.patchConfig(raw1, panelHost: "us.i3.pub", takeover: .smartProxy)
        let obj1 = try XCTUnwrap(JSONSerialization.jsonObject(with: patched1) as? [String: Any])
        let outbounds1 = try XCTUnwrap(obj1["outbounds"] as? [[String: Any]])
        let select1 = try XCTUnwrap(outbounds1.first { ($0["tag"] as? String) == "🚀 节点选择" })
        XCTAssertEqual(select1["default"] as? String, "Trojan")

        // 2. 服务端未给 default 时回退到 ♻️ 自动选择
        let withoutDefault: [String: Any] = [
            "outbounds": [
                ["type": "urltest", "tag": "♻️ 自动选择", "outbounds": ["Reality"]],
                ["type": "selector", "tag": "🚀 节点选择", "outbounds": ["♻️ 自动选择", "Reality", "direct"]],
            ],
            "route": ["rules": []],
        ]
        let raw2 = try JSONSerialization.data(withJSONObject: withoutDefault)
        let patched2 = try engine.patchConfig(raw2, panelHost: "us.i3.pub", takeover: .smartProxy)
        let obj2 = try XCTUnwrap(JSONSerialization.jsonObject(with: patched2) as? [String: Any])
        let outbounds2 = try XCTUnwrap(obj2["outbounds"] as? [[String: Any]])
        let select2 = try XCTUnwrap(outbounds2.first { ($0["tag"] as? String) == "🚀 节点选择" })
        XCTAssertEqual(select2["default"] as? String, "♻️ 自动选择")
    }

    // 1.14: patchConfig 必须原样透传服务端 http_clients + route.default_http_client
    // (Mac 无顶层白名单, 曾靠透传侥幸通过; 此钉防未来加白名单时漏放行)。
    func testPatchConfigPreservesSingBox14HTTPClients() throws {
        let engine = SingBoxEngine()
        let raw = try JSONSerialization.data(withJSONObject: [
            "http_clients": [["tag": "bootstrap-direct"]],
            "route": ["default_http_client": "bootstrap-direct", "rules": []],
            "outbounds": [],
        ])
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: try engine.patchConfig(raw, panelHost: "", takeover: .smartProxy)) as? [String: Any])
        XCTAssertEqual((obj["http_clients"] as? [[String: Any]])?.first?["tag"] as? String, "bootstrap-direct")
        XCTAssertEqual((obj["route"] as? [String: Any])?["default_http_client"] as? String, "bootstrap-direct")
    }

    // P1-22: TUN 与普通模式分离 cache_file 路径; isSingBoxCommand 防 PID 复用误杀
    func testTunSeparatesCachePathAndValidatesProcessCommand() throws {
        let engine = SingBoxEngine()
        let raw = try JSONSerialization.data(withJSONObject: ["outbounds": [], "route": ["rules": []]])

        let normalData = try engine.patchConfig(raw, panelHost: "", takeover: .smartProxy)
        let tunData = try engine.patchConfig(raw, panelHost: "", takeover: .enhancedTun)
        let normalObj = try XCTUnwrap(JSONSerialization.jsonObject(with: normalData) as? [String: Any])
        let tunObj = try XCTUnwrap(JSONSerialization.jsonObject(with: tunData) as? [String: Any])
        let normalCache = ((normalObj["experimental"] as? [String: Any])?["cache_file"] as? [String: Any])?["path"] as? String
        let tunCache = ((tunObj["experimental"] as? [String: Any])?["cache_file"] as? [String: Any])?["path"] as? String
        XCTAssertNotNil(normalCache)
        XCTAssertNotNil(tunCache)
        XCTAssertNotEqual(normalCache, tunCache)
        XCTAssertTrue(tunCache?.hasSuffix("singbox-tun-cache.db") == true)

        XCTAssertTrue(SingBoxEngine.isSingBoxCommand("/Applications/ZeroProxy.app/Contents/Resources/bin/sing-box"))
        XCTAssertTrue(SingBoxEngine.isSingBoxCommand("sing-box"))
        XCTAssertFalse(SingBoxEngine.isSingBoxCommand("/usr/sbin/sshd"))
        XCTAssertFalse(SingBoxEngine.isSingBoxCommand(""))
    }

    // P1-26: 流量 WebSocket 退避递增 1s -> 2s -> 5s (不再每次重连清零卡死 1s)
    func testTrafficReconnectBackoffEscalates() {
        let s1 = SingBoxEngine.nextTrafficBackoff(attempt: 0)
        XCTAssertEqual(s1.nextAttempt, 1)
        XCTAssertEqual(s1.delay, 1.0, accuracy: 0.001)

        let s2 = SingBoxEngine.nextTrafficBackoff(attempt: s1.nextAttempt)
        XCTAssertEqual(s2.nextAttempt, 2)
        XCTAssertEqual(s2.delay, 2.0, accuracy: 0.001)

        let s3 = SingBoxEngine.nextTrafficBackoff(attempt: s2.nextAttempt)
        XCTAssertEqual(s3.nextAttempt, 3)
        XCTAssertEqual(s3.delay, 5.0, accuracy: 0.001)

        let s4 = SingBoxEngine.nextTrafficBackoff(attempt: s3.nextAttempt)
        XCTAssertEqual(s4.nextAttempt, 3)
        XCTAssertEqual(s4.delay, 5.0, accuracy: 0.001)
    }

    // P1-29: 自更新 downloadPath 校验、SHA-256 与 swap.sh 超时中止守卫
    func testUpdaterPathValidationSha256AndSwapTimeoutAbort() {
        XCTAssertTrue(AppUpdater.isValidDownloadPath("/c/mac/app/download"))
        XCTAssertFalse(AppUpdater.isValidDownloadPath("https://evil.example/a.zip"))
        XCTAssertFalse(AppUpdater.isValidDownloadPath("/c/mac/../../etc/passwd"))
        XCTAssertFalse(AppUpdater.isValidDownloadPath("/api/other"))
        XCTAssertFalse(AppUpdater.isValidDownloadPath("/c/mac/app/download\n--evil"))

        let digest = AppUpdater.sha256Hex(of: Data("zeroproxy".utf8))
        XCTAssertEqual(digest.count, 64)

        let swap = AppUpdater.buildSwapScript(
            pid: 4242,
            stagedAppPath: "/tmp/stage/ZeroProxy.app",
            targetPath: "/Applications/ZeroProxy.app",
            stagingRootPath: "/tmp/stage"
        )
        XCTAssertTrue(swap.contains("if kill -0 \"$OLD_PID\" 2>/dev/null; then"))
        XCTAssertTrue(swap.contains("exit 1"))
    }

    // Phase A: Clash API 每节点聚合延迟/失败率提取 + HeartbeatReply structural_rev / ai_hint 解码
    func testPhaseANodeMetricsExtractionAndAiHintDecode() throws {
        let proxies: [String: [String: Any]] = [
            "🚀 节点选择": ["type": "Selector", "now": "♻️ 自动选择", "all": ["♻️ 自动选择", "VLESS Reality", "Hysteria 2", "direct"]],
            "♻️ 自动选择": ["type": "URLTest", "now": "VLESS Reality", "all": ["VLESS Reality", "Hysteria 2"]],
            "VLESS Reality": ["type": "VLESS", "history": [["delay": 180], ["delay": 0], ["delay": 210]]],
            "Hysteria 2": ["type": "Hysteria2", "history": [["delay": 62], ["delay": 58]]],
            "direct": ["type": "Direct", "history": []],
        ]
        let snap = SingBoxEngine.extractNodeMetrics(from: proxies)
        XCTAssertEqual(snap.activeNode, "VLESS Reality")
        XCTAssertEqual(snap.activeLatencyMs, 210)
        XCTAssertEqual(snap.metrics.count, 2)
        let hy = try XCTUnwrap(snap.metrics.first { $0.node == "Hysteria 2" })
        XCTAssertEqual(hy.delayMs, 58)
        XCTAssertEqual(hy.okCount, 2)
        XCTAssertEqual(hy.failCount, 0)
        XCTAssertEqual(hy.failRate ?? -1, 0.0, accuracy: 0.0001)
        XCTAssertFalse(hy.active)

        let rawReply = """
        {"desired":true,"rev":"1111222233334444","structural_rev":"aaaabbbbccccdddd","ai_hint":{"epoch":3,"enabled":true,"mode":"manual","node_id":"hysteria2","targets":{"🚀 节点选择":"Hysteria 2"},"fallback_order":["Hysteria 2","VLESS Reality"],"reason":"TCP retrans","zero_drop":true}}
        """
        let decoded = try JSONDecoder().decode(HeartbeatReply.self, from: Data(rawReply.utf8))
        XCTAssertEqual(decoded.structural_rev, "aaaabbbbccccdddd")
        XCTAssertEqual(decoded.ai_hint?.epoch, 3)
        XCTAssertEqual(decoded.ai_hint?.enabled, true)
        XCTAssertEqual(decoded.ai_hint?.targets?["🚀 节点选择"], "Hysteria 2")
        XCTAssertEqual(decoded.ai_hint?.zero_drop, true)
    }

    func testChainLandingExtractionAndTunDnsFallback() throws {
        let landing = SingBoxEngine.extractActiveLanding(from: [
            "🌍 落地节点": ["now": "🌐 链式落地池"],
            "🌐 链式落地池": ["now": "ZeroProxy 链式 · 美国"],
            "ZeroProxy 链式 · 美国": ["type": "VLESS"],
        ])
        XCTAssertEqual(landing, "ZeroProxy 链式 · 美国")

        let engine = SingBoxEngine()
        let rawObj: [String: Any] = [
            "outbounds": [
                ["type": "selector", "tag": "🚀 节点选择", "outbounds": ["ZeroProxy VLESS Reality"]],
                ["type": "selector", "tag": "🤖 AI 服务", "outbounds": ["🌍 落地节点"]],
                ["type": "selector", "tag": "🌍 落地节点", "outbounds": ["ZeroProxy 链式 · 美国", "🚀 节点选择"]],
                ["type": "direct", "tag": "direct"],
            ],
            "route": ["rules": [["action": "sniff"]]],
        ]
        let raw = try JSONSerialization.data(withJSONObject: rawObj)
        let patched = try engine.patchConfig(raw, panelHost: "panel.example.com", takeover: .enhancedTun)
        let doc = try XCTUnwrap(JSONSerialization.jsonObject(with: patched) as? [String: Any])
        let dns = try XCTUnwrap(doc["dns"] as? [String: Any])
        let servers = try XCTUnwrap(dns["servers"] as? [[String: Any]])
        XCTAssertTrue(servers.contains { ($0["tag"] as? String) == "ai-dns" && ($0["detour"] as? String) == "🤖 AI 服务" })
        XCTAssertTrue(servers.contains { ($0["tag"] as? String) == "landing-dns" && ($0["detour"] as? String) == "🌍 落地节点" })
    }
}
