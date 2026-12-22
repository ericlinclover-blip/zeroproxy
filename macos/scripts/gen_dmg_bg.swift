import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("usage: swift gen_dmg_bg.swift <output.png>\n", stderr)
    exit(1)
}

let outPath = URL(fileURLWithPath: CommandLine.arguments[1])
let width = 1200   // 600pt @2x Retina
let height = 760   // 380pt @2x Retina
let w = CGFloat(width)
let h = CGFloat(height)

let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(
    data: nil,
    width: width,
    height: height,
    bitsPerComponent: 8,
    bytesPerRow: 0,
    space: cs,
    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
)!

ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)
ctx.interpolationQuality = .high

// 1. ZeroProxy Design System v5 smoked sapphire-obsidian base
let bgGrad = CGGradient(
    colorsSpace: cs,
    colors: [
        CGColor(red: 0.035, green: 0.043, blue: 0.075, alpha: 1.0),
        CGColor(red: 0.047, green: 0.067, blue: 0.125, alpha: 1.0),
        CGColor(red: 0.027, green: 0.035, blue: 0.063, alpha: 1.0),
    ] as CFArray,
    locations: [0.0, 0.52, 1.0]
)!
ctx.drawLinearGradient(bgGrad, start: CGPoint(x: 0, y: h), end: CGPoint(x: w, y: 0), options: [])

// 2. Ambient Mesh Pools (--mesh-a cobalt, --mesh-b indigo, --mesh-c teal)
let pools: [(CGPoint, CGFloat, CGColor)] = [
    (CGPoint(x: w * 0.24, y: h * 0.78), w * 0.45, CGColor(red: 0.039, green: 0.518, blue: 1.000, alpha: 0.24)),
    (CGPoint(x: w * 0.78, y: h * 0.72), w * 0.42, CGColor(red: 0.388, green: 0.400, blue: 0.945, alpha: 0.20)),
    (CGPoint(x: w * 0.52, y: h * 0.18), w * 0.44, CGColor(red: 0.176, green: 0.831, blue: 0.749, alpha: 0.18)),
]
for (center, radius, color) in pools {
    let g = CGGradient(
        colorsSpace: cs,
        colors: [color, CGColor(red: 0, green: 0, blue: 0, alpha: 0)] as CFArray,
        locations: [0.0, 1.0]
    )!
    ctx.drawRadialGradient(g, startCenter: center, startRadius: 0, endCenter: center, endRadius: radius, options: [])
}

// 3. Architectural 48px (24pt @2x) micro-grid
ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.035))
ctx.setLineWidth(1.0)
let step: CGFloat = 48
var x: CGFloat = 0
while x <= w {
    ctx.move(to: CGPoint(x: x, y: 0))
    ctx.addLine(to: CGPoint(x: x, y: h))
    x += step
}
var y: CGFloat = 0
while y <= h {
    ctx.move(to: CGPoint(x: 0, y: y))
    ctx.addLine(to: CGPoint(x: w, y: y))
    y += step
}
ctx.strokePath()

// 4. Subtle frosted glass pedestals behind Left (ZeroProxy.app) and Right (Applications) drop zones
func drawPedestal(center: CGPoint) {
    let r: CGFloat = 152
    let rect = CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)
    let path = CGPath(roundedRect: rect, cornerWidth: 52, cornerHeight: 52, transform: nil)
    ctx.saveGState()
    ctx.addPath(path)
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.045))
    ctx.fillPath()
    ctx.addPath(path)
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.12))
    ctx.setLineWidth(2.0)
    ctx.strokePath()
    ctx.restoreGState()
}

// Finder icon coordinates are (168, 195) and (432, 195) in top-down 600x380 pt -> bottom-up 1200x760 px:
let iconCenterY = h - 195 * 2
drawPedestal(center: CGPoint(x: 168 * 2, y: iconCenterY))
drawPedestal(center: CGPoint(x: 432 * 2, y: iconCenterY))

// 5. Sleek luminous optical transfer arrow in the center
let arrowY = iconCenterY
let arrowLeft = w * 0.445
let arrowRight = w * 0.555
ctx.saveGState()
let arrowGrad = CGGradient(
    colorsSpace: cs,
    colors: [
        CGColor(red: 0.039, green: 0.518, blue: 1.000, alpha: 0.35),
        CGColor(red: 0.220, green: 0.741, blue: 0.973, alpha: 0.92),
        CGColor(red: 0.176, green: 0.831, blue: 0.749, alpha: 0.95),
    ] as CFArray,
    locations: [0.0, 0.55, 1.0]
)!
let shaft = CGMutablePath()
shaft.move(to: CGPoint(x: arrowLeft, y: arrowY))
shaft.addLine(to: CGPoint(x: arrowRight, y: arrowY))
shaft.move(to: CGPoint(x: arrowRight - 26, y: arrowY + 24))
shaft.addLine(to: CGPoint(x: arrowRight, y: arrowY))
shaft.addLine(to: CGPoint(x: arrowRight - 26, y: arrowY - 24))
ctx.setLineWidth(6.0)
ctx.setLineCap(.round)
ctx.setLineJoin(.round)
ctx.addPath(shaft)
ctx.replacePathWithStrokedPath()
ctx.clip()
ctx.drawLinearGradient(arrowGrad, start: CGPoint(x: arrowLeft, y: arrowY), end: CGPoint(x: arrowRight, y: arrowY), options: [])
ctx.restoreGState()

// 6. Crisp typography header & bottom drag hint using NSGraphicsContext
let nsImg = NSImage(cgImage: ctx.makeImage()!, size: NSSize(width: width, height: height))
nsImg.lockFocus()
let titleAttrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 38, weight: .semibold),
    .foregroundColor: NSColor(calibratedRed: 0.97, green: 0.98, blue: 1.0, alpha: 0.95),
]
let title = "ZeroProxy for Mac" as NSString
let tSize = title.size(withAttributes: titleAttrs)
title.draw(at: NSPoint(x: (w - tSize.width) / 2, y: h - 108), withAttributes: titleAttrs)

let subAttrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 22, weight: .regular),
    .foregroundColor: NSColor(calibratedRed: 0.68, green: 0.74, blue: 0.84, alpha: 0.85),
]
let sub = "拖入「应用程序」即可安装 · Drag to Applications to Install" as NSString
let sSize = sub.size(withAttributes: subAttrs)
sub.draw(at: NSPoint(x: (w - sSize.width) / 2, y: 74), withAttributes: subAttrs)
nsImg.unlockFocus()

guard let tiff = nsImg.tiffRepresentation,
      let rep = NSBitmapImageRep(data: tiff),
      let png = rep.representation(using: .png, properties: [:]) else {
    fputs("Failed to encode DMG background PNG\n", stderr)
    exit(1)
}
try png.write(to: outPath, options: .atomic)
