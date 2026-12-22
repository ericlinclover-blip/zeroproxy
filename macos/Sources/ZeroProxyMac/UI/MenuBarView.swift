import AppKit
import SwiftUI

struct MenuBarView: View {
    @ObservedObject var controller: ConnectionController
    let onOpenMainWindow: () -> Void

    private var palette: ZPPalette { ZPPalette.forTheme(controller.theme) }
    private var str: ZPStrings { ZPStrings(lang: controller.lang) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Header with ZeroProxy Z mark, live status & one-tap switch
            HStack(spacing: 10) {
                ZPBrandMark(palette: palette, size: 26)

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(dotColor)
                            .frame(width: 7, height: 7)
                        Text("ZeroProxy")
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(palette.ink)
                    }
                    Text(controller.credential?.domain ?? str.unpairedShort)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.sub)
                        .lineLimit(1)
                }

                Spacer()

                if controller.credential != nil {
                    Button {
                        controller.toggleConnection()
                    } label: {
                        Text(controller.phase.isActive ? str.disconnectBtn : (controller.phase.isBusy ? str.busyBtn : str.connectBtn))
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(controller.phase.isActive ? .white : palette.ink)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5.5)
                            .background(
                                Capsule().fill(
                                    controller.phase.isActive
                                        ? palette.ok
                                        : palette.trackFill
                                )
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(controller.phase.isBusy)
                }
            }

            if controller.phase == .connected {
                VStack(spacing: 6) {
                    HStack {
                        Label(controller.telemetry.activeNode, systemImage: "bolt.shield.fill")
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(palette.ink)
                            .lineLimit(1)
                        Spacer()
                        if let ms = controller.telemetry.latencyMs {
                            Text("\(ms) ms")
                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                .foregroundStyle(palette.ok)
                        }
                    }
                    HStack {
                        Text("↓ \(ByteFormatter.speed(controller.telemetry.downBytesPerSec))")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(palette.sub)
                        Spacer()
                        Text("↑ \(ByteFormatter.speed(controller.telemetry.upBytesPerSec))")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(palette.sub)
                    }
                }
                .padding(10)
                .background(
                    RoundedRectangle(cornerRadius: 11, style: .continuous)
                        .fill(palette.trackFill)
                        .overlay(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .strokeBorder(palette.borderSoft, lineWidth: 0.7)
                        )
                )
            }

            if controller.credential != nil {
                VStack(alignment: .leading, spacing: 6) {
                    Text(str.routingSection)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(palette.sub)
                        .tracking(0.5)
                    HStack(spacing: 6) {
                        ForEach(RoutingMode.allCases) { mode in
                            let selected = controller.routingMode == mode
                            Button {
                                controller.setRoutingMode(mode)
                            } label: {
                                Text(str.routingTitle(mode))
                                    .font(.system(size: 11, weight: selected ? .semibold : .medium))
                                    .foregroundStyle(selected ? palette.accent : palette.sub)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 5.5)
                                    .background(
                                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                                            .fill(selected ? palette.accentSoft : palette.trackFill)
                                    )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }

            Divider()

            HStack(spacing: 10) {
                Button(str.openConsole) {
                    onOpenMainWindow()
                }
                .buttonStyle(.plain)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(palette.accent)

                Spacer()

                Button {
                    controller.toggleTheme()
                } label: {
                    Image(systemName: controller.theme == .dark ? "sun.max.fill" : "moon.fill")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.sub)
                }
                .buttonStyle(.plain)
                .help(str.themeTip)

                Button(controller.lang.toggleBadge) {
                    controller.toggleLang()
                }
                .buttonStyle(.plain)
                .font(.system(size: 10.5, weight: .bold))
                .foregroundStyle(palette.sub)

                Button(str.quitApp) {
                    controller.cleanupBeforeTermination()
                    NSApp.terminate(nil)
                }
                .buttonStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(palette.sub)
            }
        }
        .padding(14)
        .frame(width: 280)
        .preferredColorScheme(controller.theme.colorScheme)
    }

    private var dotColor: Color {
        switch controller.phase {
        case .connected: return palette.ok
        case .connecting, .pairing: return palette.accent
        case .reconnecting: return palette.warn
        case .error: return palette.err
        default: return palette.muted
        }
    }
}
