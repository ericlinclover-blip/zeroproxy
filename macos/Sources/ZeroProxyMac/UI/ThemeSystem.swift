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

    func exitTitle(_ mode: ExitMode) -> String {
        switch mode {
        case .follow: return en ? "Follow Panel" : "跟随面板"
        case .entry: return en ? "Entry" : "入口直出"
        case .smart: return en ? "Smart Exit" : "智能出口"
        case .landing: return en ? "Landing" : "落地出口"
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
    var exitSection: String { en ? "EXIT PATH" : "出口路径" }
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

    // Menu bar cockpit
    var unpairedShort: String { en ? "Not paired yet" : "尚未绑定面板" }
    var connectBtn: String { en ? "Connect" : "连接" }
    var disconnectBtn: String { en ? "Disconnect" : "断开" }
    var portDrainSubtitle: String {
        en ? "The previous session is still closing. Connection will continue automatically."
           : "上一轮连接还在释放，完成后会自动继续连接。"
    }
    var busyBtn: String { en ? "Working…" : "处理中" }
    var openConsole: String { en ? "Console" : "主控台" }
    var quitApp: String { en ? "Quit" : "退出" }
    var tapToConnect: String { en ? "Click to accelerate" : "轻触即刻开启加速" }
    var tapToDisconnect: String { en ? "Click to pause tunnel" : "轻触平稳断开连接" }
    var tapToPair: String { en ? "Open console or paste pairing code" : "点击打开主控台或粘贴配对码" }
    var standbyReadyLine: String { en ? "Keychain credential ready · Zero-password connect" : "独立密钥已就绪 · 零密码秒连" }
    var menuSpeedTip: String { en ? "Toggle live speed in Menu Bar" : "切换菜单栏旁显实时速率" }
    var quitTip: String { en ? "Quit ZeroProxy" : "退出 ZeroProxy" }
    var checkUpdate: String { en ? "Check Update" : "检查更新" }
    var checkingUpdate: String { en ? "Checking…" : "检查中…" }
    func updateAvailable(_ v: String) -> String { en ? "New v\(v) ready" : "发现新版 v\(v)" }
    var updateNowBtn: String { en ? "Update" : "立即更新" }
    func downloadingUpdate(_ v: String, _ pct: Int) -> String { en ? "Downloading v\(v) · \(pct)%" : "正在下载 v\(v) · \(pct)%" }
    var verifyingUpdate: String { en ? "Verifying signature…" : "正在校验签名…" }
    var installingUpdate: String { en ? "Updating & relaunching…" : "正在无感替换并重启…" }

    // MARK: Connection lifecycle toasts (bilingual — the controller follows ZPLang too)
    func paired(_ domain: String) -> String { en ? "Paired · \(domain)" : "已自动完成绑定 · \(domain)" }
    func switchingPanel(_ domain: String) -> String { en ? "Switching panel to \(domain)…" : "正在切换至 \(domain)…" }
    func switchFailedKept(target: String, kept: String, reason: String) -> String {
        en
            ? "Switch to \(target) failed (\(reason)) · kept \(kept)"
            : "切换至 \(target) 失败（\(reason)），已保持当前 \(kept)"
    }
    func switchFailedRolledBack(target: String, restored: String, reason: String) -> String {
        en
            ? "Switch to \(target) failed (\(reason)) · rolled back to \(restored)"
            : "切换至 \(target) 失败（\(reason)），已自动回滚至 \(restored)"
    }
    func switchFailedRollbackDisconnected(target: String, restored: String, reason: String) -> String {
        en
            ? "Switch to \(target) failed (\(reason)) · credential restored to \(restored), please reconnect"
            : "切换至 \(target) 失败（\(reason)），已回滚凭据至 \(restored)，请手动重连"
    }
    var errSwitchBusy: String {
        en ? "A connection or panel switch is already in progress. Try again in a moment."
           : "正在执行连接或切换操作，请稍后再试。"
    }
    func unbound() -> String { en ? "Unpaired · local keychain credential cleared" : "已解除绑定并清除本机密钥" }
    func unboundRemotely() -> String { en ? "This Mac was unbound on the panel" : "此 Mac 已在面板端解除绑定" }
    func routingSwitched(_ mode: RoutingMode) -> String { en ? "Switched to \(routingTitle(mode))" : "已切换至\(routingTitle(mode))" }
    func exitSwitched(_ mode: ExitMode) -> String { en ? "Exit switched to \(exitTitle(mode))" : "出口已切换至\(exitTitle(mode))" }
    func syncFailed(_ detail: String) -> String { en ? "Sync failed: \(detail)" : "同步暂未成功：\(detail)" }
    func configHotSynced() -> String { en ? "Server config updated · hot-synced seamlessly" : "服务器配置已更新，已无感热同步" }
    func networkRecovered() -> String { en ? "Reconnected seamlessly after network shift" : "网络切换后已自动恢复连接" }
    func coreCrashed(_ code: Int32) -> String { en ? "Core exited unexpectedly (\(code)) · auto-recovering…" : "核心异常退出 (\(code))，正在自动恢复…" }
    func engineStuck() -> String { en ? "Engine still running (authorization cancelled?) · retry disconnect" : "内核未能停止（可能取消了管理员授权），请重试断开" }
    func modeSwitchCancelled(_ kept: TakeoverMode) -> String {
        en
            ? "Authorization cancelled · kept \(takeoverTitle(kept))"
            : "已取消管理员授权，仍保持「\(takeoverTitle(kept))」"
    }

    // MARK: Client-side error copy (bilingual; server messages pass through as-is)
    var errPairUnrecognized: String {
        en
            ? "Unrecognized pairing info. Tap \"Connect My Mac\" in the panel (Devices → Desktop), or paste the pairing code."
            : "无法识别的配对信息，请在 ZeroProxy 面板「设备 → 电脑」点击一键连接或复制配对码。"
    }
    var errPairChecksum: String {
        en ? "Pairing code check failed (the copy may be incomplete). Copy the full code again."
           : "配对码校验未通过（可能复制不完整），请重新复制完整配对码。"
    }
    var errPairExpired: String {
        en ? "This pairing file has expired. Tap \"Connect My Mac\" in the panel again."
           : "这份配对文件已过期，请在面板重新点击「一键连接我的 Mac」。"
    }
    var errBadPanelURL: String { en ? "Invalid panel URL" : "面板地址无效" }
    var errRevoked: String { en ? "This device was unbound on the panel. Please pair again." : "该设备已在面板中被解绑，请重新绑定。" }
    var errEngineMissing: String {
        en ? "Bundled sing-box core not found. Rebuild the app with the packaging script."
           : "未找到内嵌的 sing-box 代理核心，请使用打包脚本构建完整应用。"
    }
    func errEngineConfig(_ detail: String) -> String { en ? "Config check failed: \(detail)" : "配置校验未通过：\(detail)" }
    func errEngineStart(_ detail: String) -> String { en ? "Core failed to start: \(detail)" : "核心启动失败：\(detail)" }
    func errPortOccupied(port: Int, owner: String?) -> String {
        if let owner, !owner.isEmpty {
            return en
                ? "Local proxy port \(port) is occupied by \"\(owner)\". Close it and retry."
                : "本地代理端口（\(port)）正被「\(owner)」占用，请先关闭该程序后重试。"
        }
        return en
            ? "Local proxy port \(port) is still closing the previous session. Retry in a moment."
            : "本地代理端口（\(port)）还在释放上一轮连接，请稍后再试。"
    }
    var errPrivCancelled: String {
        en ? "Admin auth cancelled — Smart Proxy mode still works." : "已取消系统授权，可继续使用「无感智能代理」模式。"
    }
    var errProxyTakeover: String {
        en ? "Could not apply the system proxy. Check Network settings and retry."
           : "系统代理接管失败，请检查网络设置后重试。"
    }
    var errProxyRestore: String {
        en ? "Could not restore the original system proxy. Retry disconnect."
           : "系统代理未能还原，请重试断开。"
    }
    var errUpdateURL: String { en ? "Invalid update URL" : "更新地址无效" }
    var errCorruptArchive: String {
        en ? "The downloaded update archive is incomplete. Please retry." : "下载的更新包不完整，请重试"
    }
    func errVerifyFailed(_ detail: String) -> String { en ? "Update verification failed: \(detail)" : "更新包校验失败：\(detail)" }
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

/// Shared ZeroProxy Design System v5 ambient mesh pools + 24pt architectural micro-grid.
struct AmbientMeshBackdrop: View {
    let palette: ZPPalette
    let phase: ConnectionPhase

    var body: some View {
        ZStack {
            palette.bgTint

            Canvas { ctx, size in
                let step: CGFloat = 24
                var path = Path()
                var x: CGFloat = 0
                while x <= size.width {
                    path.move(to: CGPoint(x: x, y: 0))
                    path.addLine(to: CGPoint(x: x, y: size.height))
                    x += step
                }
                var y: CGFloat = 0
                while y <= size.height {
                    path.move(to: CGPoint(x: 0, y: y))
                    path.addLine(to: CGPoint(x: size.width, y: y))
                    y += step
                }
                ctx.stroke(path, with: .color(palette.gridLine), lineWidth: 0.5)
            }
            .allowsHitTesting(false)

            RadialGradient(
                colors: [
                    phase.isActive ? palette.ok.opacity(palette.isDark ? 0.22 : 0.18) : palette.meshA,
                    .clear,
                ],
                center: UnitPoint(x: 0.16, y: 0.10),
                startRadius: 8,
                endRadius: 230
            )

            RadialGradient(
                colors: [palette.meshB, .clear],
                center: UnitPoint(x: 0.88, y: 0.22),
                startRadius: 8,
                endRadius: 210
            )

            RadialGradient(
                colors: [
                    phase.isActive ? palette.teal.opacity(palette.isDark ? 0.20 : 0.16) : palette.meshC,
                    .clear,
                ],
                center: UnitPoint(x: 0.52, y: 0.96),
                startRadius: 8,
                endRadius: 210
            )
        }
        .animation(.easeInOut(duration: 0.65), value: phase)
        .animation(.easeInOut(duration: 0.40), value: palette.isDark)
    }
}

/// Shared silky gradient throughput waveform used in both Main Console & Menu Bar Cockpit.
struct SparklineWaveform: View {
    let values: [Double]
    let palette: ZPPalette

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let peak = max(values.max() ?? 1, 16_384)
            let pts: [CGPoint] = values.enumerated().map { idx, val in
                let x = values.count > 1 ? CGFloat(idx) / CGFloat(values.count - 1) * w : w
                let norm = min(1.0, max(0.0, val / peak))
                let y = h - max(2.0, CGFloat(norm) * (h - 4.0))
                return CGPoint(x: x, y: y)
            }

            ZStack {
                if pts.count > 1 {
                    Path { path in
                        path.move(to: CGPoint(x: pts[0].x, y: h))
                        path.addLine(to: pts[0])
                        for i in 1 ..< pts.count {
                            let prev = pts[i - 1]
                            let curr = pts[i]
                            let mid = CGPoint(x: (prev.x + curr.x) / 2, y: (prev.y + curr.y) / 2)
                            path.addQuadCurve(to: mid, control: prev)
                        }
                        if let last = pts.last {
                            path.addLine(to: last)
                            path.addLine(to: CGPoint(x: last.x, y: h))
                        }
                        path.closeSubpath()
                    }
                    .fill(
                        LinearGradient(
                            colors: [palette.teal.opacity(0.34), palette.teal.opacity(0.01)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )

                    Path { path in
                        path.move(to: pts[0])
                        for i in 1 ..< pts.count {
                            let prev = pts[i - 1]
                            let curr = pts[i]
                            let mid = CGPoint(x: (prev.x + curr.x) / 2, y: (prev.y + curr.y) / 2)
                            path.addQuadCurve(to: mid, control: prev)
                        }
                        if let last = pts.last {
                            path.addLine(to: last)
                        }
                    }
                    .stroke(
                        LinearGradient(
                            colors: [palette.accent, palette.teal],
                            startPoint: .leading,
                            endPoint: .trailing
                        ),
                        style: StrokeStyle(lineWidth: 1.7, lineCap: .round, lineJoin: .round)
                    )
                }
            }
        }
    }
}

/// Compact 58x58pt live 60fps Liquid Glass optical power orb engineered for the Menu Bar Cockpit.
struct MiniLiquidOrb: View {
    let phase: ConnectionPhase
    let palette: ZPPalette
    let activityLevel: Double
    let rippleGeneration: Int

    @State private var rippleStart: Date?

    private let canvasSize: CGFloat = 64
    private let orbDiameter: CGFloat = 46

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { timeline in
            let now = timeline.date
            let t = now.timeIntervalSinceReferenceDate

            ZStack {
                Canvas { ctx, size in
                    drawMiniOrb(ctx: &ctx, size: size, time: t, now: now)
                }
                .frame(width: canvasSize, height: canvasSize)

                Image(systemName: glyphName)
                    .font(.system(size: 16.5, weight: .medium))
                    .foregroundStyle(glyphColor)
                    .shadow(color: primaryColor.opacity(phase.isActive || phase.isBusy ? 0.75 : 0.15), radius: 5)
                    .rotationEffect(.degrees(phase.isBusy ? (t * 75).truncatingRemainder(dividingBy: 360) : 0))
            }
            .frame(width: canvasSize, height: canvasSize)
            .onChange(of: rippleGeneration) { _, _ in
                rippleStart = Date()
            }
        }
    }

    private var glyphName: String {
        switch phase {
        case .unpaired: return "link"
        case .pairing, .connecting, .reconnecting, .disconnecting: return "sparkle"
        default: return "power"
        }
    }

    private var primaryColor: Color {
        switch phase {
        case .connected: return palette.ok
        case .connecting, .pairing: return palette.accent
        case .reconnecting: return palette.warn
        case .error: return palette.err
        default: return palette.accent
        }
    }

    private var secondaryColor: Color {
        switch phase {
        case .connected: return palette.teal
        case .reconnecting: return palette.teal
        case .error: return palette.warn
        default: return palette.accent2
        }
    }

    private var glyphColor: Color {
        let active = phase.isActive || phase.isBusy
        if !palette.isDark && !active {
            return palette.accent
        }
        return .white.opacity(active ? 0.98 : 0.88)
    }

    private func drawMiniOrb(ctx: inout GraphicsContext, size: CGSize, time t: TimeInterval, now: Date) {
        let center = CGPoint(x: size.width / 2, y: size.height / 2)
        let r = orbDiameter / 2
        let active = phase.isActive || phase.isBusy
        let breathe = sin(t * (phase.isBusy ? 3.8 : 1.75)) * 0.5 + 0.5

        // Lock-in photonic shockwave
        if let start = rippleStart {
            let elapsed = now.timeIntervalSince(start)
            if elapsed >= 0 && elapsed < 1.1 {
                let p = elapsed / 1.1
                let eased = 1.0 - pow(1.0 - p, 3.0)
                let waveR = r + 3 + CGFloat(eased) * 14
                let rect = CGRect(x: center.x - waveR, y: center.y - waveR, width: waveR * 2, height: waveR * 2)
                ctx.stroke(Path(ellipseIn: rect), with: .color(primaryColor.opacity((1.0 - p) * 0.7)), lineWidth: max(0.8, 2.2 * (1.0 - p)))
            }
        }

        // Ambient halo
        let haloR = r * (1.42 + CGFloat(breathe * 0.10))
        let haloRect = CGRect(x: center.x - haloR, y: center.y - haloR, width: haloR * 2, height: haloR * 2)
        ctx.fill(
            Path(ellipseIn: haloRect),
            with: .radialGradient(
                Gradient(colors: [primaryColor.opacity(active ? 0.36 : 0.16), .clear]),
                center: center,
                startRadius: r * 0.3,
                endRadius: haloR
            )
        )

        // 24-tick micro chronometer ring
        let ticks = 24
        let comet = (t * (phase.isBusy ? 3.0 : 0.7)).truncatingRemainder(dividingBy: 2.0 * .pi)
        for i in 0 ..< ticks {
            let angle = (Double(i) / Double(ticks)) * 2.0 * .pi - .pi / 2
            let major = i % 6 == 0
            let r0 = r + 4.0
            let r1 = r + (major ? 7.2 : 5.8)
            var d = (angle - comet).truncatingRemainder(dividingBy: 2.0 * .pi)
            if d < 0 { d += 2.0 * .pi }
            let boost = active ? exp(-d * 1.8) * (phase.isBusy ? 0.85 : 0.45 + activityLevel * 0.35) : 0
            let alpha = (palette.isDark ? 0.18 : 0.15) + boost
            var p = Path()
            p.move(to: CGPoint(x: center.x + CGFloat(cos(angle)) * r0, y: center.y + CGFloat(sin(angle)) * r0))
            p.addLine(to: CGPoint(x: center.x + CGFloat(cos(angle)) * r1, y: center.y + CGFloat(sin(angle)) * r1))
            ctx.stroke(p, with: .color((active ? primaryColor : palette.ink).opacity(min(0.95, alpha))), lineWidth: major ? 1.15 : 0.8)
        }

        // Sculpted glass sphere
        let sphereRect = CGRect(x: center.x - r, y: center.y - r, width: orbDiameter, height: orbDiameter)
        let spherePath = Path(ellipseIn: sphereRect)

        ctx.drawLayer { inner in
            inner.clip(to: spherePath)
            if active {
                inner.fill(
                    spherePath,
                    with: .radialGradient(
                        Gradient(colors: [
                            primaryColor.opacity(palette.isDark ? 0.82 : 0.94),
                            secondaryColor.opacity(palette.isDark ? 0.70 : 0.88),
                            Color(red: 0.04, green: 0.10, blue: 0.18).opacity(palette.isDark ? 0.96 : 0.82),
                        ]),
                        center: CGPoint(x: center.x - r * 0.2, y: center.y - r * 0.25),
                        startRadius: 2,
                        endRadius: r * 1.25
                    )
                )
            } else if palette.isDark {
                inner.fill(
                    spherePath,
                    with: .radialGradient(
                        Gradient(colors: [
                            Color(red: 0.16, green: 0.20, blue: 0.30).opacity(0.92),
                            Color(red: 0.08, green: 0.10, blue: 0.16).opacity(0.96),
                        ]),
                        center: CGPoint(x: center.x - r * 0.2, y: center.y - r * 0.25),
                        startRadius: 2,
                        endRadius: r * 1.15
                    )
                )
            } else {
                inner.fill(
                    spherePath,
                    with: .radialGradient(
                        Gradient(colors: [
                            Color.white.opacity(0.98),
                            Color(red: 0.88, green: 0.92, blue: 0.98).opacity(0.94),
                        ]),
                        center: CGPoint(x: center.x - r * 0.2, y: center.y - r * 0.25),
                        startRadius: 2,
                        endRadius: r * 1.15
                    )
                )
            }

            // Orbiting caustic highlight
            let cx = center.x + CGFloat(cos(t * (active ? 1.4 : 0.5))) * r * 0.35
            let cy = center.y + CGFloat(sin(t * (active ? 1.6 : 0.55))) * r * 0.35
            let br = r * 0.75
            inner.fill(
                Path(ellipseIn: CGRect(x: cx - br, y: cy - br, width: br * 2, height: br * 2)),
                with: .radialGradient(
                    Gradient(colors: [primaryColor.opacity(active ? 0.45 : 0.22), .clear]),
                    center: CGPoint(x: cx, y: cy),
                    startRadius: 1,
                    endRadius: br
                )
            )

            // Upper glass meniscus reflection
            let cap = CGRect(x: center.x - r * 0.72, y: center.y - r * 0.88, width: r * 1.44, height: r * 0.72)
            inner.fill(
                Path(ellipseIn: cap),
                with: .linearGradient(
                    Gradient(colors: [Color.white.opacity(palette.isDark ? 0.46 : 0.82), .clear]),
                    startPoint: CGPoint(x: center.x, y: cap.minY),
                    endPoint: CGPoint(x: center.x, y: cap.maxY)
                )
            )
        }

        // Fresnel rim
        ctx.stroke(
            spherePath,
            with: .linearGradient(
                Gradient(colors: [Color.white.opacity(palette.isDark ? 0.72 : 0.96), primaryColor.opacity(active ? 0.55 : 0.26)]),
                startPoint: CGPoint(x: center.x, y: center.y - r),
                endPoint: CGPoint(x: center.x, y: center.y + r)
            ),
            lineWidth: 1.15
        )
    }
}

/// Sleek Liquid Glass in-app update banner shared by Main Console and Menu Bar Cockpit.
struct ZPUpdateBanner: View {
    let state: AppUpdateState
    let palette: ZPPalette
    let str: ZPStrings
    let onUpdate: () -> Void

    var body: some View {
        switch state {
        case .available(let version, _):
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(palette.accent)
                Text(str.updateAvailable(version))
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(palette.ink)
                    .lineLimit(1)
                Spacer(minLength: 4)
                Button(str.updateNowBtn) {
                    onUpdate()
                }
                .buttonStyle(.plain)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(.white)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(
                    Capsule().fill(
                        LinearGradient(colors: [palette.accent, palette.accent2], startPoint: .leading, endPoint: .trailing)
                    )
                )
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 7.5)
            .background(bannerSurface)

        case .downloading(let version, let progress):
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(str.downloadingUpdate(version, Int((progress * 100).rounded())))
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .foregroundStyle(palette.ink)
                    Spacer()
                }
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule().fill(palette.trackFill)
                        Capsule()
                            .fill(LinearGradient(colors: [palette.accent, palette.teal], startPoint: .leading, endPoint: .trailing))
                            .frame(width: max(6, geo.size.width * CGFloat(min(1, max(0, progress)))))
                    }
                }
                .frame(height: 4.5)
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 8)
            .background(bannerSurface)

        case .verifying:
            HStack(spacing: 7) {
                ProgressView().controlSize(.small)
                Text(str.verifyingUpdate)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(palette.ink)
                Spacer()
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 8)
            .background(bannerSurface)

        case .installing:
            HStack(spacing: 7) {
                ProgressView().controlSize(.small)
                Text(str.installingUpdate)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(palette.ok)
                Spacer()
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 8)
            .background(bannerSurface)

        default:
            EmptyView()
        }
    }

    private var bannerSurface: some View {
        RoundedRectangle(cornerRadius: 13, style: .continuous)
            .fill(palette.cardFillStrong)
            .overlay(
                RoundedRectangle(cornerRadius: 13, style: .continuous)
                    .strokeBorder(palette.accent.opacity(0.36), lineWidth: 0.85)
            )
    }
}
