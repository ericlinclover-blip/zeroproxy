import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("usage: swift gen_icon.swift <output.iconset>\n", stderr)
    exit(1)
}

let outDir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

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

    // 1. Apple macOS squircle background inset (approx 10% margin)
    let inset = size * 0.095
    let rect = CGRect(x: inset, y: inset, width: size - inset * 2, height: size - inset * 2)
    let cornerR = rect.width * 0.228
    let squircle = CGPath(roundedRect: rect, cornerWidth: cornerR, cornerHeight: cornerR, transform: nil)

    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()

    // Deep obsidian-sapphire vertical gradient
    let bgGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.04, green: 0.07, blue: 0.13, alpha: 1.0),
            CGColor(red: 0.06, green: 0.13, blue: 0.20, alpha: 1.0),
            CGColor(red: 0.03, green: 0.09, blue: 0.13, alpha: 1.0),
        ] as CFArray,
        locations: [0.0, 0.55, 1.0]
    )!
    ctx.drawLinearGradient(
        bgGrad,
        start: CGPoint(x: size * 0.5, y: rect.maxY),
        end: CGPoint(x: size * 0.5, y: rect.minY),
        options: []
    )

    // Ambient emerald-cyan aurora bloom
    let center = CGPoint(x: size * 0.5, y: size * 0.5)
    let bloomGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.16, green: 0.92, blue: 0.72, alpha: 0.55),
            CGColor(red: 0.14, green: 0.68, blue: 0.96, alpha: 0.25),
            CGColor(red: 0.10, green: 0.30, blue: 0.50, alpha: 0.0),
        ] as CFArray,
        locations: [0.0, 0.48, 1.0]
    )!
    ctx.drawRadialGradient(
        bloomGrad,
        startCenter: CGPoint(x: size * 0.5, y: size * 0.46),
        startRadius: 0,
        endCenter: CGPoint(x: size * 0.5, y: size * 0.5),
        endRadius: rect.width * 0.52,
        options: []
    )

    // 2. Central Liquid Glass Orb
    let orbR = rect.width * 0.32
    let orbRect = CGRect(x: center.x - orbR, y: center.y - orbR, width: orbR * 2, height: orbR * 2)
    ctx.saveGState()
    ctx.addEllipse(in: orbRect)
    ctx.clip()

    let orbGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 0.24, green: 0.96, blue: 0.78, alpha: 0.92),
            CGColor(red: 0.11, green: 0.56, blue: 0.78, alpha: 0.88),
            CGColor(red: 0.05, green: 0.18, blue: 0.28, alpha: 0.96),
        ] as CFArray,
        locations: [0.0, 0.52, 1.0]
    )!
    ctx.drawRadialGradient(
        orbGrad,
        startCenter: CGPoint(x: center.x - orbR * 0.25, y: center.y + orbR * 0.32),
        startRadius: orbR * 0.06,
        endCenter: center,
        endRadius: orbR * 1.15,
        options: []
    )

    // Upper specular glass crescent
    let sheenRect = CGRect(
        x: center.x - orbR * 0.70,
        y: center.y + orbR * 0.14,
        width: orbR * 1.40,
        height: orbR * 0.74
    )
    let sheenGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            CGColor(red: 1.0, green: 1.0, blue: 1.0, alpha: 0.55),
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

    // Crisp Fresnel rim around orb
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.65))
    ctx.setLineWidth(max(1.0, size * 0.012))
    ctx.strokeEllipse(in: orbRect)

    // 3. Minimal optical power emblem inside the orb
    let glyphR = orbR * 0.42
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.96))
    ctx.setLineWidth(max(1.4, size * 0.030))
    ctx.setLineCap(.round)
    let arcPath = CGMutablePath()
    arcPath.addArc(
        center: center,
        radius: glyphR,
        startAngle: .pi * 0.32,
        endAngle: .pi * 0.68,
        clockwise: true
    )
    ctx.addPath(arcPath)
    ctx.strokePath()

    ctx.move(to: CGPoint(x: center.x, y: center.y + glyphR * 0.18))
    ctx.addLine(to: CGPoint(x: center.x, y: center.y + glyphR * 1.08))
    ctx.strokePath()

    ctx.restoreGState()

    // Subtle glass squircle outer rim
    ctx.addPath(squircle)
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.24))
    ctx.setLineWidth(max(1.0, size * 0.008))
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
