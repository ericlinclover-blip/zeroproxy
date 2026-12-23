import AppKit
import Foundation

enum AppUpdateState: Equatable {
    case idle
    case checking
    case available(version: String, downloadPath: String)
    case downloading(version: String, progress: Double)
    case verifying(version: String)
    case installing(version: String)
    case failed(String)

    var availableVersion: String? {
        switch self {
        case .available(let v, _), .downloading(let v, _), .verifying(let v), .installing(let v):
            return v
        default:
            return nil
        }
    }

    var isBusy: Bool {
        switch self {
        case .checking, .downloading, .verifying, .installing:
            return true
        default:
            return false
        }
    }
}

/// Atomic self-updater for ZeroProxy for Mac.
/// Downloads verified releases straight from the paired ZeroProxy panel (bypassing system proxy),
/// validates code signature & embedded sing-box before touching the current bundle,
/// strips quarantine attributes, swaps atomically, and relaunches seamlessly.
final class AppUpdater {
    enum UpdateError: LocalizedError {
        case badURL
        case serverError(Int, String)
        case corruptArchive
        case verificationFailed(String)

        var errorDescription: String? {
            switch self {
            case .badURL: return "更新地址无效"
            case .serverError(_, let msg): return msg
            case .corruptArchive: return "下载的更新包不完整，请重试"
            case .verificationFailed(let detail): return "更新包校验失败：\(detail)"
            }
        }
    }

    private final class TrustDelegate: NSObject, URLSessionDelegate {
        let allowInsecure: Bool
        init(allowInsecure: Bool) { self.allowInsecure = allowInsecure }

        func urlSession(
            _ session: URLSession,
            didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            if allowInsecure,
               challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
               let trust = challenge.protectionSpace.serverTrust {
                completionHandler(.useCredential, URLCredential(trust: trust))
                return
            }
            completionHandler(.performDefaultHandling, nil)
        }
    }

    static func isNewer(remote: String, local: String) -> Bool {
        let r = parseSemver(remote)
        let l = parseSemver(local)
        let count = max(r.count, l.count)
        for i in 0 ..< count {
            let rv = i < r.count ? r[i] : 0
            let lv = i < l.count ? l[i] : 0
            if rv != lv { return rv > lv }
        }
        return false
    }

    private static func parseSemver(_ raw: String) -> [Int] {
        raw.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
            .split(separator: ".")
            .map { Int($0.prefix(while: \.isNumber)) ?? 0 }
    }

