// Local QR encoder for the phone URL. No pairing secrets or network calls.
import CoreImage
import CoreImage.CIFilterBuiltins
import Foundation

let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count < 270, let value = String(data: input, encoding: .utf8),
      let url = URLComponents(string: value), url.scheme == "https",
      let host = url.host, host.hasSuffix(".ts.net"), let port = url.port, [9443, 10000].contains(port),
      value == "https://\(host):\(port)/" else { exit(1) }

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
