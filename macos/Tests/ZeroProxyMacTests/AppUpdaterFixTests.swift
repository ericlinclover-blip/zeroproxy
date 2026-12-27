import Foundation
import XCTest
@testable import ZeroProxyMac

final class AppUpdaterFixTests: XCTestCase {
    private func makeFakeApp(version: String, bundleID: String = "ai.inco.zeroproxy") throws -> URL {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("ZPUpdaterTest-\(UUID().uuidString)", isDirectory: true)
        let contentsDir = root.appendingPathComponent("ZeroProxy.app/Contents", isDirectory: true)
        try FileManager.default.createDirectory(at: contentsDir, withIntermediateDirectories: true)
        let plist: [String: Any] = [
            "CFBundleIdentifier": bundleID,
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: contentsDir.appendingPathComponent("Info.plist"))
        return root.appendingPathComponent("ZeroProxy.app", isDirectory: true)
    }

    func testValidateStagedBundleRejectsMismatchedOrOlderVersion() throws {
        let oldApp = try makeFakeApp(version: "1.3.15")
        defer { try? FileManager.default.removeItem(at: oldApp.deletingLastPathComponent()) }

        // 期望 1.3.16 但下载到了 1.3.15 → 必须拒绝并给出人话错误
        let mismatch = AppUpdater.validateStagedBundle(
            at: oldApp,
            expectedVersion: "1.3.16",
            currentVersion: "1.3.15",
            expectedBundleID: "ai.inco.zeroproxy"
        )
        switch mismatch {
        case .success(let ver):
            XCTFail("Expected mismatch failure, got success v\(ver)")
        case .failure(let err):
            let desc = err.localizedDescription
            XCTAssertTrue(desc.contains("1.3.16"), desc)
            XCTAssertTrue(desc.contains("1.3.15"), desc)
        }

        // 未传 expectedVersion 但包版本不高于当前版本 → 同样拒绝回退
        let sameVer = AppUpdater.validateStagedBundle(
            at: oldApp,
            expectedVersion: nil,
            currentVersion: "1.3.15",
            expectedBundleID: "ai.inco.zeroproxy"
        )
        if case .success = sameVer {
            XCTFail("Expected non-newer version rejection")
        }

        // 正确新版本 1.3.16 → 校验通过
        let newApp = try makeFakeApp(version: "1.3.16")
        defer { try? FileManager.default.removeItem(at: newApp.deletingLastPathComponent()) }
        let ok = AppUpdater.validateStagedBundle(
            at: newApp,
            expectedVersion: "1.3.16",
            currentVersion: "1.3.15",
            expectedBundleID: "ai.inco.zeroproxy"
        )
        switch ok {
        case .success(let ver):
            XCTAssertEqual(ver, "1.3.16")
        case .failure(let err):
            XCTFail("Unexpected failure: \(err.localizedDescription)")
        }
    }

    func testBuildSwapScriptLogsToUpdaterLogAndPassesBashSyntax() throws {
        let script = AppUpdater.buildSwapScript(
            pid: 99999,
            stagedAppPath: "/tmp/stage/ZeroProxy.app",
            targetPath: "/Applications/ZeroProxy.app",
            stagingRootPath: "/tmp/stage",
            logFilePath: "/tmp/zp-updater.log",
            expectedVersion: "1.3.16"
        )
        XCTAssertTrue(script.contains("exec >> \"$LOG_FILE\" 2>&1"))
        XCTAssertTrue(script.contains("PRE_VER="))
        XCTAssertTrue(script.contains("POST_VER="))
        XCTAssertTrue(script.contains("WANT_VER='1.3.16'"))
        XCTAssertTrue(script.contains("/usr/bin/ditto \"$SRC\" \"$DST\""))

        // 真实 bash -n 语法校验
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = ["-n"]
        let pipe = Pipe()
        proc.standardInput = pipe
        try proc.run()
        pipe.fileHandleForWriting.write(Data(script.utf8))
        pipe.fileHandleForWriting.closeFile()
        proc.waitUntilExit()
        XCTAssertEqual(proc.terminationStatus, 0)
    }

    func testMacAppReleaseInfoReadyFlagSemantics() throws {
        let unready = try JSONDecoder().decode(
            MacAppReleaseInfo.self,
            from: Data(#"{"ready":false,"version":"","reason":"新版安装包尚未同步"}"#.utf8)
        )
        XCTAssertFalse(unready.isReadyForUpdate)
        XCTAssertEqual(unready.reason, "新版安装包尚未同步")

        let ready = try JSONDecoder().decode(
            MacAppReleaseInfo.self,
            from: Data(#"{"ready":true,"version":"1.3.16","download_path":"/c/mac/app/download"}"#.utf8)
        )
        XCTAssertTrue(ready.isReadyForUpdate)

        let legacy = try JSONDecoder().decode(
            MacAppReleaseInfo.self,
            from: Data(#"{"version":"1.3.16"}"#.utf8)
        )
        XCTAssertTrue(legacy.isReadyForUpdate)
    }

    func testUpdaterLogAppendsToFile() throws {
        let tmpLog = FileManager.default.temporaryDirectory
            .appendingPathComponent("zp-updater-\(UUID().uuidString).log")
        defer { try? FileManager.default.removeItem(at: tmpLog) }

        AppUpdater.log("check url=https://example.invalid ver=1.3.16", to: tmpLog)
        let text = try String(contentsOf: tmpLog, encoding: .utf8)
        XCTAssertTrue(text.contains("[updater] check url=https://example.invalid ver=1.3.16"), text)
    }
}
