import AppKit
import SwiftUI

/// Control Center × ZeroProxy Design System v5 Mini-Cockpit for the macOS Menu Bar.
/// Delivers the same Liquid Glass optical craft, gliding glass lens, and one-tap switch ritual
/// as the main console — without needing to leave the user's current workspace.
struct MenuBarView: View {
    @ObservedObject var controller: ConnectionController
    let onOpenMainWindow: () -> Void

    @Namespace private var lensNS
    @State private var heroHover = false
    @State private var quitHover = false

    private var palette: ZPPalette { ZPPalette.forTheme(controller.theme) }
    private var str: ZPStrings { ZPStrings(lang: controller.lang) }

    var body: some View {
        ZStack {
            // 原生 macOS 毛玻璃 vibrancy（与主窗口同款）+ 淡 ambient mesh ——
            // 通透、高级、随 Light/Dark 适配，透出壁纸柔焦而非硬编码深色光晕。
            VisualEffectBackdrop(material: .hudWindow, blendingMode: .behindWindow, theme: controller.theme)
                .ignoresSafeArea()
            AmbientMeshBackdrop(palette: palette, phase: controller.phase)
                .ignoresSafeArea()

            VStack(spacing: 10) {
                heroPowerDeck

                if controller.credential != nil {
                    telemetryOrStandbyDeck
                    glidingRoutingTrack
                    glidingExitTrack
                    takeoverBentoRow
                } else {
                    unpairedMiniCard
                }

                if controller.updateState.availableVersion != nil {
                    ZPUpdateBanner(state: controller.updateState, palette: palette, str: str) {
                        controller.performSelfUpdate()
                    }
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }

                utilityDock
            }
            .padding(.horizontal, 12)
            .padding(.top, 12 + MenuBarBubbleShape.tailHeight)
            .padding(.bottom, 12)
            .opacity(controller.isLangDipping ? 0.24 : 1.0)
            .blur(radius: controller.isLangDipping ? 3.0 : 0)
            .offset(y: controller.isLangDipping ? 2.0 : 0)
            .animation(.easeInOut(duration: 0.16), value: controller.isLangDipping)

            // Radial Liquid Glass Day/Night Sweep synced with the main console
            ZPThemeSweepOverlay(generation: controller.themeSweepGeneration, targetTheme: controller.theme)
                .ignoresSafeArea()

            // Subtle floating notice toast inside popover
            if let notice = controller.noticeBanner {
                VStack {
                    Spacer()
                    Text(notice)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.isDark ? .white : palette.ink)
                        .padding(.horizontal, 11)
                        .padding(.vertical, 6)
                        .background(
                            Capsule(style: .continuous)
                                .fill(palette.cardFillStrong)
                                .overlay(Capsule().strokeBorder(palette.border, lineWidth: 0.8))
                        )
                        .shadow(color: palette.windowShadow, radius: 10, y: 4)
                        .padding(.bottom, 10)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
                .allowsHitTesting(false)
            }
        }
        .frame(width: MenuBarBubbleMetrics.contentWidth)
        .clipShape(MenuBarBubbleShape())
        .overlay(
            MenuBarBubbleShape()
                .stroke(Color.white.opacity(0.10), lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.5), radius: MenuBarBubbleMetrics.shadowRadius, y: MenuBarBubbleMetrics.shadowY)
        .padding(MenuBarBubbleMetrics.shadowPadding)
        .preferredColorScheme(controller.theme.colorScheme)
        .animation(.easeInOut(duration: 0.25), value: controller.noticeBanner)
        .animation(.easeInOut(duration: 0.35), value: controller.theme)
    }

    // MARK: - 1. Hero Mini-Orb Power Deck

