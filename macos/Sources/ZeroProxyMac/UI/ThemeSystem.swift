import AppKit
import SwiftUI

enum ZPTheme: String, CaseIterable {
    case light
    case dark

    var toggled: ZPTheme { self == .dark ? .light : .dark }

    var nsAppearance: NSAppearance? {
        NSAppearance(named: self == .dark ? .darkAqua : .aqua)
    }

    var colorScheme: ColorScheme {
        self == .dark ? .dark : .light
    }

    static func initial() -> ZPTheme {
        if let saved = UserDefaults.standard.string(forKey: "zp.theme"),
           let parsed = ZPTheme(rawValue: saved) {
            return parsed
        }
        let match = NSApp?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua])
        return match == .darkAqua ? .dark : .light
    }
}

enum ZPLang: String, CaseIterable {
    case zh
    case en

    var toggled: ZPLang { self == .zh ? .en : .zh }
    var toggleBadge: String { self == .zh ? "EN" : "中" }

    static func initial() -> ZPLang {
        if let saved = UserDefaults.standard.string(forKey: "zp.lang"),
           let parsed = ZPLang(rawValue: saved) {
            return parsed
        }
        return .zh
    }
}

/// 1:1 native SwiftUI mapping of ZeroProxy Design System v5 (backend/static/app/style/tokens.css).
struct ZPPalette {
    let isDark: Bool

    let bgTint: Color
    let cardFill: Color
    let cardFillStrong: Color
    let pillFill: Color
    let trackFill: Color
    let border: Color
    let borderSoft: Color
    let topBevel: Color
    let ink: Color
    let sub: Color
    let muted: Color
    let accent: Color
    let accent2: Color
    let accentSoft: Color
    let teal: Color
    let ok: Color
    let warn: Color
    let err: Color
    let meshA: Color
    let meshB: Color
    let meshC: Color
    let gridLine: Color
    let windowShadow: Color

    static func forTheme(_ theme: ZPTheme) -> ZPPalette {
        if theme == .dark {
            return ZPPalette(
                isDark: true,
                bgTint: Color(red: 0.027, green: 0.031, blue: 0.047).opacity(0.80),
                cardFill: Color(red: 0.071, green: 0.078, blue: 0.110).opacity(0.68),
                cardFillStrong: Color(red: 0.094, green: 0.106, blue: 0.149).opacity(0.80),
                pillFill: Color(red: 0.110, green: 0.122, blue: 0.173).opacity(0.68),
                trackFill: Color.white.opacity(0.065),
                border: Color.white.opacity(0.11),
                borderSoft: Color.white.opacity(0.065),
                topBevel: Color.white.opacity(0.22),
                ink: Color(red: 0.973, green: 0.980, blue: 0.988),
                sub: Color(red: 0.580, green: 0.639, blue: 0.722),
                muted: Color(red: 0.580, green: 0.639, blue: 0.722).opacity(0.75),
                accent: Color(red: 0.039, green: 0.518, blue: 1.000),      // #0a84ff
                accent2: Color(red: 0.388, green: 0.400, blue: 0.945),     // #6366f1
                accentSoft: Color(red: 0.039, green: 0.518, blue: 1.000).opacity(0.18),
                teal: Color(red: 0.176, green: 0.831, blue: 0.749),        // #2dd4bf
                ok: Color(red: 0.290, green: 0.871, blue: 0.502),          // #4ade80
                warn: Color(red: 0.984, green: 0.749, blue: 0.141),        // #fbbf24
                err: Color(red: 0.984, green: 0.443, blue: 0.522),         // #fb7185
                meshA: Color(red: 0.039, green: 0.518, blue: 1.000).opacity(0.20),
                meshB: Color(red: 0.388, green: 0.400, blue: 0.945).opacity(0.16),
                meshC: Color(red: 0.078, green: 0.722, blue: 0.651).opacity(0.14),
                gridLine: Color.white.opacity(0.032),
                windowShadow: Color.black.opacity(0.55)
            )
        } else {
            return ZPPalette(
                isDark: false,
                bgTint: Color(red: 0.937, green: 0.953, blue: 0.980).opacity(0.78),
                cardFill: Color.white.opacity(0.74),
                cardFillStrong: Color.white.opacity(0.90),
                pillFill: Color.white.opacity(0.68),
                trackFill: Color(red: 0.059, green: 0.090, blue: 0.165).opacity(0.055),
                border: Color(red: 0.059, green: 0.090, blue: 0.165).opacity(0.10),
                borderSoft: Color(red: 0.059, green: 0.090, blue: 0.165).opacity(0.06),
                topBevel: Color.white.opacity(0.96),
                ink: Color(red: 0.043, green: 0.067, blue: 0.125),          // #0b1120
                sub: Color(red: 0.278, green: 0.333, blue: 0.412),          // #475569
                muted: Color(red: 0.278, green: 0.333, blue: 0.412).opacity(0.72),
                accent: Color(red: 0.000, green: 0.478, blue: 1.000),       // #007aff
                accent2: Color(red: 0.345, green: 0.337, blue: 0.839),      // #5856d6
                accentSoft: Color(red: 0.000, green: 0.478, blue: 1.000).opacity(0.12),
                teal: Color(red: 0.051, green: 0.580, blue: 0.533),         // #0d9488
                ok: Color(red: 0.086, green: 0.639, blue: 0.290),           // #16a34a
                warn: Color(red: 0.851, green: 0.467, blue: 0.024),         // #d97706
                err: Color(red: 0.882, green: 0.114, blue: 0.282),          // #e11d48
                meshA: Color(red: 0.220, green: 0.741, blue: 0.973).opacity(0.24),
                meshB: Color(red: 0.506, green: 0.549, blue: 0.973).opacity(0.20),
                meshC: Color(red: 0.176, green: 0.831, blue: 0.749).opacity(0.16),
                gridLine: Color(red: 0.059, green: 0.090, blue: 0.165).opacity(0.038),
                windowShadow: Color(red: 0.059, green: 0.090, blue: 0.165).opacity(0.16)
            )
        }
    }
}

