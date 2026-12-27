import AppKit
import Foundation
import Network

/// Watches Wi-Fi/Ethernet interface transitions and macOS sleep/wake cycles
/// so ZeroProxy Mac recovers transparently with zero user intervention.
final class NetworkWatcher {
    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "com.zeroproxy.mac.netwatch")
    private let netTypeLock = NSLock()
    private var _currentNetType = "unknown"
    private var lastSignature = ""
    private var debounceWork: DispatchWorkItem?
    private var suppressUntil: Date = .distantPast
    private var wakeObserver: NSObjectProtocol?

    var onNetworkShift: (() -> Void)?

    /// 过滤虚拟隧道/本地回环/点对点接口，避免 TUN 模式启停 utun 时把自身虚拟网卡变化误判为物理网络切换。
    static func isVirtualTunnelInterface(_ name: String) -> Bool {
        let lower = name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return lower.hasPrefix("utun")
            || lower.hasPrefix("ipsec")
            || lower.hasPrefix("ppp")
            || lower.hasPrefix("lo")
            || lower.hasPrefix("awdl")
            || lower.hasPrefix("llw")
    }

    static func physicalInterfaceSignature(status: NWPath.Status, interfaceNames: [String]) -> String {
        let physical = interfaceNames
            .filter { !isVirtualTunnelInterface($0) }
            .sorted()
            .joined(separator: ",")
        return "\(status):\(physical)"
    }

    /// 模式切换 / 主动启停期间短暂抑制网络变动回调，防止旧 utun 卸载事件与新模式连接竞态。
    func suppressNotifications(for seconds: TimeInterval) {
        let until = Date().addingTimeInterval(max(0, seconds))
        queue.async { [weak self] in
            guard let self else { return }
            if until > self.suppressUntil {
                self.suppressUntil = until
            }
            self.debounceWork?.cancel()
            self.debounceWork = nil
        }
    }

    /// 当前主网络接口类型 (wifi / ethernet / cellular / unknown, 供心跳聚合上报)。
    var currentNetType: String {
        netTypeLock.lock()
        defer { netTypeLock.unlock() }
        return _currentNetType
    }

    private func updateNetType(from path: NWPath) {
        let next: String
        if path.usesInterfaceType(.wifi) {
            next = "wifi"
        } else if path.usesInterfaceType(.wiredEthernet) {
            next = "ethernet"
        } else if path.usesInterfaceType(.cellular) {
            next = "cellular"
        } else {
            next = "unknown"
        }
        netTypeLock.lock()
        _currentNetType = next
        netTypeLock.unlock()
    }

    func start() {
        monitor.pathUpdateHandler = { [weak self] path in
            guard let self else { return }
            self.updateNetType(from: path)
            let sig = Self.physicalInterfaceSignature(
                status: path.status,
                interfaceNames: path.availableInterfaces.map(\.name)
            )
            if self.lastSignature.isEmpty {
                self.lastSignature = sig
                return
            }
            if sig != self.lastSignature {
                self.lastSignature = sig
                if path.status == .satisfied && Date() >= self.suppressUntil {
                    self.scheduleNotify()
                }
            }
        }
        monitor.start(queue: queue)

        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.scheduleNotify(delay: 1.8)
        }
    }

    func stop() {
        monitor.cancel()
        if let obs = wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
            wakeObserver = nil
        }
        queue.async { [weak self] in
            self?.debounceWork?.cancel()
            self?.debounceWork = nil
        }
    }

    /// P1-26: 统一派发到串行 queue 修改 debounceWork, 消除主线程 didWakeNotification 与 netwatch 队列的数据竞争。
    private func scheduleNotify(delay: TimeInterval = 1.4) {
        queue.async { [weak self] in
            guard let self else { return }
            self.debounceWork?.cancel()
            let work = DispatchWorkItem { [weak self] in
                guard let self, Date() >= self.suppressUntil else { return }
                DispatchQueue.main.async {
                    self.onNetworkShift?()
                }
            }
            self.debounceWork = work
            self.queue.asyncAfter(deadline: .now() + delay, execute: work)
        }
    }
}
