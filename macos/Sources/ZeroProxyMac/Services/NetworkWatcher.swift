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
    private var wakeObserver: NSObjectProtocol?

    var onNetworkShift: (() -> Void)?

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
            let ifaces = path.availableInterfaces.map(\.name).sorted().joined(separator: ",")
            let sig = "\(path.status):\(ifaces)"
            if self.lastSignature.isEmpty {
                self.lastSignature = sig
                return
            }
            if sig != self.lastSignature {
                self.lastSignature = sig
                if path.status == .satisfied {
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
                DispatchQueue.main.async {
                    self?.onNetworkShift?()
                }
            }
            self.debounceWork = work
            self.queue.asyncAfter(deadline: .now() + delay, execute: work)
        }
    }
}