    /// Downloads, extracts, and verifies the updated `.app` into a staging directory.
    /// Returns `(stagingRoot, stagedAppURL)` ready for atomic handoff.
    func downloadAndVerify(
        credential: DeviceCredential,
        downloadPath: String,
        onProgress: @escaping @Sendable (Double) -> Void
    ) async throws -> (stagingRoot: URL, stagedApp: URL) {
        let path = downloadPath.hasPrefix("/") ? downloadPath : "/\(downloadPath)"
        let urlStr = "\(credential.panelURL)\(path)?device=\(credential.deviceId)&arch=\(PanelClient.cpuArch())"
        guard let url = URL(string: urlStr) else { throw UpdateError.badURL }

        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 45
        cfg.timeoutIntervalForResource = 300
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg, delegate: TrustDelegate(allowInsecure: credential.insecureTLS), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        var req = URLRequest(url: url)
        req.setValue("Bearer \(credential.secret)", forHTTPHeaderField: "Authorization")

        let (bytes, resp) = try await session.bytes(for: req)
        if let http = resp as? HTTPURLResponse, !(200 ..< 300).contains(http.statusCode) {
            throw UpdateError.serverError(http.statusCode, "服务器返回更新下载错误 (\(http.statusCode))")
        }

        let stagingRoot = FileManager.default.temporaryDirectory
            .appendingPathComponent("ZeroProxyUpdate-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: stagingRoot, withIntermediateDirectories: true)
        let zipURL = stagingRoot.appendingPathComponent("ZeroProxy-update.zip")
        FileManager.default.createFile(atPath: zipURL.path, contents: nil)
        let fh = try FileHandle(forWritingTo: zipURL)

        let expected = max(resp.expectedContentLength, 1)
        var received: Int64 = 0
        var buf = Data()
        buf.reserveCapacity(65536)
        var lastReport = Date.distantPast

        do {
            for try await byte in bytes {
                buf.append(byte)
                if buf.count >= 65536 {
                    try fh.write(contentsOf: buf)
                    received += Int64(buf.count)
                    buf.removeAll(keepingCapacity: true)
                    let now = Date()
                    if now.timeIntervalSince(lastReport) >= 0.08 {
                        lastReport = now
                        let frac = resp.expectedContentLength > 0
                            ? min(0.99, Double(received) / Double(expected))
                            : 0.5
                        onProgress(frac)
                    }
                }
            }
            if !buf.isEmpty {
                try fh.write(contentsOf: buf)
                received += Int64(buf.count)
            }
            try fh.close()
        } catch {
            try? fh.close()
            try? FileManager.default.removeItem(at: stagingRoot)
            throw error
        }
        onProgress(1.0)

        // Verify ZIP magic bytes
        guard let head = try? FileHandle(forReadingFrom: zipURL).read(upToCount: 4),
              head == Data([0x50, 0x4B, 0x03, 0x04]) else {
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.corruptArchive
        }

        // Unpack using macOS native ditto (preserves signatures & resource forks)
        let unpackDir = stagingRoot.appendingPathComponent("unpack", isDirectory: true)
        try FileManager.default.createDirectory(at: unpackDir, withIntermediateDirectories: true)
        let dittoStatus = runTool("/usr/bin/ditto", args: ["-xk", zipURL.path, unpackDir.path])
        guard dittoStatus == 0 else {
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.corruptArchive
        }

        let stagedApp = unpackDir.appendingPathComponent("ZeroProxy.app")
        guard FileManager.default.fileExists(atPath: stagedApp.path) else {
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("压缩包中缺少 ZeroProxy.app")
        }

        // Verify code signature & embedded sing-box health before replacing running app
        if runTool("/usr/bin/codesign", args: ["--verify", "--deep", stagedApp.path]) != 0 {
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("签名完整性未通过")
        }
        let sbBin = stagedApp.appendingPathComponent("Contents/Resources/bin/sing-box")
        if runTool(sbBin.path, args: ["version"]) != 0 {
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("内嵌核心异常")
        }

        return (stagingRoot, stagedApp)
    }

    /// Resolves the best writable target `.app` destination (in-place when possible; `/Applications` if launched from a read-only DMG).
    func resolveInstallDestination() -> URL {
        let current = Bundle.main.bundleURL
        let fm = FileManager.default
        if current.pathExtension == "app",
           !current.path.hasPrefix("/Volumes/"),
           fm.isWritableFile(atPath: current.deletingLastPathComponent().path) {
            return current
        }
        let sysApps = URL(fileURLWithPath: "/Applications", isDirectory: true)
        if fm.isWritableFile(atPath: sysApps.path) {
            return sysApps.appendingPathComponent("ZeroProxy.app")
        }
        let userApps = fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications", isDirectory: true)
        try? fm.createDirectory(at: userApps, withIntermediateDirectories: true)
        return userApps.appendingPathComponent("ZeroProxy.app")
    }

    /// Launches a detached swap script that waits for the current PID to exit,
    /// atomically replaces `ZeroProxy.app`, clears quarantine attributes, and relaunches it.
    func launchAtomicSwapAndRelaunch(stagingRoot: URL, stagedApp: URL) throws {
        let target = resolveInstallDestination()
        let pid = ProcessInfo.processInfo.processIdentifier
        let scriptURL = stagingRoot.appendingPathComponent("swap.sh")
        let script = """
        #!/usr/bin/env bash
        set -euo pipefail
        OLD_PID=\(pid)
        SRC=\(shellQuote(stagedApp.path))
        DST=\(shellQuote(target.path))
        STAGE=\(shellQuote(stagingRoot.path))
        BAK="${DST}.zp-backup-$$"

        for _ in $(seq 1 100); do
          if ! kill -0 "$OLD_PID" 2>/dev/null; then
            break
          fi
          sleep 0.1
        done

        mkdir -p "$(dirname "$DST")"
        if [[ -d "$DST" ]]; then
          mv "$DST" "$BAK"
        fi
        if mv "$SRC" "$DST"; then
          rm -rf "$BAK"
        else
          [[ -d "$BAK" ]] && mv "$BAK" "$DST" || true
          exit 1
        fi

        xattr -dr com.apple.quarantine "$DST" >/dev/null 2>&1 || true
        LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        [[ -x "$LSREG" ]] && "$LSREG" -f "$DST" >/dev/null 2>&1 || true
        open -n "$DST"
        rm -rf "$STAGE"
        """
        try script.write(to: scriptURL, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: scriptURL.path)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/nohup")
        proc.arguments = ["/bin/bash", scriptURL.path]
        proc.standardInput = FileHandle.nullDevice
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try proc.run()
    }

    private func runTool(_ path: String, args: [String]) -> Int32 {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: path)
        proc.arguments = args
        proc.standardOutput = Pipe()
        proc.standardError = Pipe()
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus
        } catch {
            return -1
        }
    }

    private func shellQuote(_ s: String) -> String {
        "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}
