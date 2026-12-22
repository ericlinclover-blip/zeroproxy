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

    private var palette: ZPPalette { ZPPalette.forTheme(controller.theme) }
    private var str: ZPStrings { ZPStrings(lang: controller.lang) }

    var body: some View {
        ZStack {
            // Native macOS vibrancy synchronized with Light / Dark mode
            VisualEffectBackdrop(material: .hudWindow, blendingMode: .behindWindow, theme: controller.theme)
                .ignoresSafeArea()

            // ZeroProxy Design System v5 ambient mesh pools + fine architectural micro-grid
            AmbientMeshBackdrop(palette: palette, phase: controller.phase)
                .ignoresSafeArea()

            VStack(spacing: 0) {
                topBar
                    .padding(.horizontal, 16)
                    .padding(.top, 14)

                // Main content stage (participates in soft-focus breath on zh/EN toggle)
                VStack(spacing: 0) {
                    Spacer(minLength: 8)

                    LiquidOrbSwitch(
                        phase: controller.phase,
                        palette: palette,
                        lang: controller.lang,
                        activityLevel: controller.telemetry.activityLevel,
                        latencyMs: controller.telemetry.latencyMs,
                        rippleGeneration: controller.rippleGeneration,
                        action: handlePrimaryOrbTap
                    )

                    VStack(spacing: 5) {
                        Text(str.headline(controller.phase))
                            .font(.system(size: 19.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(palette.ink)
                            .contentTransition(.numericText())

                        Text(str.subtitle(controller.phase))
                            .font(.system(size: 12.2, weight: .regular))
                            .foregroundStyle(palette.sub)
                            .multilineTextAlignment(.center)
                            .lineLimit(2)
                            .padding(.horizontal, 24)
                    }
                    .padding(.top, 2)

                    Spacer(minLength: 14)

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
                .opacity(controller.isLangDipping ? 0.24 : 1.0)
                .blur(radius: controller.isLangDipping ? 3.5 : 0)
                .offset(y: controller.isLangDipping ? 2.5 : 0)
                .animation(.easeInOut(duration: 0.16), value: controller.isLangDipping)
            }
            .padding(.bottom, 16)

            // Drag-and-drop glowing glass aura for .zpconnect files
            if isDropTargeted {
                RoundedRectangle(cornerRadius: 24, style: .continuous)
                    .strokeBorder(
                        palette.accent.opacity(0.85),
                        style: StrokeStyle(lineWidth: 2, dash: [8, 6])
                    )
                    .background(
                        RoundedRectangle(cornerRadius: 24, style: .continuous)
                            .fill(palette.accentSoft)
                    )
                    .overlay(
                        VStack(spacing: 8) {
                            Image(systemName: "arrow.down.doc.fill")
                                .font(.system(size: 30))
                                .foregroundStyle(palette.accent)
                            Text(str.dropHint)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(palette.ink)
                        }
                    )
                    .padding(10)
                    .allowsHitTesting(false)
            }

            // Radial Liquid Glass Day/Night Sweep overlay (matches web theme.js)
            ZPThemeSweepOverlay(generation: controller.themeSweepGeneration, targetTheme: controller.theme)
                .ignoresSafeArea()

            // Floating transient glass toast
            if let notice = controller.noticeBanner {
                VStack {
                    Spacer()
                    Text(notice)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(palette.isDark ? .white : palette.ink)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                        .background(
                            Capsule(style: .continuous)
                                .fill(palette.cardFillStrong)
                                .overlay(
                                    Capsule(style: .continuous)
                                        .strokeBorder(palette.border, lineWidth: 0.85)
                                )
                        )
                        .shadow(color: palette.windowShadow, radius: 14, y: 5)
                        .padding(.bottom, 16)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
                .allowsHitTesting(false)
            }
        }
        .frame(width: 372)
        .frame(minHeight: showDrawer ? 652 : 522)
        .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 26, style: .continuous)
                .strokeBorder(
                    LinearGradient(
                        colors: [palette.topBevel, palette.border, palette.borderSoft],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 1
                )
        )
        .preferredColorScheme(controller.theme.colorScheme)
        .onDrop(of: [.fileURL, .plainText], isTargeted: $isDropTargeted, perform: handleDrop(providers:))
        .animation(.spring(response: 0.36, dampingFraction: 0.82), value: showDrawer)
        .animation(.easeInOut(duration: 0.25), value: controller.noticeBanner)
        .animation(.easeInOut(duration: 0.25), value: showPasteField)
        .animation(.easeInOut(duration: 0.35), value: controller.theme)
        // Invisible keyboard shortcuts (Space to toggle when not editing, ⌘T theme, ⌘, prefs, ⌘W hide)
        .background(keyboardShortcuts)
    }

    // MARK: - Keyboard Shortcuts

    private var keyboardShortcuts: some View {
        ZStack {
            if !showPasteField {
                Button("") { handlePrimaryOrbTap() }
                    .keyboardShortcut(.space, modifiers: [])
            }
            Button("") { controller.toggleTheme() }
                .keyboardShortcut("t", modifiers: .command)
            Button("") {
                if controller.credential != nil {
                    confirmUnpair = false
                    showDrawer.toggle()
                }
            }
            .keyboardShortcut(",", modifiers: .command)
            Button("") { NSApp.keyWindow?.orderOut(nil) }
                .keyboardShortcut("w", modifiers: .command)
        }
        .frame(width: 0, height: 0)
        .opacity(0)
        .allowsHitTesting(false)
    }

    // MARK: - Top Architectural Bar (matches web `.brand`)

    private var topBar: some View {
        HStack(spacing: 8) {
            // ZeroProxy Z mark + live domain pill
            HStack(spacing: 8) {
                ZPBrandMark(palette: palette, size: 22)

                HStack(spacing: 6) {
                    Circle()
                        .fill(statusDotColor)
                        .frame(width: 6.5, height: 6.5)
                        .shadow(color: statusDotColor.opacity(0.75), radius: 3.5)
                    Text(controller.credential?.domain ?? "ZeroProxy")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.ink)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .padding(.leading, 5)
            .padding(.trailing, 11)
            .padding(.vertical, 5)
            .background(glassPill)

            Spacer(minLength: 4)

            // Day / Night toggle (mirrors web #themeBtn)
            Button {
                controller.toggleTheme()
            } label: {
                Image(systemName: controller.theme == .dark ? "sun.max.fill" : "moon.fill")
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(controller.theme == .dark ? palette.warn : palette.accent2)
                    .frame(width: 28, height: 28)
                    .background(glassCircle)
            }
            .buttonStyle(.plain)
            .help(str.themeTip)

            // Bilingual EN / 中 toggle (mirrors web #langBtn)
            Button {
                controller.toggleLang()
            } label: {
                Text(controller.lang.toggleBadge)
                    .font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(palette.ink)
                    .frame(minWidth: 28)
                    .frame(height: 28)
                    .padding(.horizontal, 4)
                    .background(glassPill)
            }
            .buttonStyle(.plain)
            .help(str.langTip)

            if controller.credential != nil {
                Button {
                    confirmUnpair = false
                    showDrawer.toggle()
                } label: {
                    Image(systemName: showDrawer ? "chevron.down" : "slider.horizontal.3")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(showDrawer ? palette.accent : palette.ink.opacity(0.82))
                        .frame(width: 28, height: 28)
                        .background(glassCircle)
                }
                .buttonStyle(.plain)
                .help(str.prefsTip)
            }

            Button {
                NSApp.keyWindow?.orderOut(nil)
            } label: {
                Image(systemName: "minus")
                    .font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(palette.sub)
                    .frame(width: 28, height: 28)
                    .background(glassCircle)
            }
            .buttonStyle(.plain)
            .help(str.hideTip)
        }
    }

    // MARK: - Unpaired Zero-Parameter Onboarding

    private var unpairedFooter: some View {
        VStack(spacing: 11) {
            VStack(spacing: 5) {
                Text(str.zeroParamTitle)
                    .font(.system(size: 12.2, weight: .semibold))
                    .foregroundStyle(palette.ink)
                Text(str.zeroParamHint)
                    .font(.system(size: 11.4))
                    .foregroundStyle(palette.sub)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 10)
            }
            .padding(.vertical, 12)
            .padding(.horizontal, 14)
            .frame(maxWidth: .infinity)
            .background(glassCard)

            if showPasteField {
                HStack(spacing: 8) {
                    TextField(str.pastePlaceholder, text: $pasteInput)
                        .textFieldStyle(.plain)
                        .font(.system(size: 11.5, design: .monospaced))
                        .foregroundStyle(palette.ink)
                        .onSubmit { submitPaste() }

                    Button(str.pairAction) { submitPaste() }
                        .buttonStyle(.plain)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 5)
                        .background(
                            Capsule().fill(
                                LinearGradient(
                                    colors: [palette.accent, palette.accent2],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                )
                            )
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
                        Text(str.pasteButton)
                            .font(.system(size: 12.2, weight: .semibold))
                    }
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9.5)
                    .background(
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [palette.accent, palette.accent2],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                            .shadow(color: palette.accent.opacity(0.32), radius: 10, y: 4)
                    )
                }
                .buttonStyle(.plain)

                Button {
                    openConnectProfilePicker()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "folder")
                            .font(.system(size: 12))
                        Text(str.importButton)
                            .font(.system(size: 12.2, weight: .medium))
                    }
                    .foregroundStyle(palette.ink)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9.5)
                    .background(glassCard)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 16)
    }

    // MARK: - Paired Telemetry Capsule

    private var pairedFooter: some View {
        VStack(spacing: 10) {
            if controller.phase == .connected || controller.phase == .reconnecting {
                TimelineView(.periodic(from: .now, by: 1.0)) { tick in
                    VStack(spacing: 10) {
                        HStack(spacing: 8) {
                            // Interactive active node + latency button (tap to re-probe fastest node)
                            Button {
                                controller.reprobeNow()
                            } label: {
                                HStack(spacing: 6) {
                                    Image(systemName: controller.isProbing ? "arrow.triangle.2.circlepath" : "bolt.shield.fill")
                                        .font(.system(size: 11.5, weight: .semibold))
                                        .foregroundStyle(palette.ok)
                                    Text(controller.telemetry.activeNode)
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(palette.ink)
                                        .lineLimit(1)
                                        .truncationMode(.tail)
                                }
                            }
                            .buttonStyle(.plain)
                            .help(str.reprobeTip)

                            Spacer()

                            if let ms = controller.telemetry.latencyMs {
                                Text("\(ms) ms")
                                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(latencyColor(ms))
                                    .padding(.horizontal, 7.5)
                                    .padding(.vertical, 2.5)
                                    .background(Capsule().fill(latencyColor(ms).opacity(palette.isDark ? 0.16 : 0.12)))
                            }

                            Text(ByteFormatter.duration(controller.telemetry.connectedSince, now: tick.date))
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .foregroundStyle(palette.sub)
                        }

                        // Real-time throughput counters + gradient sparkline waveform
                        HStack(alignment: .bottom, spacing: 12) {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 4) {
                                    Image(systemName: "arrow.down")
                                        .font(.system(size: 9.5, weight: .bold))
                                        .foregroundStyle(palette.teal)
                                    Text(ByteFormatter.speed(controller.telemetry.downBytesPerSec))
                                        .font(.system(size: 12, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(palette.ink)
                                }
                                HStack(spacing: 4) {
                                    Image(systemName: "arrow.up")
                                        .font(.system(size: 9.5, weight: .bold))
                                        .foregroundStyle(palette.accent)
                                    Text(ByteFormatter.speed(controller.telemetry.upBytesPerSec))
                                        .font(.system(size: 11, weight: .medium, design: .monospaced))
                                        .foregroundStyle(palette.sub)
                                }
                            }
                            .frame(width: 98, alignment: .leading)

                            SparklineWaveform(values: controller.telemetry.rateHistory, palette: palette)
                                .frame(height: 30)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .background(glassCard)
                }
            } else {
                // Clean architectural standby pill
                HStack(spacing: 8) {
                    Image(systemName: "shield")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.accent)
                    Text(str.routingTitle(controller.routingMode))
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(palette.ink)
                    Text("·")
                        .foregroundStyle(palette.muted)
                    Text(str.takeoverTitle(controller.takeoverMode))
                        .font(.system(size: 12, weight: .regular))
                        .foregroundStyle(palette.sub)
                    Spacer()
                    Text(str.standbyBadge)
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(palette.sub)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2.5)
                        .background(Capsule().fill(palette.trackFill))
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 11)
                .background(glassCard)
            }
        }
        .padding(.horizontal, 16)
    }

    // MARK: - Expandable Preferences Drawer

    private var settingsDrawer: some View {
        VStack(alignment: .leading, spacing: 12) {
            Rectangle()
                .fill(palette.borderSoft)
                .frame(height: 1)

            // Routing mode
            VStack(alignment: .leading, spacing: 6) {
                Text(str.routingSection)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(palette.sub)
                    .tracking(0.6)
                HStack(spacing: 6) {
                    ForEach(RoutingMode.allCases) { mode in
                        let selected = controller.routingMode == mode
                        Button {
                            controller.setRoutingMode(mode)
                        } label: {
                            Text(str.routingTitle(mode))
                                .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                                .foregroundStyle(selected ? palette.accent : palette.sub)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6.5)
                                .background(
                                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                                        .fill(selected ? palette.accentSoft : palette.trackFill)
                                        .overlay(
                                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                                .strokeBorder(selected ? palette.accent.opacity(0.35) : palette.borderSoft, lineWidth: 0.75)
                                        )
                                )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Takeover mode
            VStack(alignment: .leading, spacing: 6) {
                Text(str.takeoverSection)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(palette.sub)
                    .tracking(0.6)
                HStack(spacing: 6) {
                    ForEach(TakeoverMode.allCases) { mode in
                        let selected = controller.takeoverMode == mode
                        Button {
                            controller.setTakeoverMode(mode)
                        } label: {
                            VStack(spacing: 2) {
                                Text(str.takeoverTitle(mode))
                                    .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                                    .foregroundStyle(selected ? palette.accent : palette.ink.opacity(0.86))
                                Text(str.takeoverHint(mode))
                                    .font(.system(size: 9.8))
                                    .foregroundStyle(palette.sub)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 6.5)
                            .background(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .fill(selected ? palette.accentSoft : palette.trackFill)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .strokeBorder(selected ? palette.accent.opacity(0.35) : palette.borderSoft, lineWidth: 0.75)
                                    )
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Utility actions
            HStack(spacing: 8) {
                Button {
                    controller.syncNow()
                } label: {
                    Label(controller.isSyncingConfig ? str.syncingConfig : str.syncConfig, systemImage: "arrow.triangle.2.circlepath")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.ink)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(glassPill)
                }
                .buttonStyle(.plain)
                .disabled(controller.isSyncingConfig)

                Button {
                    controller.openPanelInBrowser()
                } label: {
                    Label(str.openPanel, systemImage: "safari")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.ink)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(glassPill)
                }
                .buttonStyle(.plain)

                Spacer()

                if confirmUnpair {
                    Button(str.confirmUnbind) {
                        confirmUnpair = false
                        showDrawer = false
                        controller.unpair()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(palette.err)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Capsule().fill(palette.err.opacity(0.14)))
                } else {
                    Button(str.unbind) {
                        confirmUnpair = true
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(palette.sub)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                }
            }
        }
        .padding(.horizontal, 16)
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
        panel.title = controller.lang == .en ? "Choose ZeroProxy Connect Profile (.zpconnect)" : "选择 ZeroProxy 配对文件 (.zpconnect)"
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

    // MARK: - Surface Styling Helpers (matched to tokens.css)

    private var statusDotColor: Color {
        switch controller.phase {
        case .connected: return palette.ok
        case .connecting, .pairing: return palette.accent
        case .reconnecting: return palette.warn
        case .error: return palette.err
        default: return palette.muted
        }
    }

    private func latencyColor(_ ms: Int) -> Color {
        if ms < 120 { return palette.ok }
        if ms < 260 { return palette.warn }
        return palette.err
    }

    private var glassCard: some View {
        RoundedRectangle(cornerRadius: 16, style: .continuous)
            .fill(palette.cardFill)
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(
                        LinearGradient(
                            colors: [palette.topBevel, palette.border, palette.borderSoft],
                            startPoint: .top,
                            endPoint: .bottom
                        ),
                        lineWidth: 0.85
                    )
            )
            .shadow(color: palette.windowShadow.opacity(palette.isDark ? 0.35 : 0.45), radius: 10, y: 4)
    }

    private var glassPill: some View {
        Capsule(style: .continuous)
            .fill(palette.pillFill)
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(
                        LinearGradient(
                            colors: [palette.topBevel, palette.border],
                            startPoint: .top,
                            endPoint: .bottom
                        ),
                        lineWidth: 0.75
                    )
            )
    }

    private var glassCircle: some View {
        Circle()
            .fill(palette.pillFill)
            .overlay(
                Circle()
                    .strokeBorder(
                        LinearGradient(
                            colors: [palette.topBevel, palette.border],
                            startPoint: .top,
                            endPoint: .bottom
                        ),
                        lineWidth: 0.75
                    )
            )
    }
}

// MARK: - Native Vibrancy & Architectural Mesh Backdrop

struct VisualEffectBackdrop: NSViewRepresentable {
    let material: NSVisualEffectView.Material
    let blendingMode: NSVisualEffectView.BlendingMode
    let theme: ZPTheme

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        view.appearance = theme.nsAppearance
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.blendingMode = blendingMode
        nsView.appearance = theme.nsAppearance
    }
}

/// Mirrors ZeroProxy web's ambient mesh pools (`--mesh-a/b/c`) + architectural micro-grid (`--mesh-grid`).
private struct AmbientMeshBackdrop: View {
    let palette: ZPPalette
    let phase: ConnectionPhase

    var body: some View {
        ZStack {
            palette.bgTint

            // Architectural 24pt micro-grid (signature ZeroProxy Connection Field texture)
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

            // Mesh Pool A (top-left cobalt / sky)
            RadialGradient(
                colors: [
                    phase.isActive ? palette.ok.opacity(palette.isDark ? 0.22 : 0.18) : palette.meshA,
                    .clear,
                ],
                center: UnitPoint(x: 0.18, y: 0.12),
                startRadius: 10,
                endRadius: 240
            )

            // Mesh Pool B (top-right indigo)
            RadialGradient(
                colors: [palette.meshB, .clear],
                center: UnitPoint(x: 0.88, y: 0.24),
                startRadius: 10,
                endRadius: 220
            )

            // Mesh Pool C (bottom teal / emerald)
            RadialGradient(
                colors: [
                    phase.isActive ? palette.teal.opacity(palette.isDark ? 0.20 : 0.16) : palette.meshC,
                    .clear,
                ],
                center: UnitPoint(x: 0.52, y: 0.96),
                startRadius: 10,
                endRadius: 220
            )
        }
        .animation(.easeInOut(duration: 0.7), value: phase)
        .animation(.easeInOut(duration: 0.45), value: palette.isDark)
    }
}

private struct SparklineWaveform: View {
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
                            colors: [palette.teal.opacity(0.32), palette.teal.opacity(0.01)],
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
