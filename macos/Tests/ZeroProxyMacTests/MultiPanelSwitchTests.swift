import XCTest
@testable import ZeroProxyMac

final class MultiPanelSwitchTests: XCTestCase {
    func testIncomingTicketDeduplicatorPreventsDoubleDeliveryAcrossAppDelegateAndOnOpenURL() throws {
        var dedup = IncomingTicketDeduplicator(window: 10.0)
        let t0 = Date(timeIntervalSince1970: 1_700_000_000)

        let hkTicket = try PairingTicket.parse(
            url: URL(string: "zeroproxy://pair?panel=https://hk.i3.pub/panel&code=CODE_HK_1&insecure=0")!
        )
        let usTicket = try PairingTicket.parse(
            url: URL(string: "zeroproxy://pair?panel=https://us.i3.pub/panel&code=CODE_US_1&insecure=0")!
        )
        let hkTicket2 = try PairingTicket.parse(
            url: URL(string: "zeroproxy://pair?panel=https://hk.i3.pub/panel&code=CODE_HK_2&insecure=0")!
        )

        // First arrival accepted; duplicate within 10s (e.g. .onOpenURL + application(_:open:)) ignored
        XCTAssertTrue(dedup.shouldAccept(hkTicket, now: t0))
        XCTAssertFalse(dedup.shouldAccept(hkTicket, now: t0.addingTimeInterval(0.2)))
        XCTAssertFalse(dedup.shouldAccept(hkTicket, now: t0.addingTimeInterval(9.9)))

        // Bidirectional switch to US panel or a fresh pair code on HK is accepted immediately
        XCTAssertTrue(dedup.shouldAccept(usTicket, now: t0.addingTimeInterval(1.0)))
        XCTAssertTrue(dedup.shouldAccept(hkTicket2, now: t0.addingTimeInterval(2.0)))

        // Same ticket accepted again once the dedup window expires
        XCTAssertTrue(dedup.shouldAccept(hkTicket, now: t0.addingTimeInterval(10.5)))
    }

    func testHeartbeatCredentialGuardRejectsStalePanelResponses() {
        // Active panel matches both generation and deviceId
        XCTAssertTrue(HeartbeatCredentialGuard.matches(
            sentGeneration: 3,
            sentDeviceId: "dv-hk-001",
            currentGeneration: 3,
            currentDeviceId: "dv-hk-001"
        ))

        // In-flight US heartbeat finishing after switch to HK must be discarded
        XCTAssertFalse(HeartbeatCredentialGuard.matches(
            sentGeneration: 2,
            sentDeviceId: "dv-us-001",
            currentGeneration: 3,
            currentDeviceId: "dv-hk-001"
        ))

        // Same generation but different deviceId rejected
        XCTAssertFalse(HeartbeatCredentialGuard.matches(
            sentGeneration: 3,
            sentDeviceId: "dv-us-001",
            currentGeneration: 3,
            currentDeviceId: "dv-hk-001"
        ))

        // Unpaired state (nil deviceId) rejected
        XCTAssertFalse(HeartbeatCredentialGuard.matches(
            sentGeneration: 3,
            sentDeviceId: "dv-hk-001",
            currentGeneration: 3,
            currentDeviceId: nil
        ))
    }

    func testPerPanelSyncStateResetsCleanly() {
        var state = PerPanelSyncState(
            lastStructuralRev: "rev-us-123",
            lastAppliedHintEpoch: 9,
            lastEffectiveExit: "entry",
            lastDefaultChain: "ZeroProxy 链式 · 美国",
            lastHasChain: true,
            pendingExitPush: "entry"
        )
        XCTAssertNotEqual(state, PerPanelSyncState())
        state = PerPanelSyncState()
        XCTAssertEqual(state.lastStructuralRev, "")
        XCTAssertEqual(state.lastAppliedHintEpoch, 0)
        XCTAssertEqual(state.lastEffectiveExit, "")
        XCTAssertEqual(state.lastDefaultChain, "")
        XCTAssertFalse(state.lastHasChain)
        XCTAssertNil(state.pendingExitPush)
    }

