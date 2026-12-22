import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct MainWindowView: View {
    @ObservedObject var controller: ConnectionController

    @State private var showDrawer = false
    @State private var showPasteField = false
    @State private var pasteInput = ""
    @State private var isDropTargeted = false
    @State private var confirmUnpair = false

    var body: some View {
        ZStack {
            // Native macOS frosted glass backing
            VisualEffectBackdrop(material: .hudWindow, blendingMode: .behindWindow)
                .ignoresSafeArea()

            // Subtle ambient optical wash reacting to connection phase
            AmbientAuroraLayer(phase: controller.phase)
                .ignoresSafeArea()

            VStack(spacing: 0) {
                topBar
                    .padding(.horizontal, 18)
                    .padding(.top, 14)

                Spacer(minLength: 10)

                // Hero single-control optical orb
                LiquidOrbSwitch(
                    phase: controller.phase,
                    activityLevel: controller.telemetry.activityLevel,
                    rippleGeneration: controller.rippleGeneration,
                    action: handlePrimaryOrbTap
                )

                // Status headline & subtitle
                VStack(spacing: 6) {
                    Text(controller.phase.headline)
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white.opacity(0.96))
                        .contentTransition(.numericText())

                    Text(controller.phase.subtitle)
                        .font(.system(size: 12.5, weight: .regular))
                        .foregroundStyle(.white.opacity(0.62))
                        .multilineTextAlignment(.center)
                        .lineLimit(2)
                        .padding(.horizontal, 26)
                }
                .padding(.top, 6)

                Spacer(minLength: 16)

                if controller.phase == .unpaired {
                    unpairedFooter
                } else {
                    pairedFooter
                }

                if showDrawer && controller.credential != nil {
                    settingsDrawer
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
            .padding(.bottom, 18)

            // Drag-and-drop glowing glass aura for .zpconnect files
            if isDropTargeted {
                RoundedRectangle(cornerRadius: 24, style: .continuous)
                    .strokeBorder(
                        Color(red: 0.30, green: 0.90, blue: 0.78).opacity(0.85),
                        style: StrokeStyle(lineWidth: 2, dash: [8, 6])
                    )
                    .background(
                        RoundedRectangle(cornerRadius: 24, style: .continuous)
                            .fill(Color(red: 0.14, green: 0.58, blue: 0.56).opacity(0.18))
                    )
                    .overlay(
                        VStack(spacing: 8) {
                            Image(systemName: "arrow.down.doc.fill")
                                .font(.system(size: 30))
                                .foregroundStyle(.white)
                            Text("松开即自动完成零参数绑定")
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(.white)
                        }
                    )
                    .padding(10)
                    .allowsHitTesting(false)
            }

            // Floating transient glass notice banner
            if let notice = controller.noticeBanner {
                VStack {
                    Spacer()
                    Text(notice)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(.white.opacity(0.95))
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                        .background(
                            Capsule(style: .continuous)
                                .fill(Color.black.opacity(0.68))
                                .overlay(
                                    Capsule(style: .continuous)
                                        .strokeBorder(Color.white.opacity(0.18), lineWidth: 0.8)
                                )
                        )
                        .shadow(color: .black.opacity(0.35), radius: 12, y: 4)
                        .padding(.bottom, 16)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
                .allowsHitTesting(false)
            }
        }
        .frame(width: 360)
        .frame(minHeight: showDrawer ? 640 : 510)
        .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 26, style: .continuous)
                .strokeBorder(
                    LinearGradient(
                        colors: [Color.white.opacity(0.30), Color.white.opacity(0.08), Color.white.opacity(0.16)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 1
                )
        )
        .onDrop(of: [.fileURL, .plainText], isTargeted: $isDropTargeted, perform: handleDrop(providers:))
        .animation(.spring(response: 0.36, dampingFraction: 0.82), value: showDrawer)
        .animation(.easeInOut(duration: 0.25), value: controller.noticeBanner)
        .animation(.easeInOut(duration: 0.25), value: showPasteField)
    }

    // MARK: - Top Bar

    private var topBar: some View {
        HStack(spacing: 10) {
            // Brand + domain pill
            HStack(spacing: 7) {
                Circle()
                    .fill(statusDotColor)
                    .frame(width: 7, height: 7)
                    .shadow(color: statusDotColor.opacity(0.8), radius: 4)
                Text(controller.credential?.domain ?? "ZeroProxy")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.90))
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 6)
            .background(glassPill)

            Spacer()

            if controller.credential != nil {
                Button {
                    confirmUnpair = false
                    showDrawer.toggle()
                } label: {
                    Image(systemName: showDrawer ? "chevron.down" : "slider.horizontal.3")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(.white.opacity(0.82))
                        .frame(width: 28, height: 28)
                        .background(glassCircle)
                }
                .buttonStyle(.plain)
                .help("偏好与同步")
            }

            Button {
                NSApp.keyWindow?.orderOut(nil)
            } label: {
                Image(systemName: "minus")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.70))
                    .frame(width: 28, height: 28)
                    .background(glassCircle)
            }
            .buttonStyle(.plain)
            .help("隐藏至菜单栏")
        }
    }

    // MARK: - Unpaired Zero-Parameter Footer

    private var unpairedFooter: some View {
        VStack(spacing: 12) {
            VStack(spacing: 6) {
                Text("无需填写任何服务器参数")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.white.opacity(0.86))
                Text("在面板「设备 → 电脑」点击「一键连接我的 Mac」，或直接拖入 .zpconnect 文件")
                    .font(.system(size: 11.5))
                    .foregroundStyle(.white.opacity(0.56))
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 12)
            }
            .padding(.vertical, 12)
            .padding(.horizontal, 14)
            .frame(maxWidth: .infinity)
            .background(glassCard)

            if showPasteField {
                HStack(spacing: 8) {
                    TextField("粘贴 ZPM1~ 配对码或 zeroproxy:// 链接", text: $pasteInput)
                        .textFieldStyle(.plain)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(.white)
                        .onSubmit { submitPaste() }

                    Button("绑定") { submitPaste() }
                        .buttonStyle(.plain)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(Color(red: 0.04, green: 0.14, blue: 0.14))
                        .padding(.horizontal, 11)
                        .padding(.vertical, 5)
                        .background(
                            Capsule().fill(Color(red: 0.25, green: 0.92, blue: 0.74))
                        )
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(glassCard)
            }

            HStack(spacing: 10) {
                Button {
                    tryQuickClipboardPairOrRevealField()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "doc.on.clipboard")
                            .font(.system(size: 12))
                        Text("粘贴配对码")
                            .font(.system(size: 12.5, weight: .medium))
                    }
                    .foregroundStyle(.white.opacity(0.92))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background(glassCard)
                }
                .buttonStyle(.plain)

                Button {
                    openConnectProfilePicker()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "folder")
                            .font(.system(size: 12))
                        Text("导入配对文件")
                            .font(.system(size: 12.5, weight: .medium))
                    }
                    .foregroundStyle(.white.opacity(0.86))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background(glassCard)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 18)
    }

    // MARK: - Paired Telemetry Capsule

    private var pairedFooter: some View {
        VStack(spacing: 10) {
            if controller.phase == .connected || controller.phase == .reconnecting {
                TimelineView(.periodic(from: .now, by: 1.0)) { tick in
                    VStack(spacing: 10) {
                        HStack(spacing: 8) {
                            Label(controller.telemetry.activeNode, systemImage: "bolt.shield.fill")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(.white.opacity(0.92))
                                .lineLimit(1)
                                .truncationMode(.tail)

                            Spacer()

                            if let ms = controller.telemetry.latencyMs {
                                Text("\(ms) ms")
                                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(latencyColor(ms))
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2.5)
                                    .background(Capsule().fill(latencyColor(ms).opacity(0.16)))
                            }

                            Text(ByteFormatter.duration(controller.telemetry.connectedSince, now: tick.date))
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .foregroundStyle(.white.opacity(0.58))
                        }

                        // Real-time throughput sparkline + up/down counters
                        HStack(alignment: .bottom, spacing: 12) {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 4) {
                                    Image(systemName: "arrow.down")
                                        .font(.system(size: 9.5, weight: .bold))
                                        .foregroundStyle(Color(red: 0.22, green: 0.94, blue: 0.74))
                                    Text(ByteFormatter.speed(controller.telemetry.downBytesPerSec))
                                        .font(.system(size: 12, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(.white.opacity(0.92))
                                }
                                HStack(spacing: 4) {
                                    Image(systemName: "arrow.up")
                                        .font(.system(size: 9.5, weight: .bold))
                                        .foregroundStyle(Color(red: 0.36, green: 0.78, blue: 1.0))
                                    Text(ByteFormatter.speed(controller.telemetry.upBytesPerSec))
                                        .font(.system(size: 11, weight: .medium, design: .monospaced))
                                        .foregroundStyle(.white.opacity(0.68))
                                }
                            }
                            .frame(width: 96, alignment: .leading)

                            SparklineWaveform(values: controller.telemetry.rateHistory)
                                .frame(height: 30)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .background(glassCard)
                }
            } else {
                // Compact standby capsule showing current routing & takeover summary
                HStack(spacing: 8) {
                    Text(controller.routingMode.title)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(.white.opacity(0.86))
                    Text("·")
                        .foregroundStyle(.white.opacity(0.35))
                    Text(controller.takeoverMode.title)
                        .font(.system(size: 12, weight: .regular))
                        .foregroundStyle(.white.opacity(0.64))
                    Spacer()
                    Text("待机")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(.white.opacity(0.48))
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 11)
                .background(glassCard)
            }
        }
        .padding(.horizontal, 18)
    }

    // MARK: - Expandable Minimal Preferences Drawer

    private var settingsDrawer: some View {
        VStack(alignment: .leading, spacing: 12) {
            Divider().overlay(Color.white.opacity(0.10))

            // Routing mode
            VStack(alignment: .leading, spacing: 6) {
                Text("分流策略")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.white.opacity(0.55))
                HStack(spacing: 6) {
                    ForEach(RoutingMode.allCases) { mode in
                        let selected = controller.routingMode == mode
                        Button {
                            controller.setRoutingMode(mode)
                        } label: {
                            Text(mode.title)
                                .font(.system(size: 11.5, weight: selected ? .semibold : .regular))
                                .foregroundStyle(selected ? .white : .white.opacity(0.66))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6)
                                .background(
                                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                                        .fill(selected ? Color.white.opacity(0.18) : Color.white.opacity(0.04))
                                        .overlay(
                                            RoundedRectangle(cornerRadius: 9, style: .continuous)
                                                .strokeBorder(Color.white.opacity(selected ? 0.28 : 0.08), lineWidth: 0.7)
                                        )
                                )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Takeover mode
            VStack(alignment: .leading, spacing: 6) {
                Text("接管方式")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.white.opacity(0.55))
                HStack(spacing: 6) {
                    ForEach(TakeoverMode.allCases) { mode in
                        let selected = controller.takeoverMode == mode
                        Button {
                            controller.setTakeoverMode(mode)
                        } label: {
                            VStack(spacing: 2) {
                                Text(mode.title)
                                    .font(.system(size: 11.5, weight: selected ? .semibold : .regular))
                                    .foregroundStyle(selected ? .white : .white.opacity(0.68))
                                Text(mode == .smartProxy ? "零密码秒连" : "含终端 / UDP")
                                    .font(.system(size: 9.5))
                                    .foregroundStyle(.white.opacity(0.46))
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 6)
                            .background(
                                RoundedRectangle(cornerRadius: 9, style: .continuous)
                                    .fill(selected ? Color.white.opacity(0.18) : Color.white.opacity(0.04))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 9, style: .continuous)
                                            .strokeBorder(Color.white.opacity(selected ? 0.28 : 0.08), lineWidth: 0.7)
                                    )
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Quick utility actions
            HStack(spacing: 8) {
                Button {
                    controller.syncNow()
                } label: {
                    Label(controller.isSyncingConfig ? "同步中…" : "同步配置", systemImage: "arrow.triangle.2.circlepath")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.white.opacity(0.84))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(glassPill)
                }
                .buttonStyle(.plain)
                .disabled(controller.isSyncingConfig)

                Button {
                    controller.openPanelInBrowser()
                } label: {
                    Label("打开面板", systemImage: "safari")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.white.opacity(0.84))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(glassPill)
                }
                .buttonStyle(.plain)

                Spacer()

                if confirmUnpair {
                    Button("确认解绑") {
                        confirmUnpair = false
                        showDrawer = false
                        controller.unpair()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(Color(red: 1.0, green: 0.48, blue: 0.48))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Capsule().fill(Color.red.opacity(0.18)))
                } else {
                    Button("解绑") {
                        confirmUnpair = true
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(.white.opacity(0.52))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                }
            }
        }
        .padding(.horizontal, 18)
        .padding(.top, 12)
    }

    // MARK: - Actions & Drop Handling

    private func handlePrimaryOrbTap() {
        if controller.phase == .unpaired {
            tryQuickClipboardPairOrRevealField()
        } else {
            controller.toggleConnection()
        }
    }

    private func tryQuickClipboardPairOrRevealField() {
        if let clip = NSPasteboard.general.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines),
           !clip.isEmpty,
           (try? PairingTicket.parse(text: clip)) != nil {
            controller.pairFromText(clip)
            showPasteField = false
            pasteInput = ""
            return
        }
        showPasteField = true
    }

    private func submitPaste() {
        let trimmed = pasteInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        controller.pairFromText(trimmed)
        pasteInput = ""
        showPasteField = false
    }

    private func openConnectProfilePicker() {
        let panel = NSOpenPanel()
        panel.title = "选择 ZeroProxy 配对文件 (.zpconnect)"
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        var types: [UTType] = [.json]
        if let zp = UTType(filenameExtension: "zpconnect") {
            types.insert(zp, at: 0)
        }
        panel.allowedContentTypes = types
        if panel.runModal() == .OK, let url = panel.url {
            controller.handleIncomingURL(url)
        }
    }

    private func handleDrop(providers: [NSItemProvider]) -> Bool {
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                    guard let data = item as? Data,
                          let url = URL(dataRepresentation: data, relativeTo: nil) else { return }
                    Task { @MainActor in
                        controller.handleIncomingURL(url)
                    }
                }
                return true
            }
            if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                provider.loadObject(ofClass: NSString.self) { item, _ in
                    guard let text = item as? String else { return }
                    Task { @MainActor in
                        controller.pairFromText(text)
                    }
                }
                return true
            }
        }
        return false
    }

    // MARK: - Styling Helpers

    private var statusDotColor: Color {
        switch controller.phase {
        case .connected: return Color(red: 0.20, green: 0.94, blue: 0.70)
        case .connecting, .pairing: return Color(red: 0.36, green: 0.78, blue: 1.0)
        case .reconnecting: return Color(red: 1.0, green: 0.76, blue: 0.28)
        case .error: return Color(red: 1.0, green: 0.42, blue: 0.42)
        default: return Color.white.opacity(0.42)
        }
    }

    private func latencyColor(_ ms: Int) -> Color {
        if ms < 120 { return Color(red: 0.24, green: 0.94, blue: 0.72) }
        if ms < 260 { return Color(red: 1.0, green: 0.78, blue: 0.32) }
        return Color(red: 1.0, green: 0.48, blue: 0.45)
    }

    private var glassCard: some View {
        RoundedRectangle(cornerRadius: 16, style: .continuous)
            .fill(Color.white.opacity(0.065))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(Color.white.opacity(0.13), lineWidth: 0.8)
            )
    }

    private var glassPill: some View {
        Capsule(style: .continuous)
            .fill(Color.white.opacity(0.08))
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(Color.white.opacity(0.15), lineWidth: 0.7)
            )
    }

    private var glassCircle: some View {
        Circle()
            .fill(Color.white.opacity(0.08))
            .overlay(
                Circle()
                    .strokeBorder(Color.white.opacity(0.15), lineWidth: 0.7)
            )
    }
}

