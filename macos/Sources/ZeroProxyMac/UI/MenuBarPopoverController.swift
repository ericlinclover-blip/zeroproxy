import AppKit
import Combine
import SwiftUI

/// 菜单栏气泡面板：用 `NSStatusItem`（图标 + 可选速率文字）替代 `MenuBarExtra`，
/// 下拉一个无边框透明 `NSPanel`，内容为气泡形状的 `MenuBarView`，尾巴尖居中、朝上指向状态栏图标。
/// 相比 `.menuBarExtraStyle(.window)`，这里能完全控制：大圆角、尾巴、居中定位、点击外部关闭。
@MainActor
final class MenuBarPopoverController: NSObject {
    private let controller: ConnectionController
    private var statusItem: NSStatusItem?
    private var panel: NSPanel?
    private var hosting: NSHostingController<MenuBarView>?
    private var globalMonitor: Any?
    private var localMonitor: Any?
    private var cancellables = Set<AnyCancellable>()

    init(controller: ConnectionController) {
        self.controller = controller
        super.init()
    }

    func start() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        item.button?.target = self
        item.button?.action = #selector(togglePopover(_:))
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        updateStatusButton()

        // 状态/速率变化 → 刷新图标与文字；面板可见时同步重排（内容高度可能变）。
        controller.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                DispatchQueue.main.async {
                    self?.updateStatusButton()
                    self?.repositionAndResizeIfVisible()
                }
            }
            .store(in: &cancellables)
    }

    // MARK: - Status button

    private func updateStatusButton() {
        guard let button = statusItem?.button else { return }
        button.image = MenuBarIcon.image(for: controller.phase)
        if controller.showMenuBarSpeed && controller.phase == .connected {
            let speed = ByteFormatter.compactSpeed(controller.telemetry.downBytesPerSec + controller.telemetry.upBytesPerSec)
            button.title = speed
            button.font = NSFont.monospacedDigitSystemFont(ofSize: 11, weight: .medium)
        } else {
            button.title = ""
        }
    }

    // MARK: - Toggle

    @objc private func togglePopover(_ sender: Any?) {
        if let panel, panel.isVisible {
            closePopover()
        } else {
            showPopover()
        }
    }

    // MARK: - Show / close

    private func showPopover() {
        if panel == nil {
            let view = MenuBarView(controller: controller) { [weak self] in
                self?.closePopover()
                AppCoordinator.shared.showMainWindow()
            }
            let h = NSHostingController(rootView: view)
            h.sizingOptions = .preferredContentSize

            let p = NSPanel(
                contentRect: NSRect(x: 0, y: 0, width: 1, height: 1),
                styleMask: [.borderless, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = false               // 阴影由 SwiftUI .shadow 绘制，跟随气泡轮廓（含尾巴）
            p.level = .statusBar
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
            p.hidesOnDeactivate = false
            p.becomesKeyOnlyIfNeeded = true
            p.contentViewController = h

            panel = p
            hosting = h
        }
        guard let panel, let hosting else { return }

        sizeAndPosition(panel: panel, hosting: hosting)
        panel.makeKeyAndOrderFront(nil)
        installMonitors()
    }

    private func sizeAndPosition(panel: NSPanel, hosting: NSHostingController<MenuBarView>) {
        guard let button = statusItem?.button, let buttonWindow = button.window else {
            // 兜底：贴屏幕顶部居中
            if let screen = NSScreen.main {
                let fit = self.fittingSize(hosting: hosting)
                panel.setContentSize(fit)
                let x = screen.frame.midX - fit.width / 2
                let y = screen.frame.maxY - fit.height
                panel.setFrameOrigin(NSPoint(x: x, y: y))
            }
            return
        }
        let fit = fittingSize(hosting: hosting)
        panel.setContentSize(fit)

        // 状态栏按钮在屏幕坐标 (原点左下) 里的矩形
        let buttonFrame = button.convert(button.bounds, to: nil)
        let screenFrame = buttonWindow.convertToScreen(buttonFrame)

        // 尾巴尖 = 气泡顶边中点；面板内容顶部有 shadowPadding 的留白
        let tipX = screenFrame.midX
        let tipY = screenFrame.minY - MenuBarBubbleMetrics.tailGap
        let originX = tipX - fit.width / 2
        let originY = tipY - (fit.height - MenuBarBubbleMetrics.shadowPadding)
        panel.setFrameOrigin(NSPoint(x: originX, y: originY))
    }

    private func fittingSize(hosting: NSHostingController<MenuBarView>) -> NSSize {
        hosting.view.layoutSubtreeIfNeeded()
        let fit = hosting.view.fittingSize
        // 兜底防 0（SwiftUI 偶发首次测量为空）
        let w = max(fit.width, MenuBarBubbleMetrics.contentWidth + 2 * MenuBarBubbleMetrics.shadowPadding)
        let h = max(fit.height, 200)
        return NSSize(width: w, height: h)
    }

    private func repositionAndResizeIfVisible() {
        guard let panel, panel.isVisible, let hosting else { return }
        hosting.view.layoutSubtreeIfNeeded()
        let newFit = hosting.view.fittingSize
        guard abs(newFit.height - panel.frame.height) > 0.5 else { return }
        sizeAndPosition(panel: panel, hosting: hosting)
    }

    private func closePopover() {
        panel?.orderOut(nil)
        removeMonitors()
    }

    // MARK: - Dismiss on outside click / Esc

    private func installMonitors() {
        removeMonitors()
        globalMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] event in
            self?.handleOutsideClick(event)
        }
        localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .keyDown]) { [weak self] event in
            if event.type == .keyDown && event.keyCode == 53 {  // Esc
                self?.closePopover()
                return nil
            }
            self?.handleOutsideClick(event)
            return event
        }
    }

    private func handleOutsideClick(_ event: NSEvent) {
        guard let panel, panel.isVisible else { return }
        let loc = NSEvent.mouseLocation  // 屏幕坐标 (原点左下)
        if panel.frame.contains(loc) { return }
        // 点在状态栏按钮上 → 交给 toggle 处理，避免全局监视器与按钮动作竞争
        if let button = statusItem?.button, let win = button.window {
            let bf = win.convertToScreen(button.convert(button.bounds, to: nil))
            if bf.contains(loc) { return }
        }
        closePopover()
    }

    private func removeMonitors() {
        if let m = globalMonitor { NSEvent.removeMonitor(m); globalMonitor = nil }
        if let m = localMonitor { NSEvent.removeMonitor(m); localMonitor = nil }
    }
}
