// Local QR encoder. Remote Sessions may prefill a one-use code via the fragment.
import CoreImage
import CoreImage.CIFilterBuiltins
import Foundation

let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count < 270, let value = String(data: input, encoding: .utf8),
      let url = URLComponents(string: value), url.scheme == "https",
      let host = url.host, host.hasSuffix(".ts.net"), let port = url.port, [9443, 10000].contains(port),
      value == "https://\(host):\(port)/" + (url.fragment.map { "#" + $0 } ?? "") else { exit(1) }
if let code = url.fragment {
    guard port == 10000, code.utf8.count == 8,
          code.utf8.allSatisfy({ (48...57).contains($0) }) else { exit(1) }
}

let generator = CIFilter.qrCodeGenerator()
generator.message = input
generator.correctionLevel = "M"
guard let qr = generator.outputImage else { exit(1) }
let paper = CIImage(color: .white).cropped(to: qr.extent.insetBy(dx: -4, dy: -4))
let image = qr.composited(over: paper).transformed(by: CGAffineTransform(scaleX: 6, y: 6))
let context = CIContext(options: [.useSoftwareRenderer: true])
guard let png = context.pngRepresentation(of: image, format: .RGBA8,
                                          colorSpace: CGColorSpaceCreateDeviceRGB()) else { exit(1) }
FileHandle.standardOutput.write(png)
