import Foundation

/// Atomic macOS System Proxy manager with crash-safe recovery.
/// Configures HTTP / HTTPS / SOCKS5 proxies across active physical network services
/// without password prompts, and persists touched services so any abnormal exit cleans up cleanly.
final class SystemProxyManager {
    static let shared = SystemProxyManager()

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

    private var activeServices: [String] = []

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        stateURL = support.appendingPathComponent("active_proxy_services.json")
    }

    func cleanupStaleProxyIfNeeded() {
        guard let data = try? Data(contentsOf: stateURL),
              let saved = try? JSONDecoder().decode([String].self, from: data),
              !saved.isEmpty else {
            return
        }
        activeServices = saved
        disableSystemProxy()
    }

    func enableSystemProxy(host: String = "127.0.0.1", port: Int, extraBypass: [String] = []) {
        let services = activeNetworkServices()
        guard !services.isEmpty else { return }
        activeServices = services
        if let data = try? JSONEncoder().encode(services) {
            try? data.write(to: stateURL, options: .atomic)
        }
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

    func disableSystemProxy() {
        let targets = activeServices.isEmpty ? activeNetworkServices() : activeServices
        for svc in targets {
            _ = runNetworkSetup(["-setwebproxystate", svc, "off"])
            _ = runNetworkSetup(["-setsecurewebproxystate", svc, "off"])
            _ = runNetworkSetup(["-setsocksfirewallproxystate", svc, "off"])
        }
        activeServices = []
        try? FileManager.default.removeItem(at: stateURL)
    }

    private func activeNetworkServices() -> [String] {
        guard let out = runNetworkSetup(["-listallnetworkservices"]) else { return [] }
        return out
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

    @discardableResult
    private func runNetworkSetup(_ args: [String]) -> String? {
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
            return String(data: data, encoding: .utf8)
        } catch {
            return nil
        }
    }
}
