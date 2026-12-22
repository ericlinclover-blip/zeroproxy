import AppKit
import Foundation
import Network

/// Watches Wi-Fi/Ethernet interface transitions and macOS sleep/wake cycles
/// so ZeroProxy Mac recovers transparently with zero user intervention.
final class NetworkWatcher {
    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "com.zeroproxy.mac.netwatch")
    private var lastSignature = ""
    private var debounceWork: DispatchWorkItem?
    private var wakeObserver: NSObjectProtocol?

    var onNetworkShift: (() -> Void)?

    func start() {
        monitor.pathUpdateHandler = { [weak self] path in
            guard let self else { return }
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
        debounceWork?.cancel()
    }

    private func scheduleNotify(delay: TimeInterval = 1.4) {
        debounceWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            DispatchQueue.main.async {
                self?.onNetworkShift?()
            }
        }
        debounceWork = work
        queue.asyncAfter(deadline: .now() + delay, execute: work)
    }
}
