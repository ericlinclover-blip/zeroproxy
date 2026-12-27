import Darwin
import Foundation

final class SingBoxEngine {
    enum EngineError: LocalizedError {
        case binaryMissing
        case invalidConfig(String)
        case startFailed(String)
        case privilegedCancelled

        var errorDescription: String? {
            switch self {
            case .binaryMissing:
                return "未找到内嵌的 sing-box 代理核心，请使用打包脚本构建完整应用。"
            case .invalidConfig(let detail):
                return "配置校验未通过：\(detail)"
            case .startFailed(let detail):
                return "核心启动失败：\(detail)"
            case .privilegedCancelled:
                return "已取消系统授权，可继续使用「无感智能代理」模式。"
            }
        }
    }

    let mixedPort = 2080
    let clashAPIPort = 19095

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
        let base = URL(fileURLWithPath: trimmed).lastPathComponent
        return base == "sing-box" || base.contains("sing-box")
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
        proc.arguments = ["-p", String(pid), "-o", "comm="]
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

    /// P1-22: 冷启动检查并回收异常退出遗留的 root sing-box TUN 孤儿进程。
    func cleanupOrphanTunIfNeeded() {
        guard let pid = readTunPID() else {
            try? FileManager.default.removeItem(at: pidURL)
            return
        }
        let comm = processCommandName(pid)
        guard Self.isSingBoxCommand(comm) else {
            // PID 已被其它无关进程复用, 只清理陈旧 pid 文件绝不误杀
            try? FileManager.default.removeItem(at: pidURL)
            return
        }
        _ = stopPrivilegedTun()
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

    func start(rawServerConfig: Data, panelHost: String, takeover: TakeoverMode) async throws {
        guard let binary = locateBinary() else {
            throw EngineError.binaryMissing
        }
        guard stop() else {
            throw EngineError.startFailed("旧内核仍在运行（可能取消了管理员授权），未启动新内核")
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

        try checkConfig(binary: binary, config: configURL)

        if takeover == .enhancedTun {
            try startPrivilegedTun(binary: binary)
            withStateLock { isPrivilegedTun = true }
        } else {
            try startUserspace(binary: binary)
            withStateLock { isPrivilegedTun = false }
        }

        let ready = await waitUntilReady(timeout: 4.5)
        if !ready {
            let tail = readLogTail(privileged: takeover == .enhancedTun)
            stop()
            throw EngineError.startFailed(tail.isEmpty ? "本地内核未在预期时间内响应" : tail)
        }
        startTrafficStream()
    }

    /// 停止内核。返回"是否确认已经停干净"：TUN 停止要走一次管理员授权，
    /// 用户取消授权或 osascript 报错时内核仍在跑 —— 调用方必须据此如实上报状态
    /// （不能把 phase 置成 .disconnected 让界面撒谎）。
    @discardableResult
    func stop() -> Bool {
        let (wasPriv, proc) = withStateLock { () -> (Bool, Process?) in
            intentionalStop = true
            return (isPrivilegedTun, process)
        }
        stopTrafficStream()

        var stopped = true
        if wasPriv {
            stopped = stopPrivilegedTun()
            if stopped {
                withStateLock { isPrivilegedTun = false }
            }
        }

        if let proc {
            if proc.isRunning {
                proc.terminate()
                let deadline = Date().addingTimeInterval(1.2)
                while proc.isRunning && Date() < deadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
                if proc.isRunning {
                    kill(proc.processIdentifier, SIGKILL)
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
        return stopped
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

    func patchConfig(_ raw: Data, panelHost: String, takeover: TakeoverMode) throws -> Data {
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
        let secret = withStateLock { apiSecret }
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
        if var outbounds = obj["outbounds"] as? [[String: Any]] {
            let hasAuto = outbounds.contains { ($0["tag"] as? String) == "♻️ 自动选择" }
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
            if obj["dns"] == nil {
                obj["dns"] = [
                    "servers": [
                        ["type": "local", "tag": "local-dns"],
                        ["type": "https", "tag": "proxy-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": "🚀 节点选择"],
                    ],
                    "rules": [
                        ["domain_suffix": ["lan", "local", "home.arpa"], "server": "local-dns"],
                    ],
                    "final": "proxy-dns",
                    "strategy": "prefer_ipv4",
                ]
            }
            route["default_domain_resolver"] = "local-dns"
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

    private func stopPrivilegedTun() -> Bool {
        guard let pid = readTunPID() else {
            // 没有 pid 文件 / 进程已不在 —— 清掉残留文件即视为已停。
            try? FileManager.default.removeItem(at: pidURL)
            return true
        }
        // P1-22: 杀进程前先核验 ps comm 含 sing-box, 杜绝 PID 复用误杀无关系统进程
        let comm = processCommandName(pid)
        guard Self.isSingBoxCommand(comm) else {
            try? FileManager.default.removeItem(at: pidURL)
            return true
        }
        // P1-22: 提权脚本文内二次复核 comm 含 sing-box, SIGTERM 后等 1.5s, 仍存活则升级 SIGKILL
        let cmd = "comm=$(ps -p \(pid) -o comm= 2>/dev/null || true); case \"$comm\" in *sing-box*) kill -TERM \(pid) 2>/dev/null || true; for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do kill -0 \(pid) 2>/dev/null || break; sleep 0.1; done; if kill -0 \(pid) 2>/dev/null; then kill -KILL \(pid) 2>/dev/null || true; fi ;; esac"
        let script = "do shell script \(appleScriptQuote(cmd)) with administrator privileges"
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", script]
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            proc.waitUntilExit()
        } catch {
            return false
        }
        // 授权框被取消 / osascript 报错：terminationStatus != 0，内核还在跑。
        guard proc.terminationStatus == 0 else {
            return false
        }
        let deadline = Date().addingTimeInterval(0.6)
        while Date() < deadline {
            if !processExists(pid) {
                try? FileManager.default.removeItem(at: pidURL)
                return true
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
        let gone = !processExists(pid)
        if gone {
            try? FileManager.default.removeItem(at: pidURL)
        }
        return gone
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
        let lines = text.split(separator: "\n").suffix(4).map(String.init)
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
