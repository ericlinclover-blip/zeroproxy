import AppKit
import SwiftUI

@MainActor
final class AppCoordinator {
    static let shared = AppCoordinator()
    let controller = ConnectionController()
    var openMainWindowHandler: (() -> Void)?

    private init() {}

    func showMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        if let win = NSApp.windows.first(where: { $0.identifier?.rawValue == "main" || $0.title == "ZeroProxy" }) {
            win.makeKeyAndOrderFront(nil)
        } else {
            openMainWindowHandler?()
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var signalSources: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        installSignalHandlers()
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        Task { @MainActor in
            AppCoordinator.shared.showMainWindow()
            for url in urls {
                AppCoordinator.shared.controller.handleIncomingURL(url)
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            Task { @MainActor in
                AppCoordinator.shared.showMainWindow()
            }
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        // Guaranteed synchronous proxy teardown before process exit.
        MainActor.assumeIsolated {
            AppCoordinator.shared.controller.cleanupBeforeTermination()
        }
    }

    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                MainActor.assumeIsolated {
                    AppCoordinator.shared.controller.cleanupBeforeTermination()
                    NSApp.terminate(nil)
                }
            }
            source.resume()
            signalSources.append(source)
        }
    }
}

private struct WindowConfigurator: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            guard let window = view.window else { return }
            window.titleVisibility = .hidden
            window.titlebarAppearsTransparent = true
            window.styleMask.insert(.fullSizeContentView)
            window.isOpaque = false
            window.backgroundColor = .clear
            window.isMovableByWindowBackground = true
            window.hasShadow = true
            window.standardWindowButton(.closeButton)?.isHidden = true
            window.standardWindowButton(.miniaturizeButton)?.isHidden = true
            window.standardWindowButton(.zoomButton)?.isHidden = true
            window.center()
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}

@main
struct ZeroProxyMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @ObservedObject private var controller = AppCoordinator.shared.controller
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        Window("ZeroProxy", id: "main") {
            MainWindowView(controller: controller)
                .background(WindowConfigurator())
                .onAppear {
                    AppCoordinator.shared.openMainWindowHandler = {
                        openWindow(id: "main")
                    }
                }
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentSize)

        MenuBarExtra {
            MenuBarView(controller: controller) {
                openWindow(id: "main")
                AppCoordinator.shared.showMainWindow()
            }
        } label: {
            HStack(spacing: 4) {
                Image(nsImage: MenuBarIcon.image(for: controller.phase))
                if controller.showMenuBarSpeed && controller.phase == .connected {
                    Text(ByteFormatter.compactSpeed(controller.telemetry.downBytesPerSec + controller.telemetry.upBytesPerSec))
                        .font(.system(size: 11, weight: .medium, design: .monospaced))
                        .monospacedDigit()
                }
            }
        }
        .menuBarExtraStyle(.window)
    }
}
