import AppKit
import CryptoKit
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

    /// P1-29: 自更新下载硬上限 (250 MiB), 防止恶意或异常响应打满磁盘/内存。
    static let maxDownloadBytes: Int64 = 250 * 1024 * 1024

    /// P1-29: 校验面板下发的 downloadPath, 防止路径穿越或 scheme/host 注入。
    static func isValidDownloadPath(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("/c/mac/"),
              !trimmed.contains(".."),
              !trimmed.contains("://"),
              !trimmed.contains("\\"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              trimmed.rangeOfCharacter(from: .controlCharacters) == nil else {
            return false
        }
        return true
    }

    static func sha256Hex(of data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// 持久化自更新日志路径 (`~/Library/Application Support/ZeroProxyMac/updater.log`), 便于真机排查下载/验签/替换全链路。
    static var defaultLogURL: URL {
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support", isDirectory: true)
        return appSupport
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
            .appendingPathComponent("updater.log")
    }

    private static let logLock = NSLock()
    private static let maxLogBytes: UInt64 = 1024 * 1024

    static func log(_ message: String, to fileURL: URL? = nil) {
        let url = fileURL ?? defaultLogURL
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let line = "\(fmt.string(from: Date())) [updater] \(message)\n"
        guard let data = line.data(using: .utf8) else { return }

        logLock.lock()
        defer { logLock.unlock() }
        let fm = FileManager.default
        let dir = url.deletingLastPathComponent()
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        if let attrs = try? fm.attributesOfItem(atPath: url.path),
           let size = attrs[.size] as? UInt64,
           size >= maxLogBytes {
            let rotated = url.appendingPathExtension("1")
            try? fm.removeItem(at: rotated)
            try? fm.moveItem(at: url, to: rotated)
        }
        if !fm.fileExists(atPath: url.path) {
            fm.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        if let fh = try? FileHandle(forWritingTo: url) {
            defer { try? fh.close() }
            _ = try? fh.seekToEnd()
            try? fh.write(contentsOf: data)
        }
    }

    static func normalizeVersion(_ raw: String) -> String {
        raw.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
    }

    /// 校验解压后的 ZeroProxy.app Bundle ID 与 CFBundleShortVersionString:
    /// 必须与预期版本严格一致且高于当前运行版本, 防止缓存污染或旧包导致回退循环。
    static func validateStagedBundle(
        at stagedApp: URL,
        expectedVersion: String? = nil,
        currentVersion: String? = nil,
        expectedBundleID: String = Bundle.main.bundleIdentifier ?? "ai.inco.zeroproxy"
    ) -> Result<String, UpdateError> {
        let plistURL = stagedApp.appendingPathComponent("Contents/Info.plist")
        guard let plistData = try? Data(contentsOf: plistURL),
              let plist = try? PropertyListSerialization.propertyList(from: plistData, format: nil) as? [String: Any] else {
            return .failure(.verificationFailed("无法读取更新包 Info.plist"))
        }
        if let stagedID = plist["CFBundleIdentifier"] as? String,
           stagedID != expectedBundleID && stagedID != "ai.inco.zeroproxy" {
            return .failure(.verificationFailed("应用标识不匹配 (\(stagedID))"))
        }
        let rawVersion = (plist["CFBundleShortVersionString"] as? String) ?? ""
        let stagedVersion = normalizeVersion(rawVersion)
        guard !stagedVersion.isEmpty else {
            return .failure(.verificationFailed("更新包缺少有效版本号 (CFBundleShortVersionString)"))
        }
        if let wantRaw = expectedVersion {
            let want = normalizeVersion(wantRaw)
            if !want.isEmpty && stagedVersion != want {
                return .failure(.verificationFailed("更新包版本不匹配：期望 v\(want)，实际下载到 v\(stagedVersion)，已拒绝安装"))
            }
        }
        if let curRaw = currentVersion {
            let cur = normalizeVersion(curRaw)
            if !cur.isEmpty && !isNewer(remote: stagedVersion, local: cur) {
                return .failure(.verificationFailed("更新包版本 (v\(stagedVersion)) 不高于当前版本 (v\(cur))，已拒绝回退安装"))
            }
        }
        return .success(stagedVersion)
    }

    /// Downloads, extracts, and verifies the updated `.app` into a staging directory.
    /// Enforces Ed25519 manifest signature, asset SHA-256/size, and extracted bundle version consistency.
    /// Returns `(stagingRoot, stagedAppURL)` ready for atomic handoff.
    func downloadAndVerify(
        credential: DeviceCredential,
        downloadPath: String,
        expectedSha256: String? = nil,
        manifestData: Data? = nil,
        assetName: String? = nil,
        signingMode: ReleaseSigning.SigningMode = ReleaseSigning.effectiveMode(),
        expectedVersion: String? = nil,
        currentVersion: String? = nil,
        onProgress: @escaping @Sendable (Double) -> Void
    ) async throws -> (stagingRoot: URL, stagedApp: URL) {
        let path = downloadPath.hasPrefix("/") ? downloadPath : "/\(downloadPath)"
        guard Self.isValidDownloadPath(path) else {
            Self.log("rejected invalid downloadPath=\(downloadPath)")
            throw UpdateError.badURL
        }
        let targetAsset = assetName ?? "ZeroProxy-macOS-\(PanelClient.cpuArch()).zip"
        let urlStr = "\(credential.panelURL)\(path)?device=\(credential.deviceId)&arch=\(PanelClient.cpuArch())"
        Self.log("start download url=\(urlStr) asset=\(targetAsset) expected=\(expectedVersion ?? "-") current=\(currentVersion ?? "-") mode=\(signingMode.rawValue)")

        // Wave B: 下载前即强制校对 Ed25519 签名清单 (fail-closed), 清单缺失/无效直接拒绝
        if case .failure(let sigErr) = ReleaseSigning.preflight(
            manifestData: manifestData,
            assetName: targetAsset,
            mode: signingMode
        ) {
            Self.log("preflight signing failed: \(sigErr.localizedDescription)")
            throw UpdateError.verificationFailed(sigErr.localizedDescription)
        }
        Self.log("preflight signing ok (asset=\(targetAsset) mode=\(signingMode.rawValue))")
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
            Self.log("download HTTP error status=\(http.statusCode) url=\(urlStr)")
            throw UpdateError.serverError(http.statusCode, "服务器返回更新下载错误 (\(http.statusCode))")
        }
        if resp.expectedContentLength > Self.maxDownloadBytes {
            Self.log("download rejected: expectedContentLength=\(resp.expectedContentLength) exceeds limit")
            throw UpdateError.verificationFailed("更新包体积超出上限")
        }

        let stagingRoot = FileManager.default.temporaryDirectory
            .appendingPathComponent("ZeroProxyUpdate-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: stagingRoot, withIntermediateDirectories: true)
        let zipURL = stagingRoot.appendingPathComponent("ZeroProxy-update.zip")
        FileManager.default.createFile(atPath: zipURL.path, contents: nil)
        let fh = try FileHandle(forWritingTo: zipURL)

        let expected = max(resp.expectedContentLength, 1)
        var received: Int64 = 0
        var hasher = SHA256()
        var buf = Data()
        buf.reserveCapacity(65536)
        var lastReport = Date.distantPast

        do {
            for try await byte in bytes {
                buf.append(byte)
                if buf.count >= 65536 {
                    received += Int64(buf.count)
                    if received > Self.maxDownloadBytes {
                        throw UpdateError.verificationFailed("更新包体积超出 250 MB 上限")
                    }
                    hasher.update(data: buf)
                    try fh.write(contentsOf: buf)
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
                received += Int64(buf.count)
                if received > Self.maxDownloadBytes {
                    throw UpdateError.verificationFailed("更新包体积超出 250 MB 上限")
                }
                hasher.update(data: buf)
                try fh.write(contentsOf: buf)
            }
            try fh.close()
        } catch {
            try? fh.close()
            try? FileManager.default.removeItem(at: stagingRoot)
            Self.log("download stream failed: \(error.localizedDescription)")
            throw error
        }
        onProgress(1.0)

        // Wave B: 下载后强制核对 Ed25519 签名清单与资产实际 SHA-256 / 大小
        let actualSha = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        Self.log("downloaded bytes=\(received) sha256=\(actualSha)")
        if case .failure(let sigErr) = ReleaseSigning.verifyAsset(
            manifestData: manifestData,
            assetName: targetAsset,
            actualSha256: actualSha,
            actualSize: received,
            mode: signingMode
        ) {
            Self.log("Ed25519 asset verify failed: \(sigErr.localizedDescription)")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed(sigErr.localizedDescription)
        }
        Self.log("Ed25519 asset verify ok")
        // P1-29: 若服务端另行下发了 SHA-256 摘要, 同样比对一致
        if let want = expectedSha256?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
           !want.isEmpty {
            guard want.count == 64, actualSha == want else {
                Self.log("server sha256 mismatch: expected=\(want) actual=\(actualSha)")
                try? FileManager.default.removeItem(at: stagingRoot)
                throw UpdateError.verificationFailed("SHA-256 完整性校验不匹配")
            }
        }

        // Verify ZIP magic bytes
        guard let head = try? FileHandle(forReadingFrom: zipURL).read(upToCount: 4),
              head == Data([0x50, 0x4B, 0x03, 0x04]) else {
            Self.log("invalid ZIP magic header")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.corruptArchive
        }

        // Unpack using macOS native ditto (preserves signatures & resource forks)
        let unpackDir = stagingRoot.appendingPathComponent("unpack", isDirectory: true)
        try FileManager.default.createDirectory(at: unpackDir, withIntermediateDirectories: true)
        let dittoStatus = runTool("/usr/bin/ditto", args: ["-xk", zipURL.path, unpackDir.path])
        guard dittoStatus == 0 else {
            Self.log("ditto unpack failed status=\(dittoStatus)")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.corruptArchive
        }

        let stagedApp = unpackDir.appendingPathComponent("ZeroProxy.app")
        guard FileManager.default.fileExists(atPath: stagedApp.path) else {
            Self.log("unpacked archive missing ZeroProxy.app")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("压缩包中缺少 ZeroProxy.app")
        }

        // 校验解压后 Bundle ID 与 CFBundleShortVersionString (严格匹配期望版本且高于当前版本)
        let stagedVersion: String
        switch Self.validateStagedBundle(
            at: stagedApp,
            expectedVersion: expectedVersion,
            currentVersion: currentVersion
        ) {
        case .success(let ver):
            stagedVersion = ver
            Self.log("staged bundle version verified: v\(ver)")
        case .failure(let err):
            Self.log("staged bundle validation failed: \(err.localizedDescription)")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw err
        }

        if runTool("/usr/bin/codesign", args: ["--verify", "--deep", "--strict", stagedApp.path]) != 0 {
            Self.log("codesign verify failed for v\(stagedVersion)")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("签名完整性未通过")
        }
        let sbBin = stagedApp.appendingPathComponent("Contents/Resources/bin/sing-box")
        if runTool(sbBin.path, args: ["version"]) != 0 {
            Self.log("embedded sing-box version check failed for v\(stagedVersion)")
            try? FileManager.default.removeItem(at: stagingRoot)
            throw UpdateError.verificationFailed("内嵌核心异常")
        }

        Self.log("downloadAndVerify succeeded: stagedApp=\(stagedApp.path) version=v\(stagedVersion)")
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

    /// P1-29: 构建原子替换脚本 — 10s 超时若旧进程仍存活则中止, 全程输出落盘 updater.log, 并核对替换前后版本号。
    static func buildSwapScript(
        pid: Int32,
        stagedAppPath: String,
        targetPath: String,
        stagingRootPath: String,
        logFilePath: String = AppUpdater.defaultLogURL.path,
        expectedVersion: String? = nil
    ) -> String {
        let wantVer = normalizeVersion(expectedVersion ?? "")
        return """
        #!/usr/bin/env bash
        set -euo pipefail
        OLD_PID=\(pid)
        SRC=\(shellQuote(stagedAppPath))
        DST=\(shellQuote(targetPath))
        STAGE=\(shellQuote(stagingRootPath))
        LOG_FILE=\(shellQuote(logFilePath))
        WANT_VER=\(shellQuote(wantVer))
        BAK="${DST}.zp-backup-$$"

        mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
        exec >> "$LOG_FILE" 2>&1

        ts() { date '+%Y-%m-%d %H:%M:%S'; }
        read_ver() {
          /usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$1/Contents/Info.plist" 2>/dev/null || echo "unknown"
        }

        PRE_VER="$(read_ver "$DST")"
        SRC_VER="$(read_ver "$SRC")"
        echo "$(ts) [swap] start old_pid=$OLD_PID dst=$DST pre_ver=$PRE_VER src_ver=$SRC_VER want_ver=${WANT_VER:-any}"

        for _ in $(seq 1 100); do
          if ! kill -0 "$OLD_PID" 2>/dev/null; then
            break
          fi
          sleep 0.1
        done

        # P1-29: 旧进程超时未退出时安全中止, 严禁强行覆盖运行中的二进制包
        if kill -0 "$OLD_PID" 2>/dev/null; then
          echo "$(ts) [swap] ERROR: Old ZeroProxy process ($OLD_PID) did not exit within 10s; aborting swap." >&2
          exit 1
        fi

        if [[ -n "$WANT_VER" && "$SRC_VER" != "$WANT_VER" ]]; then
          echo "$(ts) [swap] ERROR: Staged bundle version ($SRC_VER) != expected ($WANT_VER); aborting swap." >&2
          rm -rf "$STAGE"
          exit 1
        fi

        mkdir -p "$(dirname "$DST")"
        if [[ -d "$DST" ]]; then
          mv "$DST" "$BAK"
        fi
        if mv "$SRC" "$DST" 2>/dev/null || /usr/bin/ditto "$SRC" "$DST"; then
          rm -rf "$BAK"
        else
          echo "$(ts) [swap] ERROR: Failed to move or copy staged app into $DST; rolling back." >&2
          [[ -d "$BAK" ]] && mv "$BAK" "$DST" || true
          exit 1
        fi

        xattr -dr com.apple.quarantine "$DST" >/dev/null 2>&1 || true
        LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        [[ -x "$LSREG" ]] && "$LSREG" -f "$DST" >/dev/null 2>&1 || true
        POST_VER="$(read_ver "$DST")"
        echo "$(ts) [swap] replaced dst=$DST pre_ver=$PRE_VER post_ver=$POST_VER"
        if open -n "$DST"; then
          echo "$(ts) [swap] relaunched $DST (v$POST_VER)"
        else
          echo "$(ts) [swap] ERROR: open -n $DST failed" >&2
        fi
        rm -rf "$STAGE"
        """
    }

    /// Launches a detached swap script that waits for the current PID to exit,
    /// atomically replaces `ZeroProxy.app`, clears quarantine attributes, and relaunches it.
    func launchAtomicSwapAndRelaunch(stagingRoot: URL, stagedApp: URL, expectedVersion: String? = nil) throws {
        let target = resolveInstallDestination()
        let pid = ProcessInfo.processInfo.processIdentifier
        let scriptURL = stagingRoot.appendingPathComponent("swap.sh")
        let logURL = Self.defaultLogURL
        let script = Self.buildSwapScript(
            pid: pid,
            stagedAppPath: stagedApp.path,
            targetPath: target.path,
            stagingRootPath: stagingRoot.path,
            logFilePath: logURL.path,
            expectedVersion: expectedVersion
        )
        try script.write(to: scriptURL, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: scriptURL.path)

        let proc = Process()
        // GUI 进程无控制终端, nohup 分离会失败; 直接 bash 后台子进程即可存活;
        // 脚本内部 exec >> updater.log 2>&1 保留完整替换日志。
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [scriptURL.path]
        proc.standardInput = FileHandle.nullDevice
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try proc.run()
        Self.log("launched swap.sh child_pid=\(proc.processIdentifier) old_pid=\(pid) target=\(target.path) expected=\(expectedVersion ?? "-")")
    }

    private func runTool(_ path: String, args: [String]) -> Int32 {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: path)
        proc.arguments = args
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus
        } catch {
            return -1
        }
    }

    private static func shellQuote(_ s: String) -> String {
        "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}