    private var heroPowerDeck: some View {
        Button {
            if controller.credential == nil {
                onOpenMainWindow()
            } else {
                controller.toggleConnection()
            }
        } label: {
            HStack(spacing: 11) {
                MiniLiquidOrb(
                    phase: controller.phase,
                    palette: palette,
                    activityLevel: controller.telemetry.activityLevel,
                    rippleGeneration: controller.rippleGeneration
                )
                .scaleEffect(heroHover ? 1.04 : 1.0)
                .animation(.spring(response: 0.32, dampingFraction: 0.72), value: heroHover)

                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(str.headline(controller.phase))
                            .font(.system(size: 14, weight: .semibold, design: .rounded))
                            .foregroundStyle(palette.ink)
                            .lineLimit(1)

                        Spacer(minLength: 4)

                        if controller.phase == .connected {
                            TimelineView(.periodic(from: .now, by: 1.0)) { tick in
                                Text(ByteFormatter.duration(controller.telemetry.connectedSince, now: tick.date))
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(palette.ok)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2.5)
                                    .background(Capsule().fill(palette.ok.opacity(palette.isDark ? 0.16 : 0.12)))
                            }
                        } else {
                            Text(controller.phase.isBusy ? str.busyBtn : (controller.credential == nil ? "NEW" : str.standbyBadge))
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(controller.phase.isBusy ? palette.accent : palette.sub)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2.5)
                                .background(Capsule().fill(controller.phase.isBusy ? palette.accentSoft : palette.trackFill))
                        }
                    }

