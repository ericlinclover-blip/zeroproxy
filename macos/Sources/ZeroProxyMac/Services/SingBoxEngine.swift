import Darwin
import Foundation

final class SingBoxEngine {
    enum EngineError: LocalizedError {
        case binaryMissing
        case invalidConfig(String)
        case startFailed(String)
        case privilegedCancelled
        case portOccupied(port: Int, owner: String?)
        case proxyTakeoverFailed

        var errorDescription: String? {
            switch self {
            case .binaryMissing:
                return "未找到内嵌的 sing-box 代理核心，请使用打包脚本构建完整应用。"
            case .invalidConfig(let detail):
                return SingBoxEngine.humanizeCoreError(detail, lang: .zh)
            case .startFailed(let detail):
                return SingBoxEngine.humanizeCoreError(detail, lang: .zh)
            case .privilegedCancelled:
                return "已取消系统授权，可继续使用「无感智能代理」模式。"
            case .portOccupied(let port, let owner):
                if let owner, !owner.isEmpty {
                    return "本地代理端口 \(port) 正被「\(owner)」占用，请先关闭该程序后重试。"
                }
                return "本地代理端口 \(port) 还在释放上一轮连接，请稍后再试。"
            case .proxyTakeoverFailed:
                return "系统代理接管失败，请检查网络设置后重试。"
            }
        }
    }

    struct TrackedProcess: Equatable {
        let pid: Int32
        let uid: Int32
    }

    let mixedPort = 2080
    let clashAPIPort = 19095
    /// 本机 `net.inet.tcp.msl` 为 30s，TIME_WAIT 最长约 2×MSL。
    /// 2026-12-27 真机：root sing-box 退出后，lo0 上一条已断开的 `2080↔对端` 套接字
    /// （SS_NOFDREF | SS_ISDISCONNECTED）仍让 bind 连续失败超过 12s，而 `lsof -sTCP:LISTEN` 已看不到监听者。
    /// 短等待会把「端口还在释放」误报成「被其他进程占用」。
    static let runtimePortDrainTimeout: TimeInterval = 60

    private let workDir: URL
    private let configURL: URL
    private let cacheDBURL: URL
    private let tunCacheDBURL: URL
    private let logURL: URL
    private let tunLogURL: URL
    private let pidURL: URL

