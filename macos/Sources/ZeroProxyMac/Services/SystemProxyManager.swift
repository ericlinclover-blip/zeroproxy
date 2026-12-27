import Foundation

/// Atomic macOS System Proxy manager with crash-safe recovery.
/// Configures HTTP / HTTPS / SOCKS5 proxies across active physical network services
/// without password prompts, and persists touched services (plus the user's prior
/// settings for those services) so any abnormal exit cleans up cleanly and can put
/// back what was there before.
final class SystemProxyManager {
    static let shared = SystemProxyManager()

    /// Every entry point funnels through one serial queue: callers come from several
    /// detached tasks (connect / disconnect / network-shift recovery / termination
    /// cleanup), and the touched-service list + state file must have a single writer.
    private let queue = DispatchQueue(label: "ai.inco.zeroproxy.system-proxy")

    private let stateURL: URL
    private let bypassDomains: [String] = [
        "localhost",
        "127.0.0.1",
        "::1",
        "*.local",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "100.64.0.0/10",
        "*.cn",
        "captive.apple.com",
    ]

    struct ProxyEndpoint: Codable, Equatable {
        var enabled: Bool
        var server: String
        var port: String
    }

    struct AutoProxySnapshot: Codable, Equatable {
        var enabled: Bool
        var url: String
    }

    struct ServiceSnapshot: Codable, Equatable {
        var web: ProxyEndpoint
        var secureWeb: ProxyEndpoint
        var socks: ProxyEndpoint
        var bypass: [String]
        var autoProxy: AutoProxySnapshot?
    }

    /// What we persist: the services we touched + a snapshot of what they looked like
    /// before we touched them. The snapshot is what lets disconnect restore the user's
    /// own proxy setup / bypass list instead of just turning everything off.
    private struct StateFile: Codable {
        var services: [String]
        var snapshot: [String: ServiceSnapshot]?
    }

