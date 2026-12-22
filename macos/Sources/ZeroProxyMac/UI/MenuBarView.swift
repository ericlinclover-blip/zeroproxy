import AppKit
import SwiftUI

struct MenuBarView: View {
    @ObservedObject var controller: ConnectionController
    let onOpenMainWindow: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Header with live status & one-tap switch
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(dotColor)
                            .frame(width: 8, height: 8)
                        Text("ZeroProxy")
                            .font(.system(size: 13.5, weight: .semibold))
                    }
                    Text(controller.credential?.domain ?? "尚未绑定面板")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }

                Spacer()

                if controller.credential != nil {
                    Button {
                        controller.toggleConnection()
                    } label: {
                        Text(controller.phase.isActive ? "断开" : (controller.phase.isBusy ? "处理中" : "连接"))
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(controller.phase.isActive ? .white : Color.primary)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5)
                            .background(
                                Capsule().fill(
                                    controller.phase.isActive
                                        ? Color(red: 0.14, green: 0.78, blue: 0.58)
                                        : Color.primary.opacity(0.12)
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
                            .font(.system(size: 11.5, weight: .medium))
                            .lineLimit(1)
                        Spacer()
                        if let ms = controller.telemetry.latencyMs {
                            Text("\(ms) ms")
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(.secondary)
                        }
                    }
                    HStack {
                        Text("↓ \(ByteFormatter.speed(controller.telemetry.downBytesPerSec))")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary)
                        Spacer()
                        Text("↑ \(ByteFormatter.speed(controller.telemetry.upBytesPerSec))")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(10)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(Color.primary.opacity(0.06))
                )
            }

            if controller.credential != nil {
                VStack(alignment: .leading, spacing: 6) {
                    Text("分流模式")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(.secondary)
                    HStack(spacing: 6) {
                        ForEach(RoutingMode.allCases) { mode in
                            let selected = controller.routingMode == mode
                            Button {
                                controller.setRoutingMode(mode)
                            } label: {
                                Text(mode.title)
                                    .font(.system(size: 11, weight: selected ? .semibold : .regular))
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 5)
                                    .background(
                                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                                            .fill(selected ? Color.accentColor.opacity(0.22) : Color.primary.opacity(0.05))
                                    )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }

            Divider()

            HStack {
                Button("打开主控台") {
                    onOpenMainWindow()
                }
                .buttonStyle(.plain)
                .font(.system(size: 12, weight: .medium))

                Spacer()

                Button("退出") {
                    controller.cleanupBeforeTermination()
                    NSApp.terminate(nil)
                }
                .buttonStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .frame(width: 268)
    }

    private var dotColor: Color {
        switch controller.phase {
        case .connected: return Color(red: 0.18, green: 0.88, blue: 0.64)
        case .connecting, .pairing: return .blue
        case .reconnecting: return .orange
        case .error: return .red
        default: return .gray
        }
    }
}