    /// P1-26: 保护跨线程读写的引擎可变状态 (@MainActor / Task.detached / URLSession 回调)。
    private let stateLock = NSLock()
    private var process: Process?
    private var isPrivilegedTun = false
    private var apiSecret: String = ""
    private var trafficTask: URLSessionWebSocketTask?
    private var trafficSession: URLSession?
    // PERF-5: loopback Clash API 长生命周期 session, 遥测/探针复用连接。
    private static let loopbackSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 5
        cfg.connectionProxyDictionary = [:]
        return URLSession(configuration: cfg)
    }()
    private var trafficReconnectAttempt = 0
    private var intentionalStop = false

    var onTraffic: ((Int64, Int64) -> Void)?
    var onUnexpectedExit: ((Int32) -> Void)?
    /// 旧核心已退出，但 2080 仍被上一轮连接占着、正在等待释放。
    var onWaitingForPortDrain: (() -> Void)?

    private func withStateLock<T>(_ body: () -> T) -> T {
        stateLock.lock()
        defer { stateLock.unlock() }
        return body()
    }

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        workDir = support
        configURL = support.appendingPathComponent("runtime-config.json")
        cacheDBURL = support.appendingPathComponent("singbox-cache.db")
        // P1-22: TUN (root) 与 userspace 分离缓存库与日志路径, 防止 root 属主反噬导致切回智能代理报 EACCES。
        tunCacheDBURL = support.appendingPathComponent("singbox-tun-cache.db")
        logURL = support.appendingPathComponent("singbox.log")
        tunLogURL = support.appendingPathComponent("singbox-tun.log")
        pidURL = support.appendingPathComponent("singbox-tun.pid")
    }

    var isRunning: Bool {
        let (priv, proc) = withStateLock { (isPrivilegedTun, process) }
        if priv {
            return readTunPID() != nil
        }
        return proc?.isRunning == true
    }

    /// P1-22: 校验 PID 对应进程命令行确实是 sing-box, 避免 PID 复用误杀其它进程。
    static func isSingBoxCommand(_ comm: String) -> Bool {
        let trimmed = comm.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !trimmed.isEmpty else { return false }
        let firstToken = trimmed.split(whereSeparator: { $0 == " " || $0 == "\t" }).first.map(String.init) ?? trimmed
        let base = URL(fileURLWithPath: firstToken).lastPathComponent
        return base == "sing-box" || base.contains("sing-box")
    }

    /// 去除终端 ANSI 颜色转义序列与不可见控制字符，避免原始转义符泄露到界面报错中。
    static func stripANSI(_ text: String) -> String {
        let pattern = "\u{001B}\\[[0-9;?]*[ -/]*[@-~]"
        let withoutANSI: String
        if let regex = try? NSRegularExpression(pattern: pattern, options: []) {
            let range = NSRange(text.startIndex..<text.endIndex, in: text)
            withoutANSI = regex.stringByReplacingMatches(in: text, options: [], range: range, withTemplate: "")
        } else {
            withoutANSI = text
        }
        let cleanedScalars = withoutANSI.unicodeScalars.filter { scalar in
            scalar == "\n" || scalar == "\t" || (scalar.value >= 0x20 && scalar.value != 0x7F)
        }
        return String(String.UnicodeScalarView(cleanedScalars))
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// 将 sing-box 原始日志/退出信息翻译为用户可读的中英文文案（绝不把 ANSI / FATAL 原文直接甩给用户）。
    static func humanizeCoreError(_ raw: String, lang: ZPLang = .zh) -> String {
        let clean = stripANSI(raw)
        let lower = clean.lowercased()
        let en = (lang == .en)

        if lower.contains("address already in use") || lower.contains("eaddrinuse") {
            let port: String
            if lower.contains(":2080") {
                port = "2080"
            } else if lower.contains(":19095") {
                port = "19095"
            } else {
                port = "2080"
            }
            return en
                ? "Local proxy port (\(port)) is still in use by a previous core or another proxy app. Retry in a moment or close the conflicting app."
                : "本地代理端口（\(port)）正被旧核心残留进程或其他代理软件占用，请稍后重试；若持续出现请先关闭冲突的代理软件。"
        }
        if lower.contains("operation not permitted") || lower.contains("permission denied") || lower.contains("eacces") {
            return en
                ? "Insufficient permissions to initialize the tunnel. Retry administrator authorization or switch to Smart Proxy mode."
                : "权限不足，无法建立网络通道。请重试管理员授权，或切回「无感智能代理」模式。"
        }
        if lower.contains("utun") || lower.contains("inbound/tun") || lower.contains("auto_route") || lower.contains("configure tun") {
            return en
                ? "System TUN virtual adapter could not finish setup. Retry in a moment or switch back to Smart Proxy mode."
                : "系统虚拟网卡初始化未完成，请稍后重试，或暂时切回「无感智能代理」模式。"
        }
        if lower.contains("decode config") || lower.contains("invalid") && lower.contains("json") || lower.contains("check") && lower.contains("config") {
            return en
                ? "Configuration validation failed. Tap \"Sync Config\" and retry."
                : "节点配置校验未通过，请点击「同步配置」后重试。"
        }
        if clean.isEmpty || lower.contains("未在预期时间内响应") {
            return en
                ? "Local acceleration core did not respond in time. Please retry."
                : "本地加速核心未在预期时间内就绪，请重试连接。"
        }
        // 已是人话中文/英文（不含 FATAL / ERROR / 堆栈痕迹）时直接透传
        let looksRawLog = lower.contains("fatal")
            || lower.contains("panic:")
            || lower.contains("inbound/")
            || lower.contains("outbound/")
            || lower.contains("listen tcp")
            || lower.contains("exit status")
        if !looksRawLog {
            return clean
        }
        return en
            ? "Acceleration core could not start cleanly. Please retry or switch takeover mode."
            : "加速核心未能正常启动，请稍后重试连接或切换接管模式。"
    }

    /// 解析 `ps -axo pid=,uid=,args=` 输出，仅筛选属于 ZeroProxy 自身的 `sing-box` 进程
    /// （匹配 runtime-config.json 路径或 ZeroProxy.app 内的 sing-box，绝不误杀用户其它代理核心）。
    static func parseZeroProxySingBoxProcesses(psOutput: String, configPath: String) -> [TrackedProcess] {
        let normalizedConfig = configPath.trimmingCharacters(in: .whitespacesAndNewlines)
        var results: [TrackedProcess] = []
        var seen = Set<Int32>()
        for line in psOutput.components(separatedBy: .newlines) {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { continue }
            let parts = trimmed.split(maxSplits: 2, omittingEmptySubsequences: true, whereSeparator: { $0 == " " || $0 == "\t" })
            guard parts.count == 3,
                  let pid = Int32(parts[0]), pid > 0,
                  let uid = Int32(parts[1]) else { continue }
            let args = String(parts[2])
            guard args.lowercased().contains("sing-box") else { continue }
            let belongsToZeroProxy = (!normalizedConfig.isEmpty && args.contains(normalizedConfig))
                || args.contains("ZeroProxy.app/Contents/Resources/bin/sing-box")
                || args.contains("ZeroProxyMac/runtime-config.json")
            guard belongsToZeroProxy, !seen.contains(pid) else { continue }
            seen.insert(pid)
            results.append(TrackedProcess(pid: pid, uid: uid))
        }
        return results
    }

    /// 构造单次提权脚本：核验每个 PID 确为 sing-box → SIGTERM 优雅退让（最长 3.5s，给足 utun/路由清理时间）
    /// → 超时才升级 SIGKILL 并等待内核回收（最长 1.5s）→ 顺带刷新 macOS DNS 缓存避免切回延迟抖动。
    static func buildPrivilegedStopScript(pids: [Int32]) -> String {
        let uniquePids = Array(Set(pids.filter { $0 > 0 })).sorted()
        guard !uniquePids.isEmpty else { return "true" }
        let pidList = uniquePids.map(String.init).joined(separator: " ")
        return """
        for p in \(pidList); do
          args=$(ps -ww -p "$p" -o args= 2>/dev/null || true)
          case "$args" in
            *sing-box*) kill -TERM "$p" 2>/dev/null || true ;;
          esac
        done
        for _ in $(seq 1 35); do
          alive=0
          for p in \(pidList); do
            if kill -0 "$p" 2>/dev/null; then alive=1; break; fi
          done
          [ "$alive" -eq 0 ] && break
          sleep 0.1
        done
        for p in \(pidList); do
          if kill -0 "$p" 2>/dev/null; then
            args=$(ps -ww -p "$p" -o args= 2>/dev/null || true)
            case "$args" in
              *sing-box*) kill -KILL "$p" 2>/dev/null || true ;;
            esac
          fi
        done
        for _ in $(seq 1 15); do
          alive=0
          for p in \(pidList); do
            if kill -0 "$p" 2>/dev/null; then alive=1; break; fi
          done
          [ "$alive" -eq 0 ] && break
          sleep 0.1
        done
        dscacheutil -flushcache 2>/dev/null || true
        killall -HUP mDNSResponder 2>/dev/null || true
        """
    }

    /// 没有 LISTEN 进程，或占用者就是本客户端核心时，继续等端口排空，而不是立刻报冲突。
    static func shouldKeepWaitingForPortDrain(owner: String?) -> Bool {
        guard let owner else { return true }
        let name = owner.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return true }
        let lower = name.lowercased()
        return lower.contains("sing-box") || lower.contains("zeroproxy")
    }

    /// 解析 `lsof -nP -iTCP:<port> -sTCP:LISTEN -F pc` 输出，提取占用端口的外部进程名。
    static func parseLsofPortOwner(_ output: String) -> String? {
        for line in output.components(separatedBy: .newlines) {
            if line.hasPrefix("c") {
                let name = String(line.dropFirst()).trimmingCharacters(in: .whitespacesAndNewlines)
                if !name.isEmpty { return name }
            }
        }
        return nil
    }

    /// 用内核 bind(127.0.0.1:<port>, SO_REUSEADDR=1) 实测回环 TCP 端口是否可立即被 sing-box 绑定。
    static func isLoopbackTCPPortAvailable(_ port: UInt16) -> Bool {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { Darwin.close(fd) }

        var reuse: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let res = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                Darwin.bind(fd, sockPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return res == 0
    }

    /// 轮询等待一组回环 TCP 端口全部释放，避免旧核心进程刚退出但监听套接字未回收导致 bind: address already in use。
    static func waitForLoopbackPortsAvailable(_ ports: [UInt16], timeout: TimeInterval) -> Bool {
        let deadline = Date().addingTimeInterval(max(0, timeout))
        while true {
            if ports.allSatisfy({ isLoopbackTCPPortAvailable($0) }) {
                return true
            }
            if Date() >= deadline {
                return false
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
    }

    /// P1-26: 流量 WebSocket 退避序列 (1s -> 2s -> 5s), 只有收到首帧后才清零计数。
    static func nextTrafficBackoff(attempt: Int) -> (nextAttempt: Int, delay: TimeInterval) {
        let next = min(max(0, attempt) + 1, 3)
        let table: [TimeInterval] = [1.0, 2.0, 5.0]
        return (next, table[next - 1])
    }

    private func processCommandName(_ pid: Int32) -> String {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/ps")
        proc.arguments = ["-ww", "-p", String(pid), "-o", "args="]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            return String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        } catch {
            return ""
        }
    }

    private func findZeroProxySingBoxProcesses() -> [TrackedProcess] {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/ps")
        proc.arguments = ["-axo", "pid=,uid=,args="]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            let text = String(data: data, encoding: .utf8) ?? ""
            return Self.parseZeroProxySingBoxProcesses(psOutput: text, configPath: configURL.path)
        } catch {
            return []
        }
    }

    private func inspectPortOwner(_ port: Int) -> String? {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        proc.arguments = ["-nP", "-iTCP:\(port)", "-sTCP:LISTEN", "-F", "pc"]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            let text = String(data: data, encoding: .utf8) ?? ""
            return Self.parseLsofPortOwner(text)
        } catch {
            return nil
        }
    }

    /// P1-22: 冷启动检查并回收异常退出遗留的 ZeroProxy sing-box 孤儿进程（含 root TUN 与 userspace）。
    func cleanupOrphanTunIfNeeded() {
        let discovered = findZeroProxySingBoxProcesses()
        let myUid = Int32(getuid())
        for p in discovered where p.uid == myUid {
            terminateUserspacePID(p.pid)
        }
        var rootPids = discovered.filter { $0.uid == 0 }.map(\.pid)
        if let pid = readTunPID() {
            let comm = processCommandName(pid)
            if Self.isSingBoxCommand(comm) {
                if !rootPids.contains(pid) { rootPids.append(pid) }
            } else {
                // PID 已被其它无关进程复用, 只清理陈旧 pid 文件绝不误杀
                try? FileManager.default.removeItem(at: pidURL)
            }
        } else {
            try? FileManager.default.removeItem(at: pidURL)
        }
        if !rootPids.isEmpty {
            _ = stopPrivilegedTun(extraRootPids: rootPids)
        }
    }

    private func terminateUserspacePID(_ pid: Int32) {
        guard pid > 0, processExists(pid) else { return }
        let comm = processCommandName(pid)
        guard Self.isSingBoxCommand(comm) else { return }
        _ = kill(pid, SIGTERM)
        let termDeadline = Date().addingTimeInterval(1.5)
        while processExists(pid) && Date() < termDeadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if processExists(pid) {
            _ = kill(pid, SIGKILL)
            let killDeadline = Date().addingTimeInterval(1.0)
            while processExists(pid) && Date() < killDeadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
        }
    }

    /// 进程是否还活着。`kill(pid, 0)` 对 root 持进程会返回 EPERM —— 那也是"活着"，
    /// 只认 == 0 会把还在跑的 TUN 内核判成已退出。
    private func processExists(_ pid: Int32) -> Bool {
        if kill(pid, 0) == 0 {
            return true
        }
        return errno == EPERM
    }

    func locateBinary() -> URL? {
        var candidates: [URL] = []
        if let res = Bundle.main.resourceURL {
            candidates.append(res.appendingPathComponent("bin/sing-box"))
        }
        let execDir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
        candidates.append(execDir.appendingPathComponent("../Resources/bin/sing-box").standardizedFileURL)
        candidates.append(execDir.appendingPathComponent("bin/sing-box"))
        // Local SwiftPM dev checkout path
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        candidates.append(cwd.appendingPathComponent("Resources/bin/sing-box"))
        candidates.append(cwd.appendingPathComponent("macos/Resources/bin/sing-box"))
        candidates.append(URL(fileURLWithPath: "/opt/homebrew/bin/sing-box"))
        candidates.append(URL(fileURLWithPath: "/usr/local/bin/sing-box"))

        for url in candidates where FileManager.default.isExecutableFile(atPath: url.path) {
            return url
        }
        return nil
    }

    /// 预检服务端下发的配置能否通过本地 `sing-box check`，不停止当前运行核心、不覆写 runtime-config.json。
    /// 用于多面板一键切换的原子预检：新面板配置有误时零中断保留原连接。
    func validateConfig(rawServerConfig: Data, panelHost: String, takeover: TakeoverMode) async throws {
        guard let binary = locateBinary() else {
            throw EngineError.binaryMissing
        }
        let patched = try patchConfig(
            rawServerConfig,
            panelHost: panelHost,
            takeover: takeover,
            secretOverride: "preflight-check"
        )
        let tmpURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("zp-preflight-\(UUID().uuidString).json")
        try patched.write(to: tmpURL, options: .atomic)
        defer { try? FileManager.default.removeItem(at: tmpURL) }
        try await Task.detached(priority: .userInitiated) {
            try self.checkConfig(binary: binary, config: tmpURL)
        }.value
    }

    func start(rawServerConfig: Data, panelHost: String, takeover: TakeoverMode) async throws {
        guard let binary = locateBinary() else {
            throw EngineError.binaryMissing
        }

        // 先在后台线程彻底停旧核心（含提权残留）并等待 2080 / 19095 端口完全释放，不阻塞 @MainActor。
        let prepError: EngineError? = await Task.detached(priority: .userInitiated) { () -> EngineError? in
            guard self.stop() else {
                return .startFailed("旧核心仍在运行（可能取消了管理员授权），未启动新核心")
            }
            return self.awaitRuntimePorts()
        }.value
        if let prepError {
            throw prepError
        }

        let freshSecret = UUID().uuidString.replacingOccurrences(of: "-", with: "")
        withStateLock {
            intentionalStop = false
            apiSecret = freshSecret
            trafficReconnectAttempt = 0
        }

        let patched = try patchConfig(rawServerConfig, panelHost: panelHost, takeover: takeover)
        try patched.write(to: configURL, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: configURL.path)

        try await Task.detached(priority: .userInitiated) {
            try self.checkConfig(binary: binary, config: self.configURL)
            if takeover == .enhancedTun {
                try self.startPrivilegedTun(binary: binary)
                self.withStateLock { self.isPrivilegedTun = true }
            } else {
                try self.startUserspace(binary: binary)
                self.withStateLock { self.isPrivilegedTun = false }
            }
        }.value

        // TUN 需要建虚拟网卡与系统路由表，给足 8.5s 就绪预算；无感智能代理给 5.0s。
        let readyTimeout: TimeInterval = takeover == .enhancedTun ? 8.5 : 5.0
        let ready = await waitUntilReady(timeout: readyTimeout)
        if !ready {
            let tail = readLogTail(privileged: takeover == .enhancedTun)
            _ = await Task.detached(priority: .userInitiated) {
                self.stop()
            }.value
            throw EngineError.startFailed(tail.isEmpty ? "本地加速核心未在预期时间内就绪" : tail)
        }
        startTrafficStream()
    }

    /// 停止内核。返回"是否确认已经停干净"：
    /// 1) 停止托管的 userspace sing-box（SIGTERM 2s → SIGKILL + 等待 1s 回收）；
    /// 2) 扫描并清理残留的 ZeroProxy userspace sing-box（免密）；
    /// 3) 若曾启用 TUN 或发现残留 root ZeroProxy sing-box（pid 文件 / ps 扫描），单次提权彻底回收并刷新 DNS 缓存；
    /// 4) 等待 127.0.0.1:2080 与 127.0.0.1:19095 真正释放后再返回，根治切回无感代理报 address already in use。
    @discardableResult
    func stop() -> Bool {
        let (wasPriv, proc) = withStateLock { () -> (Bool, Process?) in
            intentionalStop = true
            return (isPrivilegedTun, process)
        }
        stopTrafficStream()

        var stopped = true
        if let proc {
            if proc.isRunning {
                proc.terminate()
                let deadline = Date().addingTimeInterval(2.0)
                while proc.isRunning && Date() < deadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
                if proc.isRunning {
                    kill(proc.processIdentifier, SIGKILL)
                    let killDeadline = Date().addingTimeInterval(1.0)
                    while proc.isRunning && Date() < killDeadline {
                        Thread.sleep(forTimeInterval: 0.05)
                    }
                }
            }
            if proc.isRunning {
                stopped = false
            } else {
                withStateLock {
                    if process === proc {
                        process = nil
                    }
                }
            }
        }

        // 扫描残留的 ZeroProxy 自身 sing-box 进程（含状态漂移后遗留的 root 或普通进程）
        let discovered = findZeroProxySingBoxProcesses()
        let myUid = Int32(getuid())
        for p in discovered where p.uid == myUid {
            terminateUserspacePID(p.pid)
            if processExists(p.pid) {
                stopped = false
            }
        }

        let rootPids = discovered.filter { $0.uid == 0 }.map(\.pid)
        let tunPid = readTunPID()
        if wasPriv || tunPid != nil || !rootPids.isEmpty {
            let privStopped = stopPrivilegedTun(extraRootPids: rootPids)
            if privStopped {
                withStateLock { isPrivilegedTun = false }
            } else {
                stopped = false
            }
        }

        if stopped {
            // 进程已退出后，2080 上的已断开连接仍可能占着本地端口。这里只确认没有本客户端核心还活着；
            // 真正等到可绑定由 start() 的 awaitRuntimePorts() 负责，避免断开和重连各等满 60s。
            let ports: [UInt16] = [UInt16(mixedPort), UInt16(clashAPIPort)]
            if !Self.waitForLoopbackPortsAvailable(ports, timeout: 3.0),
               !findZeroProxySingBoxProcesses().isEmpty {
                stopped = false
            }
        }
        return stopped
    }

    /// 等到 2080 / 19095 可以重新 bind。
    /// 若 1s 内已经能确认是别的程序在 LISTEN，立刻返回；否则继续等到核心退出后的残留连接排空。
    private func awaitRuntimePorts() -> EngineError? {
        let ports: [UInt16] = [UInt16(mixedPort), UInt16(clashAPIPort)]
        if Self.waitForLoopbackPortsAvailable(ports, timeout: 1.0) {
            return nil
        }
        if let blocked = firstForeignListener(on: ports) {
            return blocked
        }
        onWaitingForPortDrain?()
        if Self.waitForLoopbackPortsAvailable(ports, timeout: Self.runtimePortDrainTimeout) {
            return nil
        }
        if let blocked = firstForeignListener(on: ports) {
            return blocked
        }
        let busyPort = ports.first(where: { !Self.isLoopbackTCPPortAvailable($0) }) ?? UInt16(mixedPort)
        return .portOccupied(port: Int(busyPort), owner: nil)
    }

    private func firstForeignListener(on ports: [UInt16]) -> EngineError? {
        for port in ports where !Self.isLoopbackTCPPortAvailable(port) {
            let owner = inspectPortOwner(Int(port))
            if !Self.shouldKeepWaitingForPortDrain(owner: owner) {
                return .portOccupied(port: Int(port), owner: owner)
            }
        }
        return nil
    }

    struct ClientNodeMetric: Equatable {
        let node: String
        let delayMs: Int?
        let failRate: Double?
        let okCount: Int
        let failCount: Int
        let active: Bool

        func toJSON() -> [String: Any] {
            var dict: [String: Any] = [
                "node": node,
                "ok_count": okCount,
                "fail_count": failCount,
                "active": active,
            ]
            if let delayMs { dict["delay_ms"] = delayMs }
            if let failRate { dict["fail_rate"] = failRate }
            return dict
        }
    }

    func queryActiveProxy() async -> (node: String, latencyMs: Int?) {
        let snap = await queryNodeMetrics()
        return (snap.activeNode, snap.activeLatencyMs)
    }

    /// 采集本地 Clash API 每节点聚合延迟与失败率 (补齐 Hysteria 2 / QUIC; 绝不采集域名或连接明细)。
    func queryNodeMetrics() async -> (activeNode: String, activeLatencyMs: Int?, metrics: [ClientNodeMetric]) {
        let secret = withStateLock { apiSecret }
        guard !secret.isEmpty,
              let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/proxies") else {
            return ("自动优选", nil, [])
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 3
        let session = Self.loopbackSession
        do {
            let (data, resp) = try await session.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let proxies = root["proxies"] as? [String: [String: Any]] else {
                return ("自动优选", nil, [])
            }
            return Self.extractNodeMetrics(from: proxies)
        } catch {
            return ("自动优选", nil, [])
        }
    }

    /// 解析当前生效的链式落地节点 (沿 🌍 落地节点 -> 实际链式节点展开)。
    static func extractActiveLanding(from proxies: [String: [String: Any]]) -> String? {
        guard var current = proxies["🌍 落地节点"]?["now"] as? String, !current.isEmpty else {
            return nil
        }
        var visited = Set<String>(["🌍 落地节点"])
        while let nested = proxies[current]?["now"] as? String, !nested.isEmpty, !visited.contains(nested) {
            visited.insert(current)
            current = nested
        }
        return current
    }

    /// 纯函数解析 Clash API `/proxies` JSON -> 当前活跃节点 + 每节点聚合指标 (可单测)。
    static func extractNodeMetrics(
        from proxies: [String: [String: Any]]
    ) -> (activeNode: String, activeLatencyMs: Int?, metrics: [ClientNodeMetric]) {
        var current = (proxies["🚀 节点选择"]?["now"] as? String)
            ?? (proxies["♻️ 自动选择"]?["now"] as? String)
            ?? "自动优选"
        if let nested = proxies[current]?["now"] as? String, !nested.isEmpty {
            current = nested
        }
        var activeLatency: Int?
        if let history = proxies[current]?["history"] as? [[String: Any]],
           let last = history.last,
           let delay = last["delay"] as? Int, delay > 0 {
            activeLatency = delay
        }

        let candidates = (proxies["♻️ 自动选择"]?["all"] as? [String])
            ?? (proxies["🚀 节点选择"]?["all"] as? [String])
            ?? []
        let skipTypes: Set<String> = ["Selector", "URLTest", "Fallback", "LoadBalance", "Direct", "Reject", "Block"]
        var metrics: [ClientNodeMetric] = []
        var seen = Set<String>()
        for tag in candidates where !seen.contains(tag) {
            seen.insert(tag)
            if tag == "direct" || tag == "DIRECT" || tag == "♻️ 自动选择" || tag == "🚀 节点选择" {
                continue
            }
            guard let item = proxies[tag] else { continue }
            if let typeName = item["type"] as? String, skipTypes.contains(typeName) {
                continue
            }
            let history = item["history"] as? [[String: Any]] ?? []
            var okCount = 0
            var failCount = 0
            var latestDelay: Int?
            for h in history {
                if let d = h["delay"] as? Int {
                    if d > 0 {
                        okCount += 1
                        latestDelay = d
                    } else {
                        failCount += 1
                    }
                }
            }
            let total = okCount + failCount
            guard total > 0 || latestDelay != nil else { continue }
            let failRate = total > 0 ? (Double(failCount) / Double(total)) : nil
            metrics.append(ClientNodeMetric(
                node: tag,
                delayMs: latestDelay,
                failRate: failRate,
                okCount: okCount,
                failCount: failCount,
                active: tag == current
            ))
            if metrics.count >= 16 { break }
        }
        return (current, activeLatency, metrics)
    }

    /// 通过本地 Clash API `PUT /proxies/{group}` 零断流热切新连接出口 (不重启内核、不掐断存量长连接)。
    func selectProxy(group: String, target: String, fallbackOrder: [String] = []) async -> String? {
        let secret = withStateLock { apiSecret }
        guard !secret.isEmpty,
              let listURL = URL(string: "http://127.0.0.1:\(clashAPIPort)/proxies") else {
            return nil
        }
        let session = Self.loopbackSession
        var chosen: String?
        do {
            var listReq = URLRequest(url: listURL)
            listReq.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
            listReq.timeoutInterval = 3
            let (data, resp) = try await session.data(for: listReq)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let proxies = root["proxies"] as? [String: [String: Any]],
                  let grp = proxies[group] else {
                return nil
            }
            let all = grp["all"] as? [String] ?? []
            let currentNow = grp["now"] as? String ?? ""
            if all.contains(target) {
                chosen = target
            } else {
                chosen = fallbackOrder.first(where: { all.contains($0) })
            }
            guard let finalChoice = chosen else { return nil }
            // 防抖: 当前已在该目标上时无需重复 PUT
            if currentNow == finalChoice {
                return finalChoice
            }
            guard let encoded = group.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed),
                  let putURL = URL(string: "http://127.0.0.1:\(clashAPIPort)/proxies/\(encoded)") else {
                return nil
            }
            var putReq = URLRequest(url: putURL)
            putReq.httpMethod = "PUT"
            putReq.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
            putReq.setValue("application/json", forHTTPHeaderField: "Content-Type")
            putReq.timeoutInterval = 3
            putReq.httpBody = try JSONSerialization.data(withJSONObject: ["name": finalChoice])
            let (_, putResp) = try await session.data(for: putReq)
            if let http = putResp as? HTTPURLResponse, (200...299).contains(http.statusCode) {
                return finalChoice
            }
            return nil
        } catch {
            return nil
        }
    }

    /// 通过本地 Clash API 零断流热切出口模式 (entry / smart / landing), 不重启内核、不中断存量连接、离线可用。
    /// 返回 true 表示本地配置已具备「🚪 入口服务器」策略组并完成热切；false 表示需回退配置重载。
    func applyExitMode(_ effectiveMode: String, defaultChain: String? = nil) async -> Bool {
        let secret = withStateLock { apiSecret }
        guard !secret.isEmpty,
              let listURL = URL(string: "http://127.0.0.1:\(clashAPIPort)/proxies") else {
            return false
        }
        let session = Self.loopbackSession
        let proxies: [String: [String: Any]]
        do {
            var listReq = URLRequest(url: listURL)
            listReq.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
            listReq.timeoutInterval = 3
            let (data, resp) = try await session.data(for: listReq)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let map = root["proxies"] as? [String: [String: Any]] else {
                return false
            }
            proxies = map
        } catch {
            return false
        }

        let gEntry = "🚪 入口服务器"
        let gSelect = "🚀 节点选择"
        let gLanding = "🌍 落地节点"
        let gStreaming = "🎬 国际流媒体"
        guard proxies[gEntry] != nil else { return false }

        let landingAll = proxies[gLanding]?["all"] as? [String] ?? []
        let chainCandidates = landingAll.filter { $0.contains("链式") }
        let preferredLanding: String? = {
            if let dc = defaultChain, !dc.isEmpty, landingAll.contains(dc) { return dc }
            return chainCandidates.first
        }()

        switch effectiveMode {
        case "entry":
            let okSelect = await selectProxy(group: gSelect, target: gEntry, fallbackOrder: ["♻️ 自动选择"]) != nil
            let okLanding = await selectProxy(group: gLanding, target: gEntry, fallbackOrder: [gSelect]) != nil
            _ = await selectProxy(group: gStreaming, target: gEntry, fallbackOrder: [gSelect])
            return okSelect && okLanding
        case "smart":
            let okSelect = await selectProxy(group: gSelect, target: gEntry, fallbackOrder: ["♻️ 自动选择"]) != nil
            let okLanding = preferredLanding == nil
                ? true
                : (await selectProxy(group: gLanding, target: preferredLanding!, fallbackOrder: [gEntry, gSelect]) != nil)
            _ = await selectProxy(group: gStreaming, target: gLanding, fallbackOrder: [gEntry, gSelect])
            return okSelect && okLanding
        case "landing":
            let selectTarget = preferredLanding ?? gLanding
            let okSelect = await selectProxy(group: gSelect, target: selectTarget, fallbackOrder: [gLanding, gEntry]) != nil
            let okLanding = preferredLanding == nil
                ? true
                : (await selectProxy(group: gLanding, target: preferredLanding!, fallbackOrder: [gEntry, gSelect]) != nil)
            _ = await selectProxy(group: gStreaming, target: gLanding, fallbackOrder: [gEntry, gSelect])
            return okSelect && okLanding
        default:
            return false
        }
    }

    func triggerDelayProbe() async {
        let secret = withStateLock { apiSecret }
        guard !secret.isEmpty,
              let encoded = "♻️ 自动选择".addingPercentEncoding(withAllowedCharacters: .urlPathAllowed),
              let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/group/\(encoded)/delay?url=http://www.gstatic.com/generate_204&timeout=4000") else {
            return
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 5
        let session = Self.loopbackSession
        _ = try? await session.data(for: req)
    }

    // MARK: - Config Augmentation

    func patchConfig(
        _ raw: Data,
        panelHost: String,
        takeover: TakeoverMode,
        secretOverride: String? = nil
    ) throws -> Data {
        guard var obj = try JSONSerialization.jsonObject(with: raw) as? [String: Any] else {
            throw EngineError.invalidConfig("服务器返回的不是有效的 JSON 配置")
        }

        // 1. Inbounds: always expose local mixed proxy; optionally add macOS TUN interface.
        //    Note: sing-box 1.11+ handles sniffing via route rule `{"action": "sniff"}` (already emitted by ZeroProxy).
        var inbounds: [[String: Any]] = [
            [
                "type": "mixed",
                "tag": "mixed-in",
                "listen": "127.0.0.1",
                "listen_port": mixedPort,
            ],
        ]
        if takeover == .enhancedTun {
            inbounds.append([
                "type": "tun",
                "tag": "tun-in",
                "address": ["172.19.0.1/30"],
                "mtu": 1480,
                "auto_route": true,
                "strict_route": true,
                "stack": "mixed",
            ])
        }
        obj["inbounds"] = inbounds

        // 2. Experimental: Clash API on loopback with per-session secret + rule-set cache file.
        let secret = secretOverride ?? withStateLock { apiSecret }
        var experimental = (obj["experimental"] as? [String: Any]) ?? [:]
        experimental["clash_api"] = [
            "external_controller": "127.0.0.1:\(clashAPIPort)",
            "secret": secret,
        ]
        // P1-22: TUN 使用独立 cache 文件避免 root 属主破坏普通模式缓存读写。
        let activeCacheDB = takeover == .enhancedTun ? tunCacheDBURL : cacheDBURL
        experimental["cache_file"] = [
            "enabled": true,
            "path": activeCacheDB.path,
            "store_dns": true,
        ]
        obj["experimental"] = experimental

        // 3. Outbounds (P1-10): 仅当服务端未给出 🚀 节点选择.default 时回退到 ♻️ 自动选择;
        //    服务端已通过 AI 中央大脑指定首选主力节点时必须保留其默认选路, 不再无条件覆盖。
        var hasAiGroup = false
        var hasLandingGroup = false
        if var outbounds = obj["outbounds"] as? [[String: Any]] {
            let hasAuto = outbounds.contains { ($0["tag"] as? String) == "♻️ 自动选择" }
            hasAiGroup = outbounds.contains { ($0["tag"] as? String) == "🤖 AI 服务" }
            hasLandingGroup = outbounds.contains { ($0["tag"] as? String) == "🌍 落地节点" }
            if hasAuto {
                for idx in outbounds.indices {
                    if (outbounds[idx]["tag"] as? String) == "🚀 节点选择" {
                        let existingDefault = (outbounds[idx]["default"] as? String)?
                            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                        let members = (outbounds[idx]["outbounds"] as? [String]) ?? []
                        if existingDefault.isEmpty || (!members.isEmpty && !members.contains(existingDefault)) {
                            outbounds[idx]["default"] = "♻️ 自动选择"
                        }
                    }
                }
                obj["outbounds"] = outbounds
            }
        }

        // 4. Route & DNS: ensure panel host itself always goes direct so heartbeats & hot updates never loop.
        var route = (obj["route"] as? [String: Any]) ?? [:]
        var rules = (route["rules"] as? [[String: Any]]) ?? []
        let hasSniff = rules.first?["action"] as? String == "sniff"
        if !hasSniff {
            rules.insert(["action": "sniff"], at: 0)
        }
        if takeover == .enhancedTun {
            if !rules.contains(where: { ($0["action"] as? String) == "hijack-dns" }) {
                rules.insert(["protocol": "dns", "action": "hijack-dns"], at: 1)
            }
            let injectedDefaultDns = (obj["dns"] == nil)
            if injectedDefaultDns {
                var servers: [[String: Any]] = [
                    ["type": "local", "tag": "local-dns"],
                    ["type": "https", "tag": "proxy-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": "🚀 节点选择"],
                ]
                var dnsRules: [[String: Any]] = []
                if hasAiGroup {
                    servers.append(["type": "https", "tag": "ai-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": "🤖 AI 服务"])
                    dnsRules.append(["domain_suffix": ["openai.com", "chatgpt.com", "anthropic.com", "claude.ai", "gemini.google.com"], "server": "ai-dns"])
                }
                if hasLandingGroup {
                    servers.append(["type": "https", "tag": "landing-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": "🌍 落地节点"])
                    dnsRules.append(["domain_suffix": ["scamalytics.com", "browserleaks.com", "whoer.net", "challenges.cloudflare.com"], "server": "landing-dns"])
                }
                dnsRules.append(["domain_suffix": ["lan", "local", "home.arpa"], "server": "local-dns"])
                obj["dns"] = [
                    "servers": servers,
                    "rules": dnsRules,
                    "final": "proxy-dns",
                    "strategy": "prefer_ipv4",
                ]
            }
            let dnsServers = (obj["dns"] as? [String: Any])?["servers"] as? [[String: Any]] ?? []
            let hasLocalDns = injectedDefaultDns || dnsServers.contains { ($0["tag"] as? String) == "local-dns" }
            if hasLocalDns {
                route["default_domain_resolver"] = "local-dns"
            } else if route["default_domain_resolver"] == nil, let firstTag = dnsServers.first?["tag"] as? String {
                route["default_domain_resolver"] = firstTag
            }
            route["auto_detect_interface"] = true
        }
        if !panelHost.isEmpty {
            let insertAt = min(rules.count, takeover == .enhancedTun ? 2 : 1)
            let directPanelRule: [String: Any]
            if isIPAddress(panelHost) {
                let cidr = panelHost.contains(":") ? "\(panelHost)/128" : "\(panelHost)/32"
                directPanelRule = ["ip_cidr": [cidr], "action": "route", "outbound": "direct"]
            } else {
                directPanelRule = ["domain": [panelHost], "action": "route", "outbound": "direct"]
            }
            rules.insert(directPanelRule, at: insertAt)
        }
        route["rules"] = rules
        obj["route"] = route

        // 5. Log level
        obj["log"] = [
            "level": "warn",
            "timestamp": true,
        ]

        return try JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys])
    }

    private func checkConfig(binary: URL, config: URL) throws {
        let proc = Process()
        proc.executableURL = binary
        proc.arguments = ["check", "-c", config.path]
        let errPipe = Pipe()
        // P2(3): stdout 丢弃、stderr 先排空再 wait, 防 >64KB 输出管道死锁。
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = errPipe
        try proc.run()
        let data = errPipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        if proc.terminationStatus != 0 {
            let text = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "exit \(proc.terminationStatus)"
            throw EngineError.invalidConfig(String(text.prefix(200)))
        }
    }

    private func startUserspace(binary: URL) throws {
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let logHandle = try FileHandle(forWritingTo: logURL)
        try? logHandle.truncate(atOffset: 0)

        let proc = Process()
        proc.executableURL = binary
        proc.arguments = ["run", "-c", configURL.path]
        proc.currentDirectoryURL = workDir
        proc.standardOutput = logHandle
        proc.standardError = logHandle
        proc.terminationHandler = { [weak self] finished in
            // Identity guard: a stale termination event from a process we already
            // replaced (hot reload) must not masquerade as an unexpected exit —
            // after stop() the stored process is nil or the NEW one.
            guard let self else { return }
            let shouldNotify = self.withStateLock { !self.intentionalStop && self.process === finished }
            guard shouldNotify else { return }
            DispatchQueue.main.async {
                self.onUnexpectedExit?(finished.terminationStatus)
            }
        }
        try proc.run()
        withStateLock { process = proc }
    }

    private func startPrivilegedTun(binary: URL) throws {
        let escapedBin = shellEscape(binary.path)
        let escapedCfg = shellEscape(configURL.path)
        // P1-22: root TUN 写独立 tunLogURL, 绝不染红普通模式 singbox.log 属主
        let escapedLog = shellEscape(tunLogURL.path)
        let escapedPid = shellEscape(pidURL.path)
        // osascript 提权 shell 无控制终端, nohup 会报 can't detach from console;
        // 用 perl setsid 建新会话脱离, stdin 接 /dev/null 防挂起信号。
        let cmd = "/usr/bin/perl -e \'use POSIX qw(setsid); setsid(); exec @ARGV\' -- \(escapedBin) run -c \(escapedCfg) >\(escapedLog) 2>&1 </dev/null & echo $! > \(escapedPid)"
        let script = "do shell script \(appleScriptQuote(cmd)) with administrator privileges"
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", script]
        let errPipe = Pipe()
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = errPipe
        try proc.run()
        _ = errPipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        if proc.terminationStatus != 0 {
            throw EngineError.privilegedCancelled
        }
    }

    private func stopPrivilegedTun(extraRootPids: [Int32] = []) -> Bool {
        var targets: [Int32] = []
        if let pid = readTunPID() {
            let comm = processCommandName(pid)
            if Self.isSingBoxCommand(comm) {
                targets.append(pid)
            } else {
                try? FileManager.default.removeItem(at: pidURL)
            }
        } else {
            try? FileManager.default.removeItem(at: pidURL)
        }
        for p in extraRootPids where p > 0 && !targets.contains(p) {
            if processExists(p), Self.isSingBoxCommand(processCommandName(p)) {
                targets.append(p)
            }
        }
        guard !targets.isEmpty else {
            try? FileManager.default.removeItem(at: pidURL)
            return true
        }

        // 单次管理员授权回收全部目标 root sing-box 进程，优雅等待 utun/路由卸载并刷新 DNS 缓存
        let cmd = Self.buildPrivilegedStopScript(pids: targets)
        let script = "do shell script \(appleScriptQuote(cmd)) with administrator privileges"
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", script]
        let errPipe = Pipe()
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = errPipe
        do {
            try proc.run()
            _ = errPipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
        } catch {
            return false
        }
        // 授权框被取消 / osascript 报错：terminationStatus != 0，内核还在跑。
        guard proc.terminationStatus == 0 else {
            return false
        }
        let deadline = Date().addingTimeInterval(2.0)
        while Date() < deadline {
            if targets.allSatisfy({ !processExists($0) }) {
                try? FileManager.default.removeItem(at: pidURL)
                return true
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
        let allGone = targets.allSatisfy { !processExists($0) }
        if allGone {
            try? FileManager.default.removeItem(at: pidURL)
        }
        return allGone
    }

    private func readTunPID() -> Int32? {
        guard let text = try? String(contentsOf: pidURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              let pid = Int32(text), pid > 0 else {
            return nil
        }
        return processExists(pid) ? pid : nil
    }

    private func waitUntilReady(timeout: TimeInterval) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        guard let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/version") else { return false }
        let session = Self.loopbackSession

        while Date() < deadline {
            let (priv, proc, secret) = withStateLock { (isPrivilegedTun, process, apiSecret) }
            if !priv && proc?.isRunning == false {
                return false
            }
            var req = URLRequest(url: url)
            req.timeoutInterval = 1.0
            req.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
            if let (_, resp) = try? await session.data(for: req),
               (resp as? HTTPURLResponse)?.statusCode == 200 {
                return true
            }
            try? await Task.sleep(nanoseconds: 120_000_000)
        }
        return false
    }

    // MARK: - Live Traffic WebSocket

    private func startTrafficStream() {
        stopTrafficStream()
        // P1-26: 不在此处清零 trafficReconnectAttempt (否则每次重连退避永远卡死在 1s);
        // 仅在 receiveTrafficNext 真正收到首帧数据时归零。
        let secret = withStateLock { apiSecret }
        guard !secret.isEmpty,
              let url = URL(string: "ws://127.0.0.1:\(clashAPIPort)/traffic?token=\(secret)") else { return }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        let task = session.webSocketTask(with: url)
        withStateLock {
            trafficSession = session
            trafficTask = task
        }
        task.resume()
        receiveTrafficNext(task: task)
    }

    private func receiveTrafficNext(task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            guard let self else { return }
            let isCurrent = self.withStateLock { self.trafficTask === task }
            guard isCurrent else { return }
            switch result {
            case .success(let message):
                // P1-26: 收到首帧有效数据才归零重连退避计数
                self.withStateLock { self.trafficReconnectAttempt = 0 }
                let data: Data?
                switch message {
                case .string(let str): data = Data(str.utf8)
                case .data(let d): data = d
                @unknown default: data = nil
                }
                if let data,
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    let up = (obj["up"] as? NSNumber)?.int64Value ?? 0
                    let down = (obj["down"] as? NSNumber)?.int64Value ?? 0
                    DispatchQueue.main.async {
                        self.onTraffic?(up, down)
                    }
                }
                self.receiveTrafficNext(task: task)
            case .failure:
                // 按 1s / 2s / 5s 递增退避重连 (intentionalStop 时不重连)。
                self.stopTrafficStream()
                self.scheduleTrafficReconnect()
            }
        }
    }

    private func scheduleTrafficReconnect() {
        let delay: TimeInterval? = withStateLock {
            guard !intentionalStop else { return nil }
            let step = Self.nextTrafficBackoff(attempt: trafficReconnectAttempt)
            trafficReconnectAttempt = step.nextAttempt
            return step.delay
        }
        guard let delay else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self else { return }
            let shouldReconnect = self.withStateLock { !self.intentionalStop && self.trafficTask == nil }
            guard shouldReconnect else { return }
            self.startTrafficStream()
        }
    }

    private func stopTrafficStream() {
        let (oldTask, oldSession) = withStateLock { () -> (URLSessionWebSocketTask?, URLSession?) in
            let t = trafficTask
            let s = trafficSession
            trafficTask = nil
            trafficSession = nil
            return (t, s)
        }
        oldTask?.cancel(with: .normalClosure, reason: nil)
        oldSession?.invalidateAndCancel()
    }

    private func readLogTail(privileged: Bool = false) -> String {
        let target = privileged ? tunLogURL : logURL
        guard let text = try? String(contentsOf: target, encoding: .utf8) else { return "" }
        let lines = text.split(separator: "\n").suffix(4).map { Self.stripANSI(String($0)) }.filter { !$0.isEmpty }
        return lines.joined(separator: " · ")
    }

    private func shellEscape(_ s: String) -> String {
        "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    private func appleScriptQuote(_ s: String) -> String {
        "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
    }

    private func isIPAddress(_ host: String) -> Bool {
        var v4 = in_addr()
        if host.withCString({ inet_pton(AF_INET, $0, &v4) }) == 1 { return true }
        var v6 = in6_addr()
        let cleaned = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        return cleaned.withCString { inet_pton(AF_INET6, $0, &v6) } == 1
    }
}
