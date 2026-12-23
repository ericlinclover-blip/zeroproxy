import SwiftUI

/// 菜单栏气泡的共享几何度量（形状 + 面板控制器都引用，避免两处漂移）。
enum MenuBarBubbleMetrics {
    static let contentWidth: CGFloat = 318
    static let shadowPadding: CGFloat = 22
    static let tailGap: CGFloat = 2        // 尾巴尖与菜单栏底边之间的空隙
    static let shadowRadius: CGFloat = 14
    static let shadowY: CGFloat = 6
}

/// 菜单栏下拉「气泡聊天窗口」轮廓：大圆角矩形 + 顶部正中央一条指向状态栏图标的三角尾巴。
/// 尾巴尖居中、朝上指向菜单栏图标；四角用大连续圆角营造气泡感（参考 Eric 给的气泡聊天窗口图）。
struct MenuBarBubbleShape: Shape {
    static let cornerRadius: CGFloat = 24
    static let tailHeight: CGFloat = 10
    static let tailWidth: CGFloat = 18

    var cornerRadius: CGFloat = MenuBarBubbleShape.cornerRadius
    var tailHeight: CGFloat = MenuBarBubbleShape.tailHeight
    var tailWidth: CGFloat = MenuBarBubbleShape.tailWidth

    func path(in rect: CGRect) -> Path {
        let r = min(cornerRadius, rect.height / 2)
        let th = min(tailHeight, rect.height / 2)
        let half = tailWidth / 2
        let tipX = rect.midX
        let bodyTop = rect.minY + th

        var p = Path()
        // 尾巴尖 (顶部正中央, 朝上)
        p.move(to: CGPoint(x: tipX, y: rect.minY))
        // 尾巴右侧 -> 上边 -> 右上圆角
        p.addLine(to: CGPoint(x: tipX + half, y: bodyTop))
        p.addLine(to: CGPoint(x: rect.maxX - r, y: bodyTop))
        p.addArc(center: CGPoint(x: rect.maxX - r, y: bodyTop + r), radius: r,
                 startAngle: .degrees(-90), endAngle: .degrees(0), clockwise: false)
        // 右边 -> 右下圆角
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY - r))
        p.addArc(center: CGPoint(x: rect.maxX - r, y: rect.maxY - r), radius: r,
                 startAngle: .degrees(0), endAngle: .degrees(90), clockwise: false)
        // 底边 -> 左下圆角
        p.addLine(to: CGPoint(x: rect.minX + r, y: rect.maxY))
        p.addArc(center: CGPoint(x: rect.minX + r, y: rect.maxY - r), radius: r,
                 startAngle: .degrees(90), endAngle: .degrees(180), clockwise: false)
        // 左边 -> 左上圆角
        p.addLine(to: CGPoint(x: rect.minX, y: bodyTop + r))
        p.addArc(center: CGPoint(x: rect.minX + r, y: bodyTop + r), radius: r,
                 startAngle: .degrees(180), endAngle: .degrees(270), clockwise: false)
        // 上边左侧 -> 尾巴左侧 -> 闭合
        p.addLine(to: CGPoint(x: tipX - half, y: bodyTop))
        p.closeSubpath()
        return p
    }
}
