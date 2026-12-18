// Render a single bounded page. No path, URL or PDF action is passed to the web view.
import Foundation
import CoreGraphics
import ImageIO

guard CommandLine.arguments.count == 2, let index = Int(CommandLine.arguments[1]), index > 0,
      let source = CGDataProvider(data: FileHandle.standardInput.readDataToEndOfFile() as CFData),
      let document = CGPDFDocument(source), document.isUnlocked,
      index <= document.numberOfPages, let page = document.page(at: index) else { exit(1) }

let box = page.getBoxRect(.cropBox).intersection(page.getBoxRect(.mediaBox))
let quarterTurn = page.rotationAngle % 180 != 0
let width = quarterTurn ? box.height : box.width
let height = quarterTurn ? box.width : box.height
guard width.isFinite, height.isFinite, width > 0, height > 0 else { exit(1) }
let scale = min(1800 / width, 2400 / height)
guard scale.isFinite else { exit(1) }
let pixels = CGRect(x: 0, y: 0, width: max(1, (width * scale).rounded()),
                    height: max(1, (height * scale).rounded()))
guard let context = CGContext(data: nil, width: Int(pixels.width), height: Int(pixels.height),
                              bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { exit(1) }
context.setFillColor(gray: 1, alpha: 1)
context.fill(pixels)
// Quartz fits oversized pages down, but does not upscale small pages. Apply
// the pixel density separately from the page's crop, origin and rotation.
context.scaleBy(x: pixels.width / width, y: pixels.height / height)
let points = CGRect(x: 0, y: 0, width: width, height: height)
context.concatenate(page.getDrawingTransform(.cropBox, rect: points, rotate: 0, preserveAspectRatio: true))
context.drawPDFPage(page)
let output = NSMutableData()
guard let image = context.makeImage(),
      let dest = CGImageDestinationCreateWithData(output, "public.png" as CFString, 1, nil) else { exit(1) }
CGImageDestinationAddImage(dest, image, nil)
guard CGImageDestinationFinalize(dest) else { exit(1) }
FileHandle.standardOutput.write(Data("\(document.numberOfPages)\n".utf8))
FileHandle.standardOutput.write(output as Data)
