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
    private let logURL: URL
    private let pidURL: URL

    private var process: Process?
    private var isPrivilegedTun = false
    private var apiSecret: String = ""
    private var trafficTask: URLSessionWebSocketTask?
    private var trafficSession: URLSession?
    private var intentionalStop = false

    var onTraffic: ((Int64, Int64) -> Void)?
    var onUnexpectedExit: ((Int32) -> Void)?

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        workDir = support
        configURL = support.appendingPathComponent("runtime-config.json")
        cacheDBURL = support.appendingPathComponent("singbox-cache.db")
        logURL = support.appendingPathComponent("singbox.log")
        pidURL = support.appendingPathComponent("singbox-tun.pid")
    }

    var isRunning: Bool {
        if isPrivilegedTun {
            return readTunPID() != nil
        }
        return process?.isRunning == true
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
        stop()
        intentionalStop = false
        apiSecret = UUID().uuidString.replacingOccurrences(of: "-", with: "")

        let patched = try patchConfig(rawServerConfig, panelHost: panelHost, takeover: takeover)
        try patched.write(to: configURL, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: configURL.path)

        try checkConfig(binary: binary, config: configURL)

        if takeover == .enhancedTun {
            try startPrivilegedTun(binary: binary)
            isPrivilegedTun = true
        } else {
            try startUserspace(binary: binary)
            isPrivilegedTun = false
        }

        let ready = await waitUntilReady(timeout: 4.5)
        if !ready {
            let tail = readLogTail()
            stop()
            throw EngineError.startFailed(tail.isEmpty ? "本地内核未在预期时间内响应" : tail)
        }
        startTrafficStream()
    }

    func stop() {
        intentionalStop = true
        stopTrafficStream()

        if isPrivilegedTun {
            stopPrivilegedTun()
            isPrivilegedTun = false
        }

        if let proc = process {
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
            process = nil
        }
    }

    func queryActiveProxy() async -> (node: String, latencyMs: Int?) {
        guard !apiSecret.isEmpty,
              let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/proxies") else {
            return ("自动优选", nil)
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(apiSecret)", forHTTPHeaderField: "Authorization")
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 3
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        defer { session.finishTasksAndInvalidate() }
        do {
            let (data, resp) = try await session.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let proxies = root["proxies"] as? [String: [String: Any]] else {
                return ("自动优选", nil)
            }
            var current = (proxies["🚀 节点选择"]?["now"] as? String)
                ?? (proxies["♻️ 自动选择"]?["now"] as? String)
                ?? "自动优选"
            if let nested = proxies[current]?["now"] as? String, !nested.isEmpty {
                current = nested
            }
            var latency: Int?
            if let history = proxies[current]?["history"] as? [[String: Any]],
               let last = history.last,
               let delay = last["delay"] as? Int, delay > 0 {
                latency = delay
            }
            return (current, latency)
        } catch {
            return ("自动优选", nil)
        }
    }

    func triggerDelayProbe() async {
        guard !apiSecret.isEmpty,
              let encoded = "♻️ 自动选择".addingPercentEncoding(withAllowedCharacters: .urlPathAllowed),
              let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/group/\(encoded)/delay?url=http://www.gstatic.com/generate_204&timeout=4000") else {
            return
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(apiSecret)", forHTTPHeaderField: "Authorization")
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 5
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        defer { session.finishTasksAndInvalidate() }
        _ = try? await session.data(for: req)
    }

    // MARK: - Config Augmentation

    private func patchConfig(_ raw: Data, panelHost: String, takeover: TakeoverMode) throws -> Data {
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
        var experimental = (obj["experimental"] as? [String: Any]) ?? [:]
        experimental["clash_api"] = [
            "external_controller": "127.0.0.1:\(clashAPIPort)",
            "secret": apiSecret,
        ]
        experimental["cache_file"] = [
            "enabled": true,
            "path": cacheDBURL.path,
            "store_rdrc": true,
        ]
        obj["experimental"] = experimental

        // 3. Outbounds: prefer ♻️ 自动选择 as default under 🚀 节点选择 for automatic fastest-node routing.
        if var outbounds = obj["outbounds"] as? [[String: Any]] {
            let hasAuto = outbounds.contains { ($0["tag"] as? String) == "♻️ 自动选择" }
            if hasAuto {
                for idx in outbounds.indices {
                    if (outbounds[idx]["tag"] as? String) == "🚀 节点选择" {
                        outbounds[idx]["default"] = "♻️ 自动选择"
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
        proc.standardOutput = Pipe()
        proc.standardError = errPipe
        try proc.run()
        proc.waitUntilExit()
        if proc.terminationStatus != 0 {
            let data = errPipe.fileHandleForReading.readDataToEndOfFile()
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
            guard let self, !self.intentionalStop, self.process === finished else { return }
            DispatchQueue.main.async {
                self.onUnexpectedExit?(finished.terminationStatus)
            }
        }
        try proc.run()
        process = proc
    }

    private func startPrivilegedTun(binary: URL) throws {
        let escapedBin = shellEscape(binary.path)
        let escapedCfg = shellEscape(configURL.path)
        let escapedLog = shellEscape(logURL.path)
        let escapedPid = shellEscape(pidURL.path)
        let cmd = "nohup \(escapedBin) run -c \(escapedCfg) >\(escapedLog) 2>&1 & echo $! > \(escapedPid)"
        let script = "do shell script \(appleScriptQuote(cmd)) with administrator privileges"
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", script]
        let errPipe = Pipe()
        proc.standardOutput = Pipe()
        proc.standardError = errPipe
        try proc.run()
        proc.waitUntilExit()
        if proc.terminationStatus != 0 {
            throw EngineError.privilegedCancelled
        }
    }

    private func stopPrivilegedTun() {
        guard let pid = readTunPID() else { return }
        let cmd = "kill -TERM \(pid) 2>/dev/null || true; rm -f \(shellEscape(pidURL.path))"
        let script = "do shell script \(appleScriptQuote(cmd)) with administrator privileges"
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", script]
        proc.standardOutput = Pipe()
        proc.standardError = Pipe()
        try? proc.run()
        proc.waitUntilExit()
    }

    private func readTunPID() -> Int32? {
        guard let text = try? String(contentsOf: pidURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              let pid = Int32(text), pid > 0 else {
            return nil
        }
        return kill(pid, 0) == 0 ? pid : nil
    }

    private func waitUntilReady(timeout: TimeInterval) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        guard let url = URL(string: "http://127.0.0.1:\(clashAPIPort)/version") else { return false }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 1.0
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        defer { session.finishTasksAndInvalidate() }

        while Date() < deadline {
            if !isPrivilegedTun && process?.isRunning == false {
                return false
            }
            var req = URLRequest(url: url)
            req.setValue("Bearer \(apiSecret)", forHTTPHeaderField: "Authorization")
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
        guard let url = URL(string: "ws://127.0.0.1:\(clashAPIPort)/traffic?token=\(apiSecret)") else { return }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        let task = session.webSocketTask(with: url)
        trafficSession = session
        trafficTask = task
        task.resume()
        receiveTrafficNext(task: task)
    }

    private func receiveTrafficNext(task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            guard let self, self.trafficTask === task else { return }
            switch result {
            case .success(let message):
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
                break
            }
        }
    }

    private func stopTrafficStream() {
        trafficTask?.cancel(with: .normalClosure, reason: nil)
        trafficTask = nil
        trafficSession?.invalidateAndCancel()
        trafficSession = nil
    }

    private func readLogTail() -> String {
        guard let text = try? String(contentsOf: logURL, encoding: .utf8) else { return "" }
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
