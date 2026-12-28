import AppKit
import SwiftUI

@MainActor
final class AppCoordinator {
    static let shared = AppCoordinator()
    let controller = ConnectionController()
    var openMainWindowHandler: (() -> Void)?
    var menuBarPopover: MenuBarPopoverController?

    private init() {}

    func startMenuBarPopover() {
        let popover = MenuBarPopoverController(controller: controller)
        popover.start()
        menuBarPopover = popover
    }

    func showMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        if let win = NSApp.windows.first(where: { $0.identifier?.rawValue == "main" || $0.title == "ZeroProxy" }) {
            if win.isMiniaturized {
                win.deminiaturize(nil)
            }
            win.makeKeyAndOrderFront(nil)
        } else {
            openMainWindowHandler?()
        }
    }

    /// 统一深链 / .zpconnect 入口：AppDelegate.application(_:open:) 与 SwiftUI .onOpenURL 双通道均汇入此处，
    /// 由 ConnectionController 内部去重，确保运行中跨面板一键切换绝不漏接、也不重复消耗一次性配对码。
    func handleIncomingURL(_ url: URL) {
        showMainWindow()
        controller.handleIncomingURL(url)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var signalSources: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        installSignalHandlers()
        MainActor.assumeIsolated {
            AppCoordinator.shared.startMenuBarPopover()
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        Task { @MainActor in
            for url in urls {
                AppCoordinator.shared.handleIncomingURL(url)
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

    // 菜单栏图标常驻：关闭主窗口只隐藏面板、不退出程序；
    // 真正退出走菜单栏气泡面板右下角的 power 图标 (NSApp.terminate)。
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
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
                .onOpenURL { url in
                    AppCoordinator.shared.handleIncomingURL(url)
                }
        }
        .handlesExternalEvents(matching: ["*"])
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentSize)

        // 菜单栏气泡面板由 MenuBarPopoverController 管理（NSStatusItem + 无边框 NSPanel），
        // 以便实现大圆角气泡 + 尾巴居中指向图标 + 点击外部关闭，这是 MenuBarExtra 做不到的。
    }
}
