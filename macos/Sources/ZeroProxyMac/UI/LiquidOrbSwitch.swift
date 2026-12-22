import SwiftUI

/// Flagship Liquid Glass optical orb switch (Design System v5):
/// - Dual-theme crystal optics (frosted ceramic-pearl lens in Light Mode, smoked sapphire-obsidian in Dark Mode)
/// - 60-tick precision chronometer vernier bezel with orbital comet illumination
/// - Cursor-tracked 3D perspective micro-tilt (±5.5°) & live specular meniscus glint
/// - Dual-ring photonic shockwave on lock-in & speed-reactive harmonic aurora breathing
struct LiquidOrbSwitch: View {
    let phase: ConnectionPhase
    let palette: ZPPalette
    let lang: ZPLang
    let activityLevel: Double
    let latencyMs: Int?
    let rippleGeneration: Int
    let action: () -> Void

    @State private var isHovering = false
    @State private var isPressed = false
    @State private var hoverPoint = CGPoint(x: 0.5, y: 0.28)
    @State private var rippleStart: Date?

    private let canvasSize: CGFloat = 232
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

                centerEmblem(time: t)
            }
            .frame(width: canvasSize, height: canvasSize)
            .rotation3DEffect(
                .degrees(isHovering ? Double((hoverPoint.y - 0.5) * -11.0) : 0),
                axis: (x: 1, y: 0, z: 0),
                perspective: 0.55
            )
            .rotation3DEffect(
                .degrees(isHovering ? Double((hoverPoint.x - 0.5) * 11.0) : 0),
                axis: (x: 0, y: 1, z: 0),
                perspective: 0.55
            )
            .contentShape(Circle().inset(by: (canvasSize - orbDiameter) / 2 - 12))
            .scaleEffect(isPressed ? 0.94 : (isHovering ? 1.032 : 1.0))
            .animation(.spring(response: 0.30, dampingFraction: 0.66), value: isPressed)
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
                        if hypot(dx, dy) <= orbDiameter * 0.64 {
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
        let s = ZPStrings(lang: lang)
        return s.headline(phase)
    }

    // MARK: - Optical Canvas Rendering

    private func drawOpticalField(context: inout GraphicsContext, size: CGSize, time t: TimeInterval, now: Date) {
        let center = CGPoint(x: size.width / 2, y: size.height / 2)
        let radius = orbDiameter / 2
        let spec = orbSpec(phase: phase, dark: palette.isDark)

        let energy: Double = {
            switch phase {
            case .connected: return 0.58 + activityLevel * 0.42
            case .connecting, .pairing, .reconnecting: return 0.90
            case .disconnecting: return 0.35
            case .error: return 0.48
            case .unpaired, .disconnected: return isHovering ? 0.34 : 0.20
            }
        }()

        let breathe = sin(t * (phase.isBusy ? 3.8 : (phase == .connected ? 1.8 : 0.95))) * 0.5 + 0.5

        // 1. Dual staggered photonic lock-in shockwaves
        if let start = rippleStart {
            let elapsed = now.timeIntervalSince(start)
            for idx in 0 ..< 2 {
                let local = elapsed - Double(idx) * 0.16
                if local >= 0 && local < 1.35 {
                    let p = local / 1.35
                    let eased = 1.0 - pow(1.0 - p, 3.0)
                    let waveR = radius + 8 + CGFloat(eased) * 44
                    let alpha = (1.0 - p) * (idx == 0 ? 0.64 : 0.36)
                    let rect = CGRect(x: center.x - waveR, y: center.y - waveR, width: waveR * 2, height: waveR * 2)
                    context.stroke(
                        Path(ellipseIn: rect),
                        with: .color((idx == 0 ? spec.primary : spec.secondary).opacity(alpha)),
                        lineWidth: max(0.8, (idx == 0 ? 2.8 : 1.6) * (1.0 - p))
                    )
                }
            }
        }

        // 2. Ambient diffused aurora bloom behind lens
        let haloR = radius * (1.42 + CGFloat(breathe * 0.09 * energy) + (isHovering ? 0.05 : 0))
        let haloRect = CGRect(x: center.x - haloR, y: center.y - haloR, width: haloR * 2, height: haloR * 2)
        let haloMul: Double = palette.isDark ? 1.0 : 0.78
        context.fill(
            Path(ellipseIn: haloRect),
            with: .radialGradient(
                Gradient(stops: [
                    .init(color: spec.primary.opacity(0.34 * energy * haloMul), location: 0.24),
                    .init(color: spec.secondary.opacity(0.18 * energy * haloMul), location: 0.62),
                    .init(color: .clear, location: 1.0),
                ]),
                center: center,
                startRadius: radius * 0.28,
                endRadius: haloR
            )
        )

        // 3. 60-tick precision chronometer vernier bezel
        let tickCount = 60
        let tickInnerBase = radius + 12.0
        let cometAngle = (t * (phase.isBusy ? 2.8 : 0.65)).truncatingRemainder(dividingBy: 2.0 * .pi)
        for i in 0 ..< tickCount {
            let angle = (Double(i) / Double(tickCount)) * 2.0 * .pi - .pi / 2
            let isMajor = i % 5 == 0
            let len: CGFloat = isMajor ? 5.8 : 3.2
            let r0 = tickInnerBase
            let r1 = tickInnerBase + len

            var delta = (angle - cometAngle).truncatingRemainder(dividingBy: 2.0 * .pi)
            if delta < 0 { delta += 2.0 * .pi }
            let cometProx = exp(-delta * (phase.isBusy ? 2.2 : 1.4))

            let baseAlpha: Double = palette.isDark ? (isMajor ? 0.20 : 0.09) : (isMajor ? 0.16 : 0.07)
            let activeBoost: Double = phase.isBusy
                ? cometProx * 0.85
                : (phase.isActive ? (0.28 + cometProx * 0.42 * (0.65 + activityLevel * 0.35)) : (isHovering ? 0.14 : 0.0))

            let tickColor = (phase.isActive || phase.isBusy)
                ? spec.primary.opacity(min(0.95, baseAlpha + activeBoost))
                : palette.ink.opacity(min(0.45, baseAlpha + activeBoost))

            var tick = Path()
            tick.move(to: CGPoint(x: center.x + CGFloat(cos(angle)) * r0, y: center.y + CGFloat(sin(angle)) * r0))
            tick.addLine(to: CGPoint(x: center.x + CGFloat(cos(angle)) * r1, y: center.y + CGFloat(sin(angle)) * r1))
            context.stroke(tick, with: .color(tickColor), lineWidth: isMajor ? 1.25 : 0.85)
        }

        // 4. Inner chromatic refraction ring
        let ringR = radius + 6.5 + CGFloat(breathe * 1.2)
        let ringRect = CGRect(x: center.x - ringR, y: center.y - ringR, width: ringR * 2, height: ringR * 2)
        context.stroke(
            Path(ellipseIn: ringRect),
            with: .conicGradient(
                Gradient(colors: [
                    spec.primary.opacity(phase.isActive ? 0.65 : 0.28),
                    spec.secondary.opacity(phase.isActive ? 0.35 : 0.14),
                    (palette.isDark ? Color.white : palette.accent).opacity(isHovering ? 0.45 : 0.20),
                    spec.primary.opacity(phase.isActive ? 0.65 : 0.28),
                ]),
                center: center,
                angle: .radians(t * (phase.isBusy ? 2.6 : 0.45))
            ),
            lineWidth: phase.isActive ? 1.5 : 1.05
        )

        // 5. Orbital light sweep arc while busy (connecting / pairing / reconnecting)
        if phase.isBusy {
            let arcR = radius + 6.5
            let startAngle = Angle.radians(t * 3.2)
            let endAngle = Angle.radians(t * 3.2 + .pi * 0.72)
            var arcPath = Path()
            arcPath.addArc(center: center, radius: arcR, startAngle: startAngle, endAngle: endAngle, clockwise: false)
            context.stroke(
                arcPath,
                with: .linearGradient(
                    Gradient(colors: [spec.primary.opacity(0.05), spec.primary, Color.white.opacity(0.95)]),
                    startPoint: CGPoint(x: center.x - arcR, y: center.y),
                    endPoint: CGPoint(x: center.x + arcR, y: center.y)
                ),
                style: StrokeStyle(lineWidth: 2.6, lineCap: .round)
            )
        }

        // 6. Sculpted Liquid Glass sphere body
        let sphereRect = CGRect(x: center.x - radius, y: center.y - radius, width: orbDiameter, height: orbDiameter)
        let spherePath = Path(ellipseIn: sphereRect)

        // Grounded sculptural elevation shadow
        context.drawLayer { shadowCtx in
            let shadowColor = palette.isDark
                ? Color.black.opacity(0.55)
                : (phase.isActive ? spec.primary.opacity(0.28) : Color(red: 0.06, green: 0.09, blue: 0.18).opacity(0.18))
            shadowCtx.addFilter(.shadow(color: shadowColor, radius: 18, x: 0, y: 12))
            shadowCtx.fill(spherePath, with: .color(palette.isDark ? Color.black.opacity(0.30) : Color.white.opacity(0.55)))
        }

        context.drawLayer { inner in
            inner.clip(to: spherePath)

            // Dual-theme optical base glass medium
            inner.fill(
                spherePath,
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: spec.coreTop, location: 0.0),
                        .init(color: spec.coreMid, location: 0.56),
                        .init(color: spec.coreEdge, location: 1.0),
                    ]),
                    center: CGPoint(x: center.x - radius * 0.18, y: center.y - radius * 0.24),
                    startRadius: 4,
                    endRadius: radius * 1.18
                )
            )

            // Three phase-modulated internal caustic plasma pools
            for i in 0 ..< 3 {
                let speed = (phase.isBusy ? 1.95 : (phase == .connected ? 0.95 : 0.42)) * (i.isMultiple(of: 2) ? 1.0 : -0.82)
                let angle = t * speed + Double(i) * (2.0 * .pi / 3.0)
                let orbit = radius * (phase == .connected ? 0.36 : 0.28)
                let bx = center.x + cos(angle) * orbit + (hoverPoint.x - 0.5) * 20
                let by = center.y + sin(angle * 1.15) * orbit + (hoverPoint.y - 0.5) * 20
                let br = radius * (0.64 + CGFloat(breathe * 0.08))
                let blobColor = i == 0 ? spec.primary : (i == 1 ? spec.secondary : spec.accent)
                let blobOpacity: Double = {
                    if phase.isActive || phase.isBusy {
                        return (palette.isDark ? 0.44 : 0.34) + activityLevel * 0.20
                    }
                    return palette.isDark ? 0.24 : 0.20
                }()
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

            // Cursor-tracking optical specular glint
            let glintCenter = CGPoint(
                x: center.x + (hoverPoint.x - 0.5) * radius * 0.85,
                y: center.y + (hoverPoint.y - 0.5) * radius * 0.85 - radius * 0.22
            )
            let glintR = radius * 0.72
            inner.fill(
                Path(ellipseIn: CGRect(x: glintCenter.x - glintR, y: glintCenter.y - glintR, width: glintR * 2, height: glintR * 2)),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(isHovering ? (palette.isDark ? 0.34 : 0.65) : (palette.isDark ? 0.22 : 0.48)), location: 0.0),
                        .init(color: Color.white.opacity(0.06), location: 0.45),
                        .init(color: .clear, location: 1.0),
                    ]),
                    center: glintCenter,
                    startRadius: 0,
                    endRadius: glintR
                )
            )

            // Upper curved glass meniscus crescent
            let capRect = CGRect(
                x: center.x - radius * 0.74,
                y: center.y - radius * 0.90,
                width: radius * 1.48,
                height: radius * 0.78
            )
            inner.fill(
                Path(ellipseIn: capRect),
                with: .linearGradient(
                    Gradient(colors: [Color.white.opacity(palette.isDark ? 0.42 : 0.78), Color.white.opacity(0.02)]),
                    startPoint: CGPoint(x: center.x, y: capRect.minY),
                    endPoint: CGPoint(x: center.x, y: capRect.maxY)
                )
            )

            // Bottom internal refraction caustic bounce
            let bounceRect = CGRect(
                x: center.x - radius * 0.62,
                y: center.y + radius * 0.42,
                width: radius * 1.24,
                height: radius * 0.58
            )
            inner.fill(
                Path(ellipseIn: bounceRect),
                with: .radialGradient(
                    Gradient(colors: [spec.primary.opacity(phase.isActive ? 0.58 : 0.26), .clear]),
                    center: CGPoint(x: center.x, y: center.y + radius * 0.78),
                    startRadius: 2,
                    endRadius: radius * 0.65
                )
            )
        }

        // 7. Razor-crisp Fresnel glass bevel rim
        context.stroke(
            spherePath,
            with: .linearGradient(
                Gradient(stops: [
                    .init(color: Color.white.opacity(palette.isDark ? 0.72 : 0.98), location: 0.0),
                    .init(color: spec.primary.opacity(phase.isActive ? 0.58 : 0.28), location: 0.48),
                    .init(color: Color.white.opacity(palette.isDark ? 0.28 : 0.62), location: 1.0),
                ]),
                startPoint: CGPoint(x: center.x - radius * 0.5, y: center.y - radius),
                endPoint: CGPoint(x: center.x + radius * 0.5, y: center.y + radius)
            ),
            lineWidth: 1.4
        )
    }

    // MARK: - Center Emblem

    @ViewBuilder
    private func centerEmblem(time t: TimeInterval) -> some View {
        let spec = orbSpec(phase: phase, dark: palette.isDark)
        let activeGlow = phase.isActive || phase.isBusy
        let useDarkInk = !palette.isDark && !activeGlow

        ZStack {
            Circle()
                .fill(
                    useDarkInk
                        ? Color.white.opacity(0.55)
                        : Color.white.opacity(activeGlow ? 0.14 : 0.07)
                )
                .frame(width: 64, height: 64)
                .overlay(
                    Circle()
                        .strokeBorder(
                            useDarkInk
                                ? palette.border
                                : Color.white.opacity(activeGlow ? 0.38 : 0.18),
                            lineWidth: 0.85
                        )
                )

            Image(systemName: glyphName)
                .font(.system(size: 27, weight: .light))
                .foregroundStyle(
                    useDarkInk
                        ? LinearGradient(colors: [palette.accent, palette.accent2], startPoint: .top, endPoint: .bottom)
                        : LinearGradient(
                            colors: activeGlow
                                ? [Color.white, Color.white.opacity(0.92)]
                                : [Color.white.opacity(0.94), Color.white.opacity(0.68)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                )
                .shadow(color: spec.primary.opacity(activeGlow ? 0.75 : 0.16), radius: activeGlow ? 10 : 4)
                .rotationEffect(.degrees(phase.isBusy ? (t * 68).truncatingRemainder(dividingBy: 360) : 0))
                .animation(.easeInOut(duration: 0.25), value: phase)
        }
        .allowsHitTesting(false)
    }

    private var glyphName: String {
        switch phase {
        case .unpaired: return "link"
        case .pairing, .connecting, .reconnecting: return "sparkle"
        case .disconnecting, .connected, .disconnected, .error: return "power"
        }
    }

    // MARK: - Dual-Theme Optical Palette (matched to ZeroProxy tokens.css)

    private struct OrbSpec {
        let primary: Color
        let secondary: Color
        let accent: Color
        let coreTop: Color
        let coreMid: Color
        let coreEdge: Color
    }

    private func orbSpec(phase p: ConnectionPhase, dark: Bool) -> OrbSpec {
        switch p {
        case .connected:
            if dark {
                return OrbSpec(
                    primary: Color(red: 0.290, green: 0.871, blue: 0.502),  // #4ade80
                    secondary: Color(red: 0.176, green: 0.831, blue: 0.749), // #2dd4bf
                    accent: Color(red: 0.039, green: 0.518, blue: 1.000),    // #0a84ff
                    coreTop: Color(red: 0.06, green: 0.34, blue: 0.28).opacity(0.88),
                    coreMid: Color(red: 0.04, green: 0.17, blue: 0.21).opacity(0.92),
                    coreEdge: Color(red: 0.03, green: 0.09, blue: 0.13).opacity(0.96)
                )
            } else {
                return OrbSpec(
                    primary: Color(red: 0.086, green: 0.639, blue: 0.290),   // #16a34a
                    secondary: Color(red: 0.051, green: 0.580, blue: 0.533), // #0d9488
                    accent: Color(red: 0.000, green: 0.478, blue: 1.000),    // #007aff
                    coreTop: Color(red: 0.18, green: 0.82, blue: 0.60).opacity(0.92),
                    coreMid: Color(red: 0.07, green: 0.62, blue: 0.54).opacity(0.90),
                    coreEdge: Color(red: 0.04, green: 0.36, blue: 0.44).opacity(0.95)
                )
            }
        case .connecting, .pairing:
            if dark {
                return OrbSpec(
                    primary: Color(red: 0.039, green: 0.518, blue: 1.000),   // #0a84ff
                    secondary: Color(red: 0.388, green: 0.400, blue: 0.945), // #6366f1
                    accent: Color(red: 0.220, green: 0.741, blue: 0.973),    // #38bdf8
                    coreTop: Color(red: 0.10, green: 0.24, blue: 0.48).opacity(0.88),
                    coreMid: Color(red: 0.07, green: 0.13, blue: 0.28).opacity(0.92),
                    coreEdge: Color(red: 0.04, green: 0.07, blue: 0.16).opacity(0.96)
                )
            } else {
                return OrbSpec(
                    primary: Color(red: 0.000, green: 0.478, blue: 1.000),   // #007aff
                    secondary: Color(red: 0.345, green: 0.337, blue: 0.839), // #5856d6
                    accent: Color(red: 0.220, green: 0.741, blue: 0.973),    // #38bdf8
                    coreTop: Color(red: 0.26, green: 0.64, blue: 1.00).opacity(0.92),
                    coreMid: Color(red: 0.14, green: 0.44, blue: 0.92).opacity(0.90),
                    coreEdge: Color(red: 0.24, green: 0.24, blue: 0.72).opacity(0.94)
                )
            }
        case .reconnecting:
            return OrbSpec(
                primary: palette.warn,
                secondary: palette.teal,
                accent: Color(red: 1.0, green: 0.86, blue: 0.46),
                coreTop: Color(red: 0.92, green: 0.60, blue: 0.16).opacity(dark ? 0.55 : 0.86),
                coreMid: Color(red: 0.52, green: 0.30, blue: 0.10).opacity(0.90),
                coreEdge: Color(red: 0.24, green: 0.14, blue: 0.08).opacity(0.95)
            )
        case .error:
            return OrbSpec(
                primary: palette.err,
                secondary: palette.warn,
                accent: Color(red: 1.0, green: 0.52, blue: 0.62),
                coreTop: Color(red: 0.86, green: 0.22, blue: 0.32).opacity(dark ? 0.52 : 0.85),
                coreMid: Color(red: 0.46, green: 0.11, blue: 0.18).opacity(0.92),
                coreEdge: Color(red: 0.22, green: 0.06, blue: 0.10).opacity(0.96)
            )
        case .unpaired, .disconnected, .disconnecting:
            if dark {
                return OrbSpec(
                    primary: Color(red: 0.039, green: 0.518, blue: 1.000),   // #0a84ff
                    secondary: Color(red: 0.388, green: 0.400, blue: 0.945), // #6366f1
                    accent: Color(red: 0.220, green: 0.741, blue: 0.973),    // #38bdf8
                    coreTop: Color(red: 0.15, green: 0.18, blue: 0.27).opacity(0.86),
                    coreMid: Color(red: 0.09, green: 0.11, blue: 0.17).opacity(0.92),
                    coreEdge: Color(red: 0.05, green: 0.06, blue: 0.11).opacity(0.96)
                )
            } else {
                // Luminous frosted ceramic-pearl crystal lens for Light Mode!
                return OrbSpec(
                    primary: Color(red: 0.000, green: 0.478, blue: 1.000),   // #007aff
                    secondary: Color(red: 0.345, green: 0.337, blue: 0.839), // #5856d6
                    accent: Color(red: 0.176, green: 0.831, blue: 0.749),    // #2dd4bf
                    coreTop: Color.white.opacity(0.96),
                    coreMid: Color(red: 0.91, green: 0.94, blue: 0.99).opacity(0.90),
                    coreEdge: Color(red: 0.82, green: 0.87, blue: 0.96).opacity(0.92)
                )
            }
        }
    }
}