    func testSwitchAndRollbackStringsBilingualAndInformative() {
        for lang in [ZPLang.zh, ZPLang.en] {
            let s = ZPStrings(lang: lang)
            XCTAssertTrue(s.switchingPanel("hk.i3.pub").contains("hk.i3.pub"))
            let kept = s.switchFailedKept(target: "hk.i3.pub", kept: "us.i3.pub", reason: "bad config")
            XCTAssertTrue(kept.contains("hk.i3.pub"))
            XCTAssertTrue(kept.contains("us.i3.pub"))
            XCTAssertTrue(kept.contains("bad config"))
            let rb = s.switchFailedRolledBack(target: "hk.i3.pub", restored: "us.i3.pub", reason: "port busy")
            XCTAssertTrue(rb.contains("hk.i3.pub"))
            XCTAssertTrue(rb.contains("us.i3.pub"))
            XCTAssertTrue(rb.contains("port busy"))
            let rbDisc = s.switchFailedRollbackDisconnected(target: "hk.i3.pub", restored: "us.i3.pub", reason: "timeout")
            XCTAssertTrue(rbDisc.contains("hk.i3.pub"))
            XCTAssertTrue(rbDisc.contains("us.i3.pub"))
            XCTAssertFalse(s.errSwitchBusy.isEmpty)
        }
    }

    func testSingBoxEnginePatchConfigPreservesAcyclicChainedOutbounds() throws {
        let engine = SingBoxEngine()
        let rawObj: [String: Any] = [
            "outbounds": [
                ["type": "direct", "tag": "direct"],
                ["type": "trojan", "tag": "ZeroProxy Trojan", "server": "hk.i3.pub", "server_port": 8444, "password": "pw"],
                ["type": "vless", "tag": "ZeroProxy 链式 · 美国", "server": "hk.i3.pub", "server_port": 31001, "uuid": "11111111-1111-1111-1111-111111111111"],
                ["type": "urltest", "tag": "♻️ 自动选择", "outbounds": ["ZeroProxy Trojan"]],
                ["type": "selector", "tag": "🚪 入口服务器", "outbounds": ["♻️ 自动选择", "ZeroProxy Trojan", "direct"], "default": "♻️ 自动选择"],
                ["type": "selector", "tag": "🌍 落地节点", "outbounds": ["ZeroProxy 链式 · 美国", "🚪 入口服务器"], "default": "ZeroProxy 链式 · 美国"],
                ["type": "selector", "tag": "🚀 节点选择", "outbounds": ["ZeroProxy 链式 · 美国", "🚪 入口服务器", "🌍 落地节点", "♻️ 自动选择", "ZeroProxy Trojan", "direct"], "default": "ZeroProxy 链式 · 美国"],
            ],
            "route": [
                "rules": [["action": "sniff"]],
                "final": "🚀 节点选择",
            ],
        ]
        let raw = try JSONSerialization.data(withJSONObject: rawObj)
        let patched = try engine.patchConfig(raw, panelHost: "hk.i3.pub", takeover: .smartProxy, secretOverride: "preflight-test")
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: patched) as? [String: Any])
        let outbounds = try XCTUnwrap(obj["outbounds"] as? [[String: Any]])
        let select = try XCTUnwrap(outbounds.first { ($0["tag"] as? String) == "🚀 节点选择" })
        let landing = try XCTUnwrap(outbounds.first { ($0["tag"] as? String) == "🌍 落地节点" })
        XCTAssertEqual(select["default"] as? String, "ZeroProxy 链式 · 美国")
        let landingMembers = try XCTUnwrap(landing["outbounds"] as? [String])
        XCTAssertFalse(landingMembers.contains("🚀 节点选择"), "G_LANDING must not reference G_SELECT (circular dependency)")
    }
}
