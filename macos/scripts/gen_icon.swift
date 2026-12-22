import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("usage: swift gen_icon.swift <output.iconset>\n", stderr)
    exit(1)
}

let outDir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

/// Programmatic macOS Tahoe Liquid Glass AppIcon matching ZeroProxy Design System v5
/// (deep sapphire-obsidian squircle + cobalt-to-indigo gradient lens + emerald refraction caustic + Z emblem).
func renderIcon(px: Int) -> Data {
    let size = CGFloat(px)
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let ctx = CGContext(
        data: nil,
        width: px,
        height: px,
        bitsPerComponent: 8,
        bytesPerRow: 0,
        space: colorSpace,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    )!

    ctx.setAllowsAntialiasing(true)
    ctx.setShouldAntialias(true)
    ctx.interpolationQuality = .high

    // 1. Apple macOS squircle inset
    let inset = size * 0.095
    let rect = CGRect(x: inset, y: inset, width: size - inset * 2, height: size - inset * 2)
    let cornerR = rect.width * 0.228
    let squircle = CGPath(roundedRect: rect, cornerWidth: cornerR, cornerHeight: cornerR, transform: nil)
    let center = CGPoint(x: size * 0.5, y: size * 0.5)

    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()

    // Signature ZeroProxy Design System v5 gradient (#007aff -> #5856d6 over deep obsidian)
    let bgGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.047, green: 0.071, blue: 0.133, alpha: 1.0), // #0c1222
            CGColor(red: 0.051, green: 0.118, blue: 0.267, alpha: 1.0), // deep cobalt
            CGColor(red: 0.035, green: 0.055, blue: 0.114, alpha: 1.0), // #090e1d
        ] as CFArray,
        locations: [0.0, 0.52, 1.0]
    )!
    ctx.drawLinearGradient(
        bgGrad,
        start: CGPoint(x: rect.minX, y: rect.maxY),
        end: CGPoint(x: rect.maxX, y: rect.minY),
        options: []
    )

    // Upper-left Electric Cobalt ambient bloom (#0a84ff)
    let topBloom = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.039, green: 0.518, blue: 1.000, alpha: 0.65),
            CGColor(red: 0.345, green: 0.337, blue: 0.839, alpha: 0.28),
            CGColor(red: 0.04, green: 0.12, blue: 0.28, alpha: 0.0),
        ] as CFArray,
        locations: [0.0, 0.50, 1.0]
    )!
    ctx.drawRadialGradient(
        topBloom,
        startCenter: CGPoint(x: rect.minX + rect.width * 0.26, y: rect.maxY - rect.height * 0.22),
        startRadius: 0,
        endCenter: center,
        endRadius: rect.width * 0.68,
        options: []
    )

    // Lower-right Emerald/Teal refraction bloom (#2dd4bf)
    let botBloom = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.176, green: 0.831, blue: 0.749, alpha: 0.52),
            CGColor(red: 0.086, green: 0.639, blue: 0.290, alpha: 0.18),
            CGColor(red: 0.04, green: 0.12, blue: 0.18, alpha: 0.0),
        ] as CFArray,
        locations: [0.0, 0.55, 1.0]
    )!
    ctx.drawRadialGradient(
        botBloom,
        startCenter: CGPoint(x: rect.maxX - rect.width * 0.24, y: rect.minY + rect.height * 0.22),
        startRadius: 0,
        endCenter: CGPoint(x: rect.maxX - rect.width * 0.24, y: rect.minY + rect.height * 0.22),
        endRadius: rect.width * 0.52,
        options: []
    )

    // 2. Sculpted Liquid Glass central lens
    let orbR = rect.width * 0.34
    let orbRect = CGRect(x: center.x - orbR, y: center.y - orbR, width: orbR * 2, height: orbR * 2)
    ctx.saveGState()
    ctx.addEllipse(in: orbRect)
    ctx.clip()

    let orbGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.039, green: 0.518, blue: 1.000, alpha: 0.92), // #0a84ff
            CGColor(red: 0.345, green: 0.337, blue: 0.839, alpha: 0.88), // #5856d6
            CGColor(red: 0.082, green: 0.486, blue: 0.580, alpha: 0.94), // teal depth
        ] as CFArray,
        locations: [0.0, 0.54, 1.0]
    )!
    ctx.drawLinearGradient(
        orbGrad,
        start: CGPoint(x: orbRect.minX, y: orbRect.maxY),
        end: CGPoint(x: orbRect.maxX, y: orbRect.minY),
        options: []
    )

    // Upper curved specular glass meniscus reflection
    let sheenRect = CGRect(
        x: center.x - orbR * 0.72,
        y: center.y + orbR * 0.14,
        width: orbR * 1.44,
        height: orbR * 0.78
    )
    let sheenGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 1.0, green: 1.0, blue: 1.0, alpha: 0.62),
            CGColor(red: 1.0, green: 1.0, blue: 1.0, alpha: 0.0),
        ] as CFArray,
        locations: [0.0, 1.0]
    )!
    ctx.saveGState()
    ctx.addEllipse(in: sheenRect)
    ctx.clip()
    ctx.drawLinearGradient(
        sheenGrad,
        start: CGPoint(x: center.x, y: sheenRect.maxY),
        end: CGPoint(x: center.x, y: sheenRect.minY),
        options: []
    )
    ctx.restoreGState()
    ctx.restoreGState()

    // Crisp Fresnel glass rim around the lens
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.72))
    ctx.setLineWidth(max(1.0, size * 0.014))
    ctx.strokeEllipse(in: orbRect)

    // 3. Geometric ZeroProxy "Z" monogram centered cleanly inside the glass lens
    let zW = orbR * 0.76
    let zH = orbR * 0.82
    let zPath = CGMutablePath()
    zPath.move(to: CGPoint(x: center.x - zW * 0.5, y: center.y + zH * 0.44))
    zPath.addLine(to: CGPoint(x: center.x + zW * 0.5, y: center.y + zH * 0.44))
    zPath.addLine(to: CGPoint(x: center.x - zW * 0.5, y: center.y - zH * 0.44))
    zPath.addLine(to: CGPoint(x: center.x + zW * 0.5, y: center.y - zH * 0.44))

    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.98))
    ctx.setLineWidth(max(1.8, size * 0.044))
    ctx.setLineCap(.round)
    ctx.setLineJoin(.round)
    ctx.addPath(zPath)
    ctx.strokePath()

    ctx.restoreGState()

    // Subtle glass squircle outer rim
    ctx.addPath(squircle)
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.28))
    ctx.setLineWidth(max(1.0, size * 0.009))
    ctx.strokePath()

    let image = ctx.makeImage()!
    let rep = NSBitmapImageRep(cgImage: image)
    return rep.representation(using: .png, properties: [:])!
}

let specs: [(String, Int)] = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]

for (name, px) in specs {
    let data = renderIcon(px: px)
    try data.write(to: outDir.appendingPathComponent(name), options: .atomic)
}
