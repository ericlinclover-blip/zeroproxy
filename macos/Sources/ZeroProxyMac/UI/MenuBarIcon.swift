import AppKit
import CoreGraphics

/// Bespoke macOS Menu Bar template icon matching ZeroProxy's architectural `Z` monogram.
/// Uses `isTemplate = true` so macOS natively adapts contrast across Light/Dark menu bars and wallpapers.
enum MenuBarIcon {
    static func image(for phase: ConnectionPhase) -> NSImage {
        let ptSize = NSSize(width: 18, height: 18)
        let img = NSImage(size: ptSize, flipped: false) { rect in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            ctx.setAllowsAntialiasing(true)
            ctx.setShouldAntialias(true)

            let inset: CGFloat = 1.6
            let badgeRect = rect.insetBy(dx: inset, dy: inset)
            let cornerR: CGFloat = 4.2
            let badgePath = CGPath(roundedRect: badgeRect, cornerWidth: cornerR, cornerHeight: cornerR, transform: nil)

            let zW = badgeRect.width * 0.50
            let zH = badgeRect.height * 0.50
            let cx = badgeRect.midX
            let cy = badgeRect.midY
            let zPath = CGMutablePath()
            zPath.move(to: CGPoint(x: cx - zW * 0.5, y: cy + zH * 0.46))
            zPath.addLine(to: CGPoint(x: cx + zW * 0.5, y: cy + zH * 0.46))
            zPath.addLine(to: CGPoint(x: cx - zW * 0.5, y: cy - zH * 0.46))
            zPath.addLine(to: CGPoint(x: cx + zW * 0.5, y: cy - zH * 0.46))

            switch phase {
            case .connected:
                // Solid high-contrast Z badge with laser-cut negative Z monogram + live corner jewel
                ctx.saveGState()
                ctx.addPath(badgePath)
                ctx.setFillColor(NSColor.labelColor.cgColor)
                ctx.fillPath()

                ctx.setBlendMode(.clear)
                ctx.setStrokeColor(NSColor.black.cgColor)
                ctx.setLineWidth(1.9)
                ctx.setLineCap(.round)
                ctx.setLineJoin(.round)
                ctx.addPath(zPath)
                ctx.strokePath()
                ctx.restoreGState()

                // Tiny external status dot at top-right corner
                let dotR: CGFloat = 2.0
                let dotRect = CGRect(x: rect.maxX - dotR * 2 - 0.3, y: rect.maxY - dotR * 2 - 0.3, width: dotR * 2, height: dotR * 2)
                ctx.setFillColor(NSColor.labelColor.cgColor)
                ctx.fillEllipse(in: dotRect)

            case .connecting, .pairing, .reconnecting:
                // Dashed orbital frame + bold Z monogram indicating active handshake
                ctx.saveGState()
                ctx.addPath(badgePath)
                ctx.setStrokeColor(NSColor.labelColor.cgColor)
                ctx.setLineWidth(1.35)
                ctx.setLineDash(phase: 0, lengths: [3.2, 2.0])
                ctx.strokePath()
                ctx.restoreGState()

                ctx.setStrokeColor(NSColor.labelColor.cgColor)
                ctx.setLineWidth(1.65)
                ctx.setLineCap(.round)
                ctx.setLineJoin(.round)
                ctx.addPath(zPath)
                ctx.strokePath()

            default:
                // Minimal whisper-quiet architectural outline Z badge
                ctx.addPath(badgePath)
                ctx.setStrokeColor(NSColor.labelColor.cgColor)
                ctx.setLineWidth(1.35)
                ctx.strokePath()

                ctx.setStrokeColor(NSColor.labelColor.cgColor)
                ctx.setLineWidth(1.55)
                ctx.setLineCap(.round)
                ctx.setLineJoin(.round)
                ctx.addPath(zPath)
                ctx.strokePath()
            }

            return true
        }
        img.isTemplate = true
        return img
    }
}