/// Bilingual localized copy mirroring ZeroProxy's concise, craft-focused voice.
struct ZPStrings {
    let lang: ZPLang
    private var en: Bool { lang == .en }

    func headline(_ phase: ConnectionPhase) -> String {
        switch phase {
        case .unpaired: return en ? "Connect Your Network" : "轻触连接你的网络"
        case .disconnected: return en ? "Ready" : "已就绪"
        case .pairing: return en ? "Establishing Encrypted Link…" : "正在建立专属加密通道…"
        case .connecting: return en ? "Selecting Fastest Route…" : "正在接入最优线路…"
        case .connected: return en ? "Protected & Accelerated" : "安全加密已开启"
        case .disconnecting: return en ? "Disconnecting Smoothly…" : "正在平稳断开…"
        case .reconnecting: return en ? "Network Shifted · Healing…" : "网络变化，无感自愈中…"
        case .error: return en ? "Attention Needed" : "连接需要关注"
        }
    }

    func subtitle(_ phase: ConnectionPhase) -> String {
        switch phase {
        case .unpaired: return en ? "Zero-parameter setup · Per-device Keychain credential" : "零参数自动配置 · 独立设备加密凭据"
        case .disconnected: return en ? "Tap the switch or press Space for seamless acceleration" : "轻触中央开关或按空格键，即刻进入通透高速网络"
        case .pairing: return en ? "Exchanging one-time device credentials with your panel" : "正在与服务器交换一次性设备密钥"
        case .connecting: return en ? "Picking the lowest-latency protocol & securing traffic" : "自动优选最低延迟协议并接管系统流量"
        case .connected: return en ? "All-protocol smart routing · Silent background sync" : "全协议智能护航 · 后台静默同步"
        case .disconnecting: return en ? "Restoring original macOS network settings" : "正在恢复系统原始网络设置"
        case .reconnecting: return en ? "Re-locking optimal node after interface change" : "检测到网络切换，正在无缝重连"
        case .error(let msg): return msg
        }
    }

    func routingTitle(_ mode: RoutingMode) -> String {
        switch mode {
        case .smart: return en ? "Smart Split" : "智能分流"
        case .precision: return en ? "Precision" : "精细专线"
        case .global: return en ? "Global" : "全局护航"
        }
    }

    func takeoverTitle(_ mode: TakeoverMode) -> String {
        switch mode {
        case .smartProxy: return en ? "Smart Proxy" : "无感智能代理"
        case .enhancedTun: return en ? "System TUN" : "全局透明接管"
        }
    }

    func takeoverHint(_ mode: TakeoverMode) -> String {
        switch mode {
        case .smartProxy: return en ? "Zero-password · Instant" : "零密码秒连"
        case .enhancedTun: return en ? "All TCP / UDP / CLI" : "含终端 / UDP"
        }
    }

    var zeroParamTitle: String { en ? "No server parameters required" : "无需填写任何服务器参数" }
    var zeroParamHint: String {
        en
            ? "Click \"Connect My Mac\" in your ZeroProxy panel (Devices → Desktop), or drop a .zpconnect file here."
            : "在面板「设备 → 电脑」点击「一键连接我的 Mac」，或直接拖入 .zpconnect 文件"
    }
    var pastePlaceholder: String { en ? "Paste ZPM1~ code or zeroproxy:// link" : "粘贴 ZPM1~ 配对码或 zeroproxy:// 链接" }
    var pairAction: String { en ? "Pair" : "绑定" }
    var pasteButton: String { en ? "Paste Code" : "粘贴配对码" }
    var importButton: String { en ? "Import File" : "导入配对文件" }
    var dropHint: String { en ? "Drop to pair automatically" : "松开即自动完成零参数绑定" }
    var standbyBadge: String { en ? "Standby" : "待机" }
    var routingSection: String { en ? "ROUTING POLICY" : "分流策略" }
    var takeoverSection: String { en ? "TRAFFIC TAKEOVER" : "接管方式" }
    var syncConfig: String { en ? "Sync" : "同步配置" }
    var syncingConfig: String { en ? "Syncing…" : "同步中…" }
    var openPanel: String { en ? "Panel" : "打开面板" }
    var unbind: String { en ? "Unbind" : "解绑" }
    var confirmUnbind: String { en ? "Confirm Unbind" : "确认解绑" }
    var reprobeTip: String { en ? "Click to re-probe fastest node" : "点击立即重新测速优选节点" }
    var themeTip: String { en ? "Switch Light / Dark theme (⌘T)" : "切换白天 / 黑夜主题 (⌘T)" }
    var langTip: String { en ? "Switch to Chinese" : "Switch to English" }
    var prefsTip: String { en ? "Preferences & Sync (⌘,)" : "偏好与同步 (⌘,)" }
    var hideTip: String { en ? "Hide to Menu Bar (⌘W)" : "隐藏至菜单栏 (⌘W)" }