                    HStack(spacing: 6) {
                        ZPBrandMark(palette: palette, size: 15)
                        Text(controller.credential?.domain ?? str.unpairedShort)
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.sub)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }

                    Text(heroActionHint)
                        .font(.system(size: 10.5))
                        .foregroundStyle(controller.phase.isActive ? palette.teal : palette.muted)
                        .lineLimit(1)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .fill(palette.cardFill)
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [
                                        (controller.phase.isActive ? palette.ok : palette.accent).opacity(heroHover ? 0.10 : 0.04),
                                        .clear,
                                    ],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .strokeBorder(
                                LinearGradient(
                                    colors: [
                                        heroHover ? (controller.phase.isActive ? palette.ok.opacity(0.55) : palette.accent.opacity(0.45)) : palette.topBevel,
                                        palette.border,
                                    ],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                ),
                                lineWidth: 0.9
                            )
                    )
                    .shadow(color: palette.windowShadow.opacity(palette.isDark ? 0.32 : 0.35), radius: 10, y: 4)
            )
        }
        .buttonStyle(.plain)
        .disabled(controller.phase.isBusy)
        .onHover { heroHover = $0 }
    }

    private var heroActionHint: String {
        if controller.credential == nil { return str.tapToPair }
        if controller.phase.isActive { return str.tapToDisconnect }
        if controller.waitingForPortDrain { return str.portDrainSubtitle }
        if controller.phase.isBusy { return str.subtitle(controller.phase) }
        return str.tapToConnect
    }

    // MARK: - 2. Steady-Height Telemetry / Standby Bento Card

    private var telemetryOrStandbyDeck: some View {
        Group {
            if controller.phase == .connected || controller.phase == .reconnecting {
                VStack(spacing: 8) {
                    HStack(spacing: 8) {
                        Button {
                            controller.reprobeNow()
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: controller.isProbing ? "arrow.triangle.2.circlepath" : "bolt.shield.fill")
                                    .font(.system(size: 11, weight: .semibold))
                                    .foregroundStyle(palette.ok)
                                Text(controller.telemetry.activeNode)
                                    .font(.system(size: 11.8, weight: .semibold))
                                    .foregroundStyle(palette.ink)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                            }
                        }
                        .buttonStyle(.plain)
                        .help(str.reprobeTip)

                        Spacer()

                        if let ms = controller.telemetry.latencyMs {
                            Button {
                                controller.reprobeNow()
                            } label: {
                                HStack(spacing: 3) {
                                    Text("\(ms) ms")
                                        .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                    Image(systemName: "arrow.clockwise")
                                        .font(.system(size: 8.5, weight: .bold))
                                }
                                .foregroundStyle(latencyColor(ms))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2.5)
                                .background(Capsule().fill(latencyColor(ms).opacity(palette.isDark ? 0.16 : 0.12)))
                            }
                            .buttonStyle(.plain)
                            .help(str.reprobeTip)
                        }
                    }

                    HStack(alignment: .bottom, spacing: 10) {
                        VStack(alignment: .leading, spacing: 2.5) {
                            HStack(spacing: 4) {
                                Image(systemName: "arrow.down")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(palette.teal)
                                Text(ByteFormatter.speed(controller.telemetry.downBytesPerSec))
                                    .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(palette.ink)
                            }
                            HStack(spacing: 4) {
                                Image(systemName: "arrow.up")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(palette.accent)
                                Text(ByteFormatter.speed(controller.telemetry.upBytesPerSec))
                                    .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                                    .foregroundStyle(palette.sub)
                            }
                        }
                        .frame(width: 92, alignment: .leading)

                        SparklineWaveform(values: controller.telemetry.rateHistory, palette: palette)
                            .frame(height: 28)
                    }
                }
            } else {
                // Balanced steady-height Standby Card (prevents jarring vertical collapse)
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            Image(systemName: "checkmark.shield.fill")
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.accent)
                            Text("\(str.routingTitle(controller.routingMode)) · \(str.takeoverTitle(controller.takeoverMode))")
                                .font(.system(size: 11.8, weight: .semibold))
                                .foregroundStyle(palette.ink)
                                .lineLimit(1)
                        }
                        Text(str.standbyReadyLine)
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.sub)
                            .lineLimit(1)
                    }

                    Spacer()

                    Button {
                        controller.syncNow()
                    } label: {
                        Image(systemName: "arrow.triangle.2.circlepath")
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(palette.ink.opacity(0.85))
                            .frame(width: 28, height: 28)
                            .background(Circle().fill(palette.trackFill))
                    }
                    .buttonStyle(.plain)
                    .disabled(controller.isSyncingConfig)
                    .help(str.syncConfig)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, minHeight: 72, alignment: .center)
        .background(glassBentoCard)
    }

    // MARK: - 3. Gliding Liquid Glass Lens Routing Picker

    private var glidingRoutingTrack: some View {
        HStack(spacing: 3) {
            ForEach(RoutingMode.allCases) { mode in
                let selected = controller.routingMode == mode
                Button {
                    withAnimation(.spring(response: 0.34, dampingFraction: 0.78)) {
                        controller.setRoutingMode(mode)
                    }
                } label: {
                    Text(str.routingTitle(mode))
                        .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                        .foregroundStyle(selected ? palette.ink : palette.sub)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 6.5)
                        .background {
                            if selected {
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .fill(palette.cardFillStrong)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .strokeBorder(
                                                LinearGradient(
                                                    colors: [palette.topBevel, palette.border],
                                                    startPoint: .top,
                                                    endPoint: .bottom
                                                ),
                                                lineWidth: 0.75
                                            )
                                    )
                                    .shadow(color: palette.windowShadow.opacity(0.28), radius: 5, y: 2)
                                    .matchedGeometryEffect(id: "menuRoutingLens", in: lensNS)
                            }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(3.5)
        .background(
            RoundedRectangle(cornerRadius: 13, style: .continuous)
                .fill(palette.trackFill)
                .overlay(
                    RoundedRectangle(cornerRadius: 13, style: .continuous)
                        .strokeBorder(palette.borderSoft, lineWidth: 0.7)
                )
        )
    }

    private var glidingExitTrack: some View {
        HStack(spacing: 3) {
            ForEach(ExitMode.allCases) { mode in
                let selected = controller.exitMode == mode
                Button {
                    withAnimation(.spring(response: 0.34, dampingFraction: 0.78)) {
                        controller.setExitMode(mode)
                    }
                } label: {
                    Text(str.exitTitle(mode))
                        .font(.system(size: 10.5, weight: selected ? .semibold : .medium))
                        .foregroundStyle(selected ? palette.ink : palette.sub)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 6)
                }
                .buttonStyle(.plain)
                .background {
                    if selected {
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(palette.cardFillStrong)
                    }
                }
            }
        }
        .padding(3.5)
        .background(
            RoundedRectangle(cornerRadius: 13, style: .continuous)
                .fill(palette.trackFill)
                .overlay(
                    RoundedRectangle(cornerRadius: 13, style: .continuous)
                        .strokeBorder(palette.borderSoft, lineWidth: 0.7)
                )
        )
    }

    // MARK: - 4. Apple Control Center Dual Takeover Bento Tiles

    private var takeoverBentoRow: some View {
        HStack(spacing: 8) {
            ForEach(TakeoverMode.allCases) { mode in
                let selected = controller.takeoverMode == mode
                Button {
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.78)) {
                        controller.setTakeoverMode(mode)
                    }
                } label: {
                    HStack(spacing: 8) {
                        ZStack {
                            Circle()
                                .fill(
                                    selected
                                        ? AnyShapeStyle(LinearGradient(colors: [palette.accent, palette.accent2], startPoint: .topLeading, endPoint: .bottomTrailing))
                                        : AnyShapeStyle(palette.trackFill)
                                )
                                .frame(width: 28, height: 28)
                            Image(systemName: mode == .smartProxy ? "globe" : "network.badge.shield.half.filled")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(selected ? .white : palette.sub)
                        }

                        VStack(alignment: .leading, spacing: 1.5) {
                            Text(str.takeoverTitle(mode))
                                .font(.system(size: 11.2, weight: selected ? .semibold : .medium))
                                .foregroundStyle(selected ? palette.ink : palette.sub)
                                .lineLimit(1)
                            Text(str.takeoverHint(mode))
                                .font(.system(size: 9.5))
                                .foregroundStyle(palette.muted)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 8.5)
                    .frame(maxWidth: .infinity)
                    .background(
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .fill(selected ? palette.cardFillStrong : palette.cardFill)
                            .overlay(
                                RoundedRectangle(cornerRadius: 14, style: .continuous)
                                    .strokeBorder(
                                        selected ? palette.accent.opacity(0.42) : palette.borderSoft,
                                        lineWidth: selected ? 0.95 : 0.75
                                    )
                            )
                            .shadow(color: selected ? palette.accent.opacity(0.14) : .clear, radius: 8, y: 2)
                    )
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: - Unpaired Mini Card

    private var unpairedMiniCard: some View {
        VStack(spacing: 8) {
            Text(str.zeroParamHint)
                .font(.system(size: 11))
                .foregroundStyle(palette.sub)
                .multilineTextAlignment(.center)
                .lineLimit(2)

            HStack(spacing: 8) {
                Button {
                    if let clip = NSPasteboard.general.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines),
                       !clip.isEmpty,
                       (try? PairingTicket.parse(text: clip)) != nil {
                        controller.pairFromText(clip)
                    } else {
                        onOpenMainWindow()
                    }
                } label: {
                    Label(str.pasteButton, systemImage: "doc.on.clipboard")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 7.5)
                        .background(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .fill(LinearGradient(colors: [palette.accent, palette.accent2], startPoint: .leading, endPoint: .trailing))
                        )
                }
                .buttonStyle(.plain)
            }
        }
        .padding(11)
        .background(glassBentoCard)
    }

    // MARK: - 5. Floating Glass Utility Dock Footer

    private var utilityDock: some View {
        HStack(spacing: 5) {
            Button {
                onOpenMainWindow()
            } label: {
                Label(str.openConsole, systemImage: "macwindow")
                    .font(.system(size: 11.2, weight: .semibold))
                    .fixedSize(horizontal: true, vertical: false)
                    .foregroundStyle(palette.ink)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                    .background(glassPill)
            }
            .buttonStyle(.plain)

            if controller.credential != nil {
                Button {
                    controller.openPanelInBrowser()
                } label: {
                    Label(str.openPanel, systemImage: "safari")
                        .font(.system(size: 11.2, weight: .medium))
                        .fixedSize(horizontal: true, vertical: false)
                        .foregroundStyle(palette.sub)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 6)
                        .background(glassPill)
                }
                .buttonStyle(.plain)
            }

            Spacer(minLength: 2)

            // Toggle live compact speed next to Menu Bar Z icon
            if controller.credential != nil {
                Button {
                    controller.toggleMenuBarSpeed()
                } label: {
                    Image(systemName: "gauge.with.dots.needle.67percent")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(controller.showMenuBarSpeed ? palette.accent : palette.sub)
                        .frame(width: 26, height: 26)
                        .background(
                            Circle()
                                .fill(controller.showMenuBarSpeed ? palette.accentSoft : palette.pillFill)
                                .overlay(Circle().strokeBorder(controller.showMenuBarSpeed ? palette.accent.opacity(0.35) : palette.border, lineWidth: 0.7))
                        )
                }
                .buttonStyle(.plain)
                .help(str.menuSpeedTip)
            }

            // Day / Night toggle
            Button {
                controller.toggleTheme()
            } label: {
                Image(systemName: controller.theme == .dark ? "sun.max.fill" : "moon.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(controller.theme == .dark ? palette.warn : palette.accent2)
                    .frame(width: 26, height: 26)
                    .background(glassCircle)
            }
            .buttonStyle(.plain)
            .help(str.themeTip)

            // Bilingual toggle
            Button {
                controller.toggleLang()
            } label: {
                Text(controller.lang.toggleBadge)
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(palette.ink)
                    .frame(width: 26, height: 26)
                    .background(glassCircle)
            }
            .buttonStyle(.plain)
            .help(str.langTip)

            // Isolated Quit icon button (soft red hover prevents accidental quit)
            Button {
                controller.cleanupBeforeTermination()
                NSApp.terminate(nil)
            } label: {
                Image(systemName: "power")
                    .font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(quitHover ? palette.err : palette.sub)
                    .frame(width: 26, height: 26)
                    .background(
                        Circle()
                            .fill(quitHover ? palette.err.opacity(0.14) : palette.pillFill)
                            .overlay(Circle().strokeBorder(quitHover ? palette.err.opacity(0.35) : palette.border, lineWidth: 0.7))
                    )
            }
            .buttonStyle(.plain)
            .onHover { quitHover = $0 }
            .help(str.quitTip)
        }
        .padding(.top, 2)
    }

    // MARK: - Helpers

    private func latencyColor(_ ms: Int) -> Color {
        if ms < 120 { return palette.ok }
        if ms < 260 { return palette.warn }
        return palette.err
    }

    private var glassBentoCard: some View {
        RoundedRectangle(cornerRadius: 15, style: .continuous)
            .fill(palette.cardFill)
            .overlay(
                RoundedRectangle(cornerRadius: 15, style: .continuous)
                    .strokeBorder(
                        LinearGradient(
                            colors: [palette.topBevel, palette.border, palette.borderSoft],
                            startPoint: .top,
                            endPoint: .bottom
                        ),
                        lineWidth: 0.8
                    )
            )
    }

    private var glassPill: some View {
        Capsule(style: .continuous)
            .fill(palette.pillFill)
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(
                        LinearGradient(colors: [palette.topBevel, palette.border], startPoint: .top, endPoint: .bottom),
                        lineWidth: 0.7
                    )
            )
    }

    private var glassCircle: some View {
        Circle()
            .fill(palette.pillFill)
            .overlay(
                Circle()
                    .strokeBorder(
                        LinearGradient(colors: [palette.topBevel, palette.border], startPoint: .top, endPoint: .bottom),
                        lineWidth: 0.7
                    )
            )
    }
}