    private var activeServices: [String] = []
    private var snapshot: [String: ServiceSnapshot] = [:]

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        stateURL = support.appendingPathComponent("active_proxy_services.json")
    }

    func cleanupStaleProxyIfNeeded() {
        queue.sync {
            // P1-23: 若冷启深链已先触发 enableSystemProxy, activeServices 非空时绝不误拆刚启用的代理
            guard activeServices.isEmpty else { return }
            guard let state = loadState(), !state.services.isEmpty else { return }
            activeServices = state.services
            snapshot = state.snapshot ?? [:]
            disableLocked()
        }
    }

    /// 回读校验：HTTP 代理必须已打开并指向本机 mixed 入站，否则界面会显示已连接但浏览仍直连。
    static func endpointPointsTo(_ endpoint: ProxyEndpoint, host: String, port: Int) -> Bool {
        endpoint.enabled
            && endpoint.server.caseInsensitiveCompare(host) == .orderedSame
            && endpoint.port == String(port)
    }

    @discardableResult
    func enableSystemProxy(host: String = "127.0.0.1", port: Int, extraBypass: [String] = []) -> Bool {
        queue.sync {
            let services = activeNetworkServices()
            guard !services.isEmpty else { return false }
            // Capture the pre-existing configuration BEFORE we overwrite it — but only
            // for services we have not already taken over (a hot reload / network shift
            // re-enables what we already own; overwriting the snapshot would record our
            // own 127.0.0.1 proxy as "what the user had before").
            // P1-25: 同步对捕获快照执行自环 127.0.0.1:<port> 过滤, 防崩溃残余被误当原代理。
            for svc in services where snapshot[svc] == nil {
                let rawSnap = captureSnapshot(for: svc)
                snapshot[svc] = Self.sanitizeSnapshotForLoopback(rawSnap, ownPort: port)
            }
            activeServices = Array(Set(activeServices).union(services)).sorted()
            saveState()

            let bypass = Array(Set(bypassDomains + extraBypass)).sorted()
            let portStr = String(port)
            var allOk = true
            for svc in services {
                // P1-25: 启用静态系统代理期间暂停 PAC, 避免已有 PAC 架空静态代理。
                allOk = runNetworkSetup(["-setautoproxystate", svc, "off"]).ok && allOk
                allOk = runNetworkSetup(["-setwebproxy", svc, host, portStr]).ok && allOk
                allOk = runNetworkSetup(["-setsecurewebproxy", svc, host, portStr]).ok && allOk
                allOk = runNetworkSetup(["-setsocksfirewallproxy", svc, host, portStr]).ok && allOk
                allOk = runNetworkSetup(["-setwebproxystate", svc, "on"]).ok && allOk
                allOk = runNetworkSetup(["-setsecurewebproxystate", svc, "on"]).ok && allOk
                allOk = runNetworkSetup(["-setsocksfirewallproxystate", svc, "on"]).ok && allOk
                allOk = runNetworkSetup(["-setproxybypassdomains", svc] + bypass).ok && allOk
                let web = readEndpoint(flag: "-getwebproxy", service: svc)
                let secure = readEndpoint(flag: "-getsecurewebproxy", service: svc)
                if !Self.endpointPointsTo(web, host: host, port: port)
                    || !Self.endpointPointsTo(secure, host: host, port: port) {
                    allOk = false
                }
            }
            return allOk
        }
    }

    @discardableResult
    func disableSystemProxy() -> Bool {
        queue.sync {
            disableLocked()
            return activeServices.isEmpty
        }
    }

    private func disableLocked() {
        // No record of anything we enabled → do nothing. The old code fell back to
        // "every network service", so a failed connect() or the double cleanup at exit
        // wiped the user's own system proxy settings.
        guard !activeServices.isEmpty else { return }

        var remaining: [String] = []
        for svc in activeServices {
            var ok = true
            if let snap = snapshot[svc] {
                ok = restore(snap.web, flag: "-setwebproxy", stateFlag: "-setwebproxystate", service: svc) && ok
                ok = restore(snap.secureWeb, flag: "-setsecurewebproxy", stateFlag: "-setsecurewebproxystate", service: svc) && ok
                ok = restore(snap.socks, flag: "-setsocksfirewallproxy", stateFlag: "-setsocksfirewallproxystate", service: svc) && ok
                ok = restoreAutoProxy(snap.autoProxy, service: svc) && ok
                // P1-25: 原先无绕过域时必须显式传 "Empty" 清空, 否则 *.cn/面板域名永久残留。
                let bypassArgs = Self.restoreBypassArgs(service: svc, bypass: snap.bypass)
                ok = runNetworkSetup(bypassArgs).ok && ok
            } else {
                ok = runNetworkSetup(["-setwebproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setsecurewebproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setsocksfirewallproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setautoproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setproxybypassdomains", svc, "Empty"]).ok && ok
            }
            if !ok {
                // Keep the record for this service so the next launch retries the cleanup
                // instead of leaving the proxy enabled with nobody knowing about it.
                remaining.append(svc)
            }
        }
        activeServices = remaining
        if remaining.isEmpty {
            snapshot = [:]
            try? FileManager.default.removeItem(at: stateURL)
        } else {
            saveState()
        }
    }

    private func restore(_ endpoint: ProxyEndpoint, flag: String, stateFlag: String, service: String) -> Bool {
        if endpoint.enabled && !endpoint.server.isEmpty && !endpoint.port.isEmpty {
            let a = runNetworkSetup([flag, service, endpoint.server, endpoint.port]).ok
            let b = runNetworkSetup([stateFlag, service, "on"]).ok
            return a && b
        }
        return runNetworkSetup([stateFlag, service, "off"]).ok
    }

    private func restoreAutoProxy(_ pac: AutoProxySnapshot?, service: String) -> Bool {
        guard let pac else { return true }
        if pac.enabled && !pac.url.isEmpty {
            let a = runNetworkSetup(["-setautoproxyurl", service, pac.url]).ok
            let b = runNetworkSetup(["-setautoproxystate", service, "on"]).ok
            return a && b
        }
        return runNetworkSetup(["-setautoproxystate", service, "off"]).ok
    }

    private func captureSnapshot(for service: String) -> ServiceSnapshot {
        ServiceSnapshot(
            web: readEndpoint(flag: "-getwebproxy", service: service),
            secureWeb: readEndpoint(flag: "-getsecurewebproxy", service: service),
            socks: readEndpoint(flag: "-getsocksfirewallproxy", service: service),
            bypass: readBypass(service),
            autoProxy: readAutoProxy(service)
        )
    }

    /// P0-05: 统一解析 networksetup 的 Enabled 字段 —— macOS 输出 "Yes"/"No" (而非 "1"/"0")。
    static func parseEnabledValue(_ raw: String) -> Bool {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "yes", "1", "true":
            return true
        default:
            return false
        }
    }

    /// 解析 `networksetup -getwebproxy / -getsecurewebproxy / -getsocksfirewallproxy` 输出。
    static func parseEndpointOutput(_ output: String) -> ProxyEndpoint {
        var endpoint = ProxyEndpoint(enabled: false, server: "", port: "")
        for line in output.components(separatedBy: .newlines) {
            let parts = line.split(separator: ":", maxSplits: 1).map {
                $0.trimmingCharacters(in: .whitespaces)
            }
            guard parts.count == 2 else { continue }
            switch parts[0].lowercased() {
            case "enabled":
                endpoint.enabled = parseEnabledValue(parts[1])
            case "server":
                endpoint.server = parts[1]
            case "port":
                endpoint.port = parts[1] == "0" ? "" : parts[1]
            default:
                break
            }
        }
        return endpoint
    }

    /// 解析 `networksetup -getautoproxyurl` 输出 (URL: ... / Enabled: Yes|No)。
    static func parseAutoProxyOutput(_ output: String) -> AutoProxySnapshot {
        var enabled = false
        var url = ""
        for line in output.components(separatedBy: .newlines) {
            let parts = line.split(separator: ":", maxSplits: 1).map {
                $0.trimmingCharacters(in: .whitespaces)
            }
            guard parts.count == 2 else { continue }
            switch parts[0].lowercased() {
            case "enabled":
                enabled = parseEnabledValue(parts[1])
            case "url":
                let val = parts[1]
                url = (val == "(null)" || val.isEmpty) ? "" : val
            default:
                break
            }
        }
        return AutoProxySnapshot(enabled: enabled && !url.isEmpty, url: url)
    }

    /// P1-25: 构造还原 bypass domains 的 networksetup 参数 (空列表显式传 "Empty")。
    static func restoreBypassArgs(service: String, bypass: [String]) -> [String] {
        if bypass.isEmpty {
            return ["-setproxybypassdomains", service, "Empty"]
        }
        return ["-setproxybypassdomains", service] + bypass
    }

    /// P1-25: 自环过滤 —— 若快照里原代理正是 ZeroProxy 自己 (127.0.0.1/localhost:<ownPort>),
    /// 视为未启用, 防止异常残留被误存为"用户原有代理"导致断连后自环黑洞。
    static func sanitizeSnapshotForLoopback(_ snap: ServiceSnapshot, ownPort: Int = 2080) -> ServiceSnapshot {
        let portStr = String(ownPort)
        func clean(_ ep: ProxyEndpoint) -> ProxyEndpoint {
            let host = ep.server.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let isOwnLoopback = (host == "127.0.0.1" || host == "localhost" || host == "::1")
                && ep.port.trimmingCharacters(in: .whitespacesAndNewlines) == portStr
            if isOwnLoopback {
                return ProxyEndpoint(enabled: false, server: "", port: "")
            }
            return ep
        }
        return ServiceSnapshot(
            web: clean(snap.web),
            secureWeb: clean(snap.secureWeb),
            socks: clean(snap.socks),
            bypass: snap.bypass,
            autoProxy: snap.autoProxy
        )
    }

    private func readEndpoint(flag: String, service: String) -> ProxyEndpoint {
        let result = runNetworkSetup([flag, service])
        guard result.ok else {
            return ProxyEndpoint(enabled: false, server: "", port: "")
        }
        return Self.parseEndpointOutput(result.output)
    }

    private func readAutoProxy(_ service: String) -> AutoProxySnapshot {
        let result = runNetworkSetup(["-getautoproxyurl", service])
        guard result.ok else {
            return AutoProxySnapshot(enabled: false, url: "")
        }
        return Self.parseAutoProxyOutput(result.output)
    }

    private func readBypass(_ service: String) -> [String] {
        let result = runNetworkSetup(["-getproxybypassdomains", service])
        guard result.ok else { return [] }
        return result.output
            .components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && !$0.hasPrefix("There aren") }
    }

    private func loadState() -> StateFile? {
        guard let data = try? Data(contentsOf: stateURL) else { return nil }
        // Tolerate the legacy format (a bare [String] of services) left by older builds.
        if let legacy = try? JSONDecoder().decode([String].self, from: data), !legacy.isEmpty {
            return StateFile(services: legacy, snapshot: nil)
        }
        return try? JSONDecoder().decode(StateFile.self, from: data)
    }

    private func saveState() {
        let state = StateFile(services: activeServices, snapshot: snapshot.isEmpty ? nil : snapshot)
        if let data = try? JSONEncoder().encode(state) {
            try? data.write(to: stateURL, options: .atomic)
        }
    }

    private func activeNetworkServices() -> [String] {
        let result = runNetworkSetup(["-listallnetworkservices"])
        guard result.ok else { return [] }
        return result.output
            .components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { line in
                !line.isEmpty
                    && !line.hasPrefix("An asterisk")
                    && !line.hasPrefix("*")
                    && !line.lowercased().contains("bluetooth")
                    && !line.lowercased().contains("vpn")
            }
    }

    private func runNetworkSetup(_ args: [String]) -> (ok: Bool, output: String) {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/sbin/networksetup")
        proc.arguments = args
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice  // P2(3): 不读的 Pipe 会堵死子进程
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            return (proc.terminationStatus == 0, String(data: data, encoding: .utf8) ?? "")
        } catch {
            return (false, "")
        }
    }
}