    // Menu bar
    var unpairedShort: String { en ? "Not paired yet" : "尚未绑定面板" }
    var connectBtn: String { en ? "Connect" : "连接" }
    var disconnectBtn: String { en ? "Disconnect" : "断开" }
    var busyBtn: String { en ? "Working…" : "处理中" }
    var openConsole: String { en ? "Open Console" : "打开主控台" }
    var quitApp: String { en ? "Quit" : "退出" }
}

/// ZeroProxy's signature cobalt-to-indigo rounded-square `Z` monogram badge (matches web `.logo .mark`).
struct ZPBrandMark: View {
    let palette: ZPPalette
    var size: CGFloat = 24

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.32, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [palette.accent, palette.accent2],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.32, style: .continuous)
                        .strokeBorder(
                            LinearGradient(
                                colors: [Color.white.opacity(0.50), Color.white.opacity(0.08)],
                                startPoint: .top,
                                endPoint: .bottom
                            ),
                            lineWidth: 0.75
                        )
                )
                .shadow(color: palette.accent.opacity(palette.isDark ? 0.45 : 0.36), radius: 6, y: 2)

            Text("Z")
                .font(.system(size: size * 0.54, weight: .heavy, design: .rounded))
                .foregroundStyle(.white)
        }
        .frame(width: size, height: size)
    }
}

/// Radial Liquid Glass optical sweep wave mirroring web `theme.js` (`PALETTE_TO_DARK` / `PALETTE_TO_LIGHT`).
struct ZPThemeSweepOverlay: View {
    let generation: Int
    let targetTheme: ZPTheme

    @State private var sweepStart: Date?

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { timeline in
            if let start = sweepStart {
                let elapsed = timeline.date.timeIntervalSince(start)
                if elapsed >= 0 && elapsed < 0.82 {
                    Canvas { ctx, size in
                        let p = elapsed / 0.82
                        let eased = 1.0 - pow(1.0 - p, 2.8)
                        let origin = CGPoint(x: size.width - 102, y: 28)
                        let maxR = hypot(size.width, size.height) * 1.15
                        let r = CGFloat(eased) * maxR
                        let fade = sin(p * .pi)

                        let colors: [Color] = targetTheme == .dark
                            ? [
                                Color(red: 0.118, green: 0.106, blue: 0.294), // #1e1b4b
                                Color(red: 0.231, green: 0.510, blue: 0.965), // #3b82f6
                                Color(red: 0.220, green: 0.741, blue: 0.973), // #38bdf8
                                Color(red: 0.878, green: 0.949, blue: 0.996), // #e0f2fe
                            ]
                            : [
                                Color(red: 0.761, green: 0.255, blue: 0.047), // #c2410c
                                Color(red: 0.961, green: 0.620, blue: 0.043), // #f59e0b
                                Color(red: 0.220, green: 0.741, blue: 0.973), // #38bdf8
                                Color(red: 0.996, green: 0.953, blue: 0.780), // #fef3c7
                            ]

                        let rect = CGRect(x: origin.x - r, y: origin.y - r, width: r * 2, height: r * 2)
                        // Wide luminous prism band
                        ctx.stroke(
                            Path(ellipseIn: rect),
                            with: .linearGradient(
                                Gradient(colors: [
                                    colors[1].opacity(0.32 * fade),
                                    colors[2].opacity(0.42 * fade),
                                    colors[3].opacity(0.28 * fade),
                                ]),
                                startPoint: CGPoint(x: origin.x - r, y: origin.y),
                                endPoint: CGPoint(x: origin.x + r, y: origin.y + r)
                            ),
                            lineWidth: max(2, 34 * (1.0 - p * 0.55))
                        )
                        // Crisp specular wave hairline
                        ctx.stroke(
                            Path(ellipseIn: rect),
                            with: .color(colors[3].opacity(0.75 * fade)),
                            lineWidth: 1.5
                        )
                    }
                    .allowsHitTesting(false)
                }
            }
        }
        .onChange(of: generation) { _, _ in
            sweepStart = Date()
        }
    }
}