// MARK: - Supporting Visual Primitives

struct VisualEffectBackdrop: NSViewRepresentable {
    let material: NSVisualEffectView.Material
    let blendingMode: NSVisualEffectView.BlendingMode

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        view.appearance = NSAppearance(named: .darkAqua)
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.blendingMode = blendingMode
    }
}

private struct AmbientAuroraLayer: View {
    let phase: ConnectionPhase

    var body: some View {
        ZStack {
            Color(red: 0.05, green: 0.07, blue: 0.11).opacity(0.76)

            RadialGradient(
                colors: [
                    topGlowColor.opacity(phase.isActive ? 0.26 : 0.13),
                    .clear,
                ],
                center: UnitPoint(x: 0.5, y: 0.32),
                startRadius: 10,
                endRadius: 230
            )
            .animation(.easeInOut(duration: 0.7), value: phase)

            RadialGradient(
                colors: [
                    bottomGlowColor.opacity(phase.isActive ? 0.16 : 0.08),
                    .clear,
                ],
                center: UnitPoint(x: 0.5, y: 0.95),
                startRadius: 5,
                endRadius: 200
            )
            .animation(.easeInOut(duration: 0.7), value: phase)
        }
    }

    private var topGlowColor: Color {
        switch phase {
        case .connected: return Color(red: 0.12, green: 0.86, blue: 0.68)
        case .connecting, .pairing: return Color(red: 0.28, green: 0.62, blue: 1.0)
        case .reconnecting: return Color(red: 1.0, green: 0.72, blue: 0.24)
        case .error: return Color(red: 0.96, green: 0.34, blue: 0.38)
        default: return Color(red: 0.45, green: 0.60, blue: 0.85)
        }
    }

    private var bottomGlowColor: Color {
        switch phase {
        case .connected: return Color(red: 0.12, green: 0.58, blue: 0.94)
        default: return Color(red: 0.24, green: 0.34, blue: 0.56)
        }
    }
}

private struct SparklineWaveform: View {
    let values: [Double]

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let peak = max(values.max() ?? 1, 16_384) // at least 16 KB/s floor so idle stays calm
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
                            colors: [
                                Color(red: 0.20, green: 0.94, blue: 0.74).opacity(0.32),
                                Color(red: 0.20, green: 0.94, blue: 0.74).opacity(0.01),
                            ],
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
                            colors: [
                                Color(red: 0.34, green: 0.78, blue: 1.0),
                                Color(red: 0.20, green: 0.94, blue: 0.74),
                            ],
                            startPoint: .leading,
                            endPoint: .trailing
                        ),
                        style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round)
                    )
                }
            }
        }
    }
}
