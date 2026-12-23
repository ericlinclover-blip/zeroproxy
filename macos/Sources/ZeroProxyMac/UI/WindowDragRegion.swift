import AppKit
import SwiftUI

/// 可按住拖拽移动窗口的区域。
///
/// 为什么需要它: `isMovableByWindowBackground` 只在窗口中**没有任何视图覆盖**的
/// 地方生效。主界面是一整块 SwiftUI 内容 (ZStack 全屏铺满), 唯一裸露的区域曾经是
/// 标题栏安全区留下的顶部透明带 —— 于是用户只能捏着那条带子挪窗口。
///
/// 现在的做法分两半:
/// 1. 主视图 `.ignoresSafeArea()` 消掉透明带 (卡片填满整个窗口);
/// 2. 本拖拽区垫在顶栏 (含上边距) 底下当背景 —— 按钮浮在前台先收到自己的点击,
///    顶栏的空白处落到这个视图上, `performDrag` 让窗口跟着鼠标走。
///
/// 这也是 macOS 无标题栏窗口的常规做法 (Bartender / Ice 一类菜单栏工具同款)。
struct WindowDragRegion: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        DragCatcherView()
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}

private final class DragCatcherView: NSView {
    override func mouseDown(with event: NSEvent) {
        // performDrag 接管本次鼠标事件: 窗口立即开始跟随鼠标移动,
        // 松手即停 —— 与系统标题栏的拖拽手感一致。
        window?.performDrag(with: event)
    }
}