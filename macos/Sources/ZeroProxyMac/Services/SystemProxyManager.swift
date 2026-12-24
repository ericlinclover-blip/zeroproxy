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

    private struct ProxyEndpoint: Codable {
        var enabled: Bool
        var server: String
        var port: String
    }

    private struct ServiceSnapshot: Codable {
        var web: ProxyEndpoint
        var secureWeb: ProxyEndpoint
        var socks: ProxyEndpoint
        var bypass: [String]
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
            guard let state = loadState(), !state.services.isEmpty else { return }
            activeServices = state.services
            snapshot = state.snapshot ?? [:]
            disableLocked()
        }
    }

    func enableSystemProxy(host: String = "127.0.0.1", port: Int, extraBypass: [String] = []) {
        queue.sync {
            let services = activeNetworkServices()
            guard !services.isEmpty else { return }
            // Capture the pre-existing configuration BEFORE we overwrite it — but only
            // for services we have not already taken over (a hot reload / network shift
            // re-enables what we already own; overwriting the snapshot would record our
            // own 127.0.0.1 proxy as "what the user had before").
            for svc in services where snapshot[svc] == nil {
                snapshot[svc] = captureSnapshot(for: svc)
            }
            activeServices = Array(Set(activeServices).union(services)).sorted()
            saveState()

            let bypass = Array(Set(bypassDomains + extraBypass)).sorted()
            let portStr = String(port)
            for svc in services {
                _ = runNetworkSetup(["-setwebproxy", svc, host, portStr])
                _ = runNetworkSetup(["-setsecurewebproxy", svc, host, portStr])
                _ = runNetworkSetup(["-setsocksfirewallproxy", svc, host, portStr])
                _ = runNetworkSetup(["-setwebproxystate", svc, "on"])
                _ = runNetworkSetup(["-setsecurewebproxystate", svc, "on"])
                _ = runNetworkSetup(["-setsocksfirewallproxystate", svc, "on"])
                _ = runNetworkSetup(["-setproxybypassdomains", svc] + bypass)
            }
        }
    }

    func disableSystemProxy() {
        queue.sync { disableLocked() }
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
                if !snap.bypass.isEmpty {
                    ok = runNetworkSetup(["-setproxybypassdomains", svc] + snap.bypass).ok && ok
                }
            } else {
                ok = runNetworkSetup(["-setwebproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setsecurewebproxystate", svc, "off"]).ok && ok
                ok = runNetworkSetup(["-setsocksfirewallproxystate", svc, "off"]).ok && ok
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

    private func captureSnapshot(for service: String) -> ServiceSnapshot {
        ServiceSnapshot(
            web: readEndpoint(flag: "-getwebproxy", service: service),
            secureWeb: readEndpoint(flag: "-getsecurewebproxy", service: service),
            socks: readEndpoint(flag: "-getsocksfirewallproxy", service: service),
            bypass: readBypass(service)
        )
    }

    private func readEndpoint(flag: String, service: String) -> ProxyEndpoint {
        let result = runNetworkSetup([flag, service])
        guard result.ok else {
            return ProxyEndpoint(enabled: false, server: "", port: "")
        }
        var endpoint = ProxyEndpoint(enabled: false, server: "", port: "")
        for line in result.output.components(separatedBy: .newlines) {
            let parts = line.split(separator: ":", maxSplits: 1).map {
                $0.trimmingCharacters(in: .whitespaces)
            }
            guard parts.count == 2 else { continue }
            switch parts[0].lowercased() {
            case "enabled":
                endpoint.enabled = parts[1] == "1"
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
        proc.standardError = Pipe()
        do {
            try proc.run()
            proc.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            return (proc.terminationStatus == 0, String(data: data, encoding: .utf8) ?? "")
        } catch {
            return (false, "")
        }
    }
}
