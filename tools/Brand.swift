// Regenerate the desktop and browser icons from the repository root on macOS.
// swift tools/Brand.swift
import Foundation
import CoreGraphics
import ImageIO

func render(_ pixels: Int) -> Data {
    let c = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                      bytesPerRow: pixels * 4, space: CGColorSpaceCreateDeviceRGB(),
                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(pixels) / 128
    c.scaleBy(x: scale, y: scale)
    c.translateBy(x: 0, y: 128)
    c.scaleBy(x: 1, y: -1)
    let tile = CGPath(roundedRect: CGRect(x: 4, y: 4, width: 120, height: 120),
                      cornerWidth: 29, cornerHeight: 29, transform: nil)
    c.setFillColor(red: 0.045, green: 0.045, blue: 0.05, alpha: 1)
    c.addPath(tile)
    c.fillPath()
    c.setStrokeColor(gray: 0.25, alpha: 1)
    c.setLineWidth(1)
    c.addPath(tile)
    c.strokePath()
    c.setFillColor(gray: 1, alpha: 1)
    c.fill(CGRect(x: 29, y: 28, width: 17, height: 72))
    let angles: [CGPoint] = [
        .init(x: 79, y: 28), .init(x: 101, y: 28),
        .init(x: 70, y: 64), .init(x: 101, y: 100),
        .init(x: 79, y: 100), .init(x: 48, y: 64)
    ]
    c.addLines(between: angles)
    c.closePath()
    c.fillPath()
    let bytes = NSMutableData()
    let destination = CGImageDestinationCreateWithData(bytes, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, c.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(destination))
    return bytes as Data
}

func little(_ n: Int, _ count: Int) -> Data {
    Data((0..<count).map { UInt8(truncatingIfNeeded: n >> ($0 * 8)) })
}

func build() throws {
    let sizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024]
    let images = Dictionary(uniqueKeysWithValues: sizes.map { ($0, render($0)) })
    try images[128]!.write(to: URL(fileURLWithPath: "brand.png"))
    try images[256]!.write(to: URL(fileURLWithPath: "brand@2x.png"))
    let icons = sizes.filter { $0 <= 256 }
    var directory = Data([0, 0, 1, 0]) + little(icons.count, 2)
    var body = Data()
    for size in icons {
        let png = images[size]!
        let n = UInt8(truncatingIfNeeded: size)
        directory += Data([n, n, 0, 0, 1, 0, 32, 0])
        directory += little(png.count, 4)
        directory += little(6 + 16 * icons.count + body.count, 4)
        body += png
    }
    try (directory + body).write(to: URL(fileURLWithPath: "favicon.ico"))
    let fs = FileManager.default
    let folder = fs.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".iconset")
    try fs.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? fs.removeItem(at: folder) }
    for n in [16, 32, 128, 256, 512] {
        let base = "icon_\(n)x\(n)"
        try images[n]!.write(to: folder.appendingPathComponent(base + ".png"))
        try images[n * 2]!.write(to: folder.appendingPathComponent(base + "@2x.png"))
    }
    let task = Process()
    task.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
    task.arguments = ["-c", "icns", folder.path, "-o", "macos/icon.icns"]
    try task.run()
    task.waitUntilExit()
    precondition(task.terminationStatus == 0)
}
try build()
