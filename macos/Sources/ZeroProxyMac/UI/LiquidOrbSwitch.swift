import SwiftUI

/// Sculptural Liquid Glass optical power orb — the single tactile control of ZeroProxy for Mac.
struct LiquidOrbSwitch: View {
    let phase: ConnectionPhase
    let activityLevel: Double
    let rippleGeneration: Int
    let action: () -> Void

    @State private var isHovering = false
    @State private var isPressed = false
    @State private var hoverPoint = CGPoint(x: 0.5, y: 0.3)
    @State private var rippleStart: Date?

    private let canvasSize: CGFloat = 220
    private let orbDiameter: CGFloat = 148

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { timeline in
            let now = timeline.date
            let t = now.timeIntervalSinceReferenceDate

            ZStack {
                Canvas { context, size in
                    drawOpticalField(context: &context, size: size, time: t, now: now)
                }
                .frame(width: canvasSize, height: canvasSize)

                centerGlyph(time: t)
            }
            .frame(width: canvasSize, height: canvasSize)
            .contentShape(Circle().inset(by: (canvasSize - orbDiameter) / 2 - 8))
            .scaleEffect(isPressed ? 0.945 : (isHovering ? 1.028 : 1.0))
            .animation(.spring(response: 0.32, dampingFraction: 0.68), value: isPressed)
            .animation(.spring(response: 0.42, dampingFraction: 0.78), value: isHovering)
            .onContinuousHover { hoverPhase in
                switch hoverPhase {
                case .active(let loc):
                    isHovering = true
                    hoverPoint = CGPoint(
                        x: max(0, min(1, loc.x / canvasSize)),
                        y: max(0, min(1, loc.y / canvasSize))
                    )
                case .ended:
                    isHovering = false
                    hoverPoint = CGPoint(x: 0.5, y: 0.28)
                }
            }
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { value in
                        if !isPressed { isPressed = true }
                        hoverPoint = CGPoint(
                            x: max(0, min(1, value.location.x / canvasSize)),
                            y: max(0, min(1, value.location.y / canvasSize))
                        )
                    }
                    .onEnded { value in
                        isPressed = false
                        let dx = value.location.x - canvasSize / 2
                        let dy = value.location.y - canvasSize / 2
                        if hypot(dx, dy) <= orbDiameter * 0.62 {
                            action()
                        }
                    }
            )
            .onChange(of: rippleGeneration) { _, _ in
                rippleStart = Date()
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(accessibilityTitle)
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { action() }
        }
    }

    private var accessibilityTitle: String {
        switch phase {
        case .connected: return "断开 ZeroProxy 安全连接"
        case .connecting, .pairing, .reconnecting: return phase.headline
        case .disconnecting: return "正在断开连接"
        case .unpaired: return "绑定并连接 ZeroProxy"
        case .disconnected, .error: return "开启 ZeroProxy 安全连接"
        }
    }

    // MARK: - Optical Canvas Rendering

    private func drawOpticalField(context: inout GraphicsContext, size: CGSize, time t: TimeInterval, now: Date) {
        let center = CGPoint(x: size.width / 2, y: size.height / 2)
        let radius = orbDiameter / 2
        let palette = paletteForPhase(phase)

        let energy: Double = {
            switch phase {
            case .connected: return 0.55 + activityLevel * 0.45
            case .connecting, .pairing, .reconnecting: return 0.85
            case .disconnecting: return 0.35
            case .error: return 0.45
            case .unpaired, .disconnected: return isHovering ? 0.30 : 0.16
            }
        }()

        let breathe = sin(t * (phase.isBusy ? 3.8 : (phase == .connected ? 1.85 : 0.95))) * 0.5 + 0.5

        // 1. Expanding photonic lock-in shockwave ripple
        if let start = rippleStart {
            let elapsed = now.timeIntervalSince(start)
            if elapsed >= 0 && elapsed < 1.35 {
                let p = elapsed / 1.35
                let eased = 1.0 - pow(1.0 - p, 3.0)
                let waveR = radius + CGFloat(eased) * 44
                let alpha = (1.0 - p) * 0.62
                let waveRect = CGRect(x: center.x - waveR, y: center.y - waveR, width: waveR * 2, height: waveR * 2)
                context.stroke(
                    Path(ellipseIn: waveRect),
                    with: .color(palette.primary.opacity(alpha)),
                    lineWidth: max(0.8, 3.2 * (1.0 - p))
                )
            }
        }

        // 2. Ambient diffused aurora halo behind the orb
        let haloRadius = radius * (1.36 + CGFloat(breathe * 0.10 * energy) + (isHovering ? 0.05 : 0))
        let haloRect = CGRect(x: center.x - haloRadius, y: center.y - haloRadius, width: haloRadius * 2, height: haloRadius * 2)
        context.fill(
            Path(ellipseIn: haloRect),
            with: .radialGradient(
                Gradient(stops: [
                    .init(color: palette.primary.opacity(0.32 * energy), location: 0.25),
                    .init(color: palette.secondary.opacity(0.18 * energy), location: 0.62),
                    .init(color: .clear, location: 1.0),
                ]),
                center: center,
                startRadius: radius * 0.3,
                endRadius: haloRadius
            )
        )

        // 3. Outer delicate refraction ring
        let outerRingR = radius + 7.5 + CGFloat(breathe * 1.6)
        let outerRingRect = CGRect(x: center.x - outerRingR, y: center.y - outerRingR, width: outerRingR * 2, height: outerRingR * 2)
        context.stroke(
            Path(ellipseIn: outerRingRect),
            with: .conicGradient(
                Gradient(colors: [
                    palette.primary.opacity(phase.isActive ? 0.55 : 0.20),
                    palette.secondary.opacity(phase.isActive ? 0.30 : 0.08),
                    Color.white.opacity(isHovering ? 0.38 : 0.16),
                    palette.primary.opacity(phase.isActive ? 0.55 : 0.20),
                ]),
                center: center,
                angle: .radians(t * (phase.isBusy ? 2.4 : 0.45))
            ),
            lineWidth: phase.isActive ? 1.5 : 1.0
        )

        // 4. Busy orbital energy arc (connecting / pairing / reconnecting)
        if phase.isBusy {
            let arcR = radius + 7.5
            let startAngle = Angle.radians(t * 3.1)
            let endAngle = Angle.radians(t * 3.1 + .pi * 0.72)
            var arcPath = Path()
            arcPath.addArc(center: center, radius: arcR, startAngle: startAngle, endAngle: endAngle, clockwise: false)
            context.stroke(
                arcPath,
                with: .linearGradient(
                    Gradient(colors: [palette.primary.opacity(0.05), palette.primary, Color.white.opacity(0.9)]),
                    startPoint: CGPoint(x: center.x - arcR, y: center.y),
                    endPoint: CGPoint(x: center.x + arcR, y: center.y)
                ),
                style: StrokeStyle(lineWidth: 2.6, lineCap: .round)
            )
        }

        // 5. Sculpted Liquid Glass sphere body (clipped internal refraction & caustics)
        let sphereRect = CGRect(x: center.x - radius, y: center.y - radius, width: orbDiameter, height: orbDiameter)
        let spherePath = Path(ellipseIn: sphereRect)

        // Subtle drop shadow underneath glass lens
        context.drawLayer { shadowCtx in
            shadowCtx.addFilter(.shadow(color: Color.black.opacity(0.42), radius: 18, x: 0, y: 12))
            shadowCtx.fill(spherePath, with: .color(Color.black.opacity(0.28)))
        }

        context.drawLayer { inner in
            inner.clip(to: spherePath)

            // Deep translucent obsidian / sapphire / emerald base fill
            inner.fill(
                spherePath,
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: palette.coreTop, location: 0.0),
                        .init(color: palette.coreMid, location: 0.56),
                        .init(color: palette.coreEdge, location: 1.0),
                    ]),
                    center: CGPoint(x: center.x - radius * 0.18, y: center.y - radius * 0.24),
                    startRadius: 4,
                    endRadius: radius * 1.15
                )
            )

            // Flowing internal liquid-light plasma blobs (3 phase-modulated harmonic orbits)
            let blobCount = 3
            for i in 0 ..< blobCount {
                let speed = (phase.isBusy ? 1.9 : (phase == .connected ? 0.92 : 0.38)) * (i.isMultiple(of: 2) ? 1.0 : -0.82)
                let angle = t * speed + Double(i) * (2.0 * .pi / Double(blobCount))
                let orbit = radius * (phase == .connected ? 0.38 : 0.28)
                let bx = center.x + cos(angle) * orbit + (hoverPoint.x - 0.5) * 18
                let by = center.y + sin(angle * 1.15) * orbit + (hoverPoint.y - 0.5) * 18
                let br = radius * (0.64 + CGFloat(breathe * 0.09))
                let blobColor = i == 0 ? palette.primary : (i == 1 ? palette.secondary : palette.accent)
                let blobOpacity = (phase.isActive || phase.isBusy) ? (0.42 + activityLevel * 0.22) : 0.22
                let bRect = CGRect(x: bx - br, y: by - br, width: br * 2, height: br * 2)
                inner.fill(
                    Path(ellipseIn: bRect),
                    with: .radialGradient(
                        Gradient(colors: [blobColor.opacity(blobOpacity), .clear]),
                        center: CGPoint(x: bx, y: by),
                        startRadius: 2,
                        endRadius: br
                    )
                )
            }

            // Interactive cursor-tracked optical specular glint
            let glintCenter = CGPoint(
                x: center.x + (hoverPoint.x - 0.5) * radius * 0.85,
                y: center.y + (hoverPoint.y - 0.5) * radius * 0.85 - radius * 0.22
            )
            let glintR = radius * 0.72
            inner.fill(
                Path(ellipseIn: CGRect(x: glintCenter.x - glintR, y: glintCenter.y - glintR, width: glintR * 2, height: glintR * 2)),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(isHovering ? 0.34 : 0.22), location: 0.0),
                        .init(color: Color.white.opacity(0.06), location: 0.45),
                        .init(color: .clear, location: 1.0),
                    ]),
                    center: glintCenter,
                    startRadius: 0,
                    endRadius: glintR
                )
            )

            // Upper curved glass meniscus reflection
            let capRect = CGRect(
                x: center.x - radius * 0.74,
                y: center.y - radius * 0.90,
                width: radius * 1.48,
                height: radius * 0.78
            )
            inner.fill(
                Path(ellipseIn: capRect),
                with: .linearGradient(
                    Gradient(colors: [Color.white.opacity(0.42), Color.white.opacity(0.02)]),
                    startPoint: CGPoint(x: center.x, y: capRect.minY),
                    endPoint: CGPoint(x: center.x, y: capRect.maxY)
                )
            )

            // Bottom internal bounce caustic
            let bounceRect = CGRect(
                x: center.x - radius * 0.62,
                y: center.y + radius * 0.44,
                width: radius * 1.24,
                height: radius * 0.58
            )
            inner.fill(
                Path(ellipseIn: bounceRect),
                with: .radialGradient(
                    Gradient(colors: [palette.primary.opacity(phase.isActive ? 0.55 : 0.20), .clear]),
                    center: CGPoint(x: center.x, y: center.y + radius * 0.78),
                    startRadius: 2,
                    endRadius: radius * 0.65
                )
            )
        }

        // 6. Crisp Fresnel specular rim highlight
        context.stroke(
            spherePath,
            with: .linearGradient(
                Gradient(stops: [
                    .init(color: Color.white.opacity(0.72), location: 0.0),
                    .init(color: palette.primary.opacity(phase.isActive ? 0.55 : 0.22), location: 0.48),
                    .init(color: Color.white.opacity(0.28), location: 1.0),
                ]),
                startPoint: CGPoint(x: center.x - radius * 0.5, y: center.y - radius),
                endPoint: CGPoint(x: center.x + radius * 0.5, y: center.y + radius)
            ),
            lineWidth: 1.35
        )
    }

    // MARK: - Center Power Emblem

    @ViewBuilder
    private func centerGlyph(time t: TimeInterval) -> some View {
        let palette = paletteForPhase(phase)
        let activeGlow = phase.isActive || phase.isBusy

        ZStack {
            // Subtle inner glass medallion
            Circle()
                .fill(Color.white.opacity(activeGlow ? 0.11 : 0.06))
                .frame(width: 62, height: 62)
                .overlay(
                    Circle()
                        .strokeBorder(Color.white.opacity(activeGlow ? 0.30 : 0.16), lineWidth: 0.8)
                )

            Image(systemName: glyphName)
                .font(.system(size: 27, weight: .light))
                .foregroundStyle(
                    LinearGradient(
                        colors: activeGlow
                            ? [Color.white, palette.primary.opacity(0.95)]
                            : [Color.white.opacity(0.92), Color.white.opacity(0.62)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
                .shadow(color: palette.primary.opacity(activeGlow ? 0.85 : 0.18), radius: activeGlow ? 12 : 4)
                .rotationEffect(.degrees(phase.isBusy ? (t * 65).truncatingRemainder(dividingBy: 360) : 0))
                .animation(.easeInOut(duration: 0.25), value: phase)
        }
        .allowsHitTesting(false)
    }

    private var glyphName: String {
        switch phase {
        case .unpaired: return "link"
        case .pairing, .connecting, .reconnecting: return "sparkle"
        case .disconnecting: return "power"
        case .connected, .disconnected, .error: return "power"
        }
    }

    // MARK: - Optical Color Palette

    private struct OrbPalette {
        let primary: Color
        let secondary: Color
        let accent: Color
        let coreTop: Color
        let coreMid: Color
        let coreEdge: Color
    }

    private func paletteForPhase(_ p: ConnectionPhase) -> OrbPalette {
        switch p {
        case .connected:
            return OrbPalette(
                primary: Color(red: 0.18, green: 0.94, blue: 0.72),
                secondary: Color(red: 0.14, green: 0.72, blue: 0.98),
                accent: Color(red: 0.45, green: 0.98, blue: 0.88),
                coreTop: Color(red: 0.08, green: 0.34, blue: 0.30).opacity(0.86),
                coreMid: Color(red: 0.05, green: 0.18, blue: 0.22).opacity(0.92),
                coreEdge: Color(red: 0.03, green: 0.10, blue: 0.14).opacity(0.96)
            )
        case .connecting, .pairing:
            return OrbPalette(
                primary: Color(red: 0.36, green: 0.78, blue: 1.0),
                secondary: Color(red: 0.56, green: 0.48, blue: 1.0),
                accent: Color(red: 0.26, green: 0.94, blue: 0.88),
                coreTop: Color(red: 0.12, green: 0.24, blue: 0.42).opacity(0.86),
                coreMid: Color(red: 0.07, green: 0.12, blue: 0.24).opacity(0.92),
                coreEdge: Color(red: 0.04, green: 0.07, blue: 0.15).opacity(0.96)
            )
        case .reconnecting:
            return OrbPalette(
                primary: Color(red: 1.0, green: 0.76, blue: 0.28),
                secondary: Color(red: 0.22, green: 0.84, blue: 0.92),
                accent: Color(red: 1.0, green: 0.88, blue: 0.54),
                coreTop: Color(red: 0.30, green: 0.22, blue: 0.12).opacity(0.86),
                coreMid: Color(red: 0.16, green: 0.12, blue: 0.10).opacity(0.92),
                coreEdge: Color(red: 0.09, green: 0.07, blue: 0.08).opacity(0.96)
            )
        case .error:
            return OrbPalette(
                primary: Color(red: 1.0, green: 0.42, blue: 0.42),
                secondary: Color(red: 1.0, green: 0.62, blue: 0.32),
                accent: Color(red: 1.0, green: 0.52, blue: 0.62),
                coreTop: Color(red: 0.30, green: 0.11, blue: 0.14).opacity(0.88),
                coreMid: Color(red: 0.16, green: 0.07, blue: 0.10).opacity(0.94),
                coreEdge: Color(red: 0.09, green: 0.04, blue: 0.06).opacity(0.96)
            )
        case .unpaired, .disconnected, .disconnecting:
            return OrbPalette(
                primary: Color(red: 0.66, green: 0.80, blue: 0.98),
                secondary: Color(red: 0.48, green: 0.60, blue: 0.86),
                accent: Color(red: 0.82, green: 0.90, blue: 1.0),
                coreTop: Color(red: 0.18, green: 0.22, blue: 0.30).opacity(0.84),
                coreMid: Color(red: 0.10, green: 0.13, blue: 0.19).opacity(0.90),
                coreEdge: Color(red: 0.06, green: 0.08, blue: 0.12).opacity(0.95)
            )
        }
    }
}
