// Native PDF page rendering via PDFKit: safely reads a local regular PDF file into memory,
// renders up to `maxPages` pages into white-backed RGB bitmaps, and encodes each as a PNG
// data URL.
//
// Excluded from coverage as a real-host seam: it calls open(2), fstat(2), read(2), PDFKit,
// and AppKit bitmap rendering. PageAppLiveTests proves real PDF rendering, page capping, and
// filesystem error handling.
import AppKit
import Darwin
import Foundation
import PDFKit
import PageAppCore

/// Renders pages of a local PDF file to base64-encoded PNG data URLs.
enum PdfRenderer {
  /// Maximum PDF file size accepted, 25,000,000 bytes.
  static let maxPDFBytes = 25_000_000
  /// Maximum scale factor so tiny pages do not explode into huge bitmaps.
  private static let maxScale = 2.0
  /// Chunk size for reading file bytes from the pinned descriptor.
  private static let readChunkBytes = 65_536

  /// Why a PDF could not be read or rendered.
  struct Failure: Error, CustomStringConvertible, Sendable {
    let description: String
  }

  /// Read the regular PDF file at `path` and render up to `maxPages` pages scaled to at most
  /// `maxWidth` pixels wide.
  static func render(
    path: String, maxPages: Int, maxWidth: Int
  ) -> Result<PdfRenderResult, Failure> {
    let fileData: Data
    switch readRegularFile(at: path) {
    case .failure(let error):
      return .failure(error)
    case .success(let data):
      fileData = data
    }

    guard let document = PDFDocument(data: fileData) else {
      return .failure(Failure(description: "could not parse PDF document at \(path)"))
    }
    guard !document.isLocked else {
      return .failure(Failure(description: "PDF document at \(path) is password-protected"))
    }
    let pageCount = document.pageCount
    guard pageCount > 0 else {
      return .failure(Failure(description: "PDF document at \(path) has no pages"))
    }

    let count = min(pageCount, maxPages)
    var rendered: [RenderedPdfPage] = []
    rendered.reserveCapacity(count)
    for index in 0..<count {
      guard let page = document.page(at: index) else {
        return .failure(Failure(description: "could not load page \(index + 1) of \(path)"))
      }
      switch renderPage(page, pageNumber: index + 1, maxWidth: maxWidth) {
      case .failure(let error):
        return .failure(error)
      case .success(let image):
        rendered.append(image)
      }
    }
    return .success(
      PdfRenderResult(pageCount: pageCount, renderedPages: rendered.count, pages: rendered))
  }

  /// Open `path` without blocking on FIFOs or acquiring a controlling terminal, verify it is a
  /// regular file within `maxPDFBytes`, and read its bytes once.
  private static func readRegularFile(at path: String) -> Result<Data, Failure> {
    let descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_NOCTTY | O_CLOEXEC)
    guard descriptor >= 0 else {
      return .failure(Failure(description: "could not open PDF at \(path)"))
    }
    defer { close(descriptor) }

    var status = stat()
    guard fstat(descriptor, &status) == 0 else {
      return .failure(Failure(description: "could not inspect PDF at \(path)"))
    }
    guard (status.st_mode & S_IFMT) == S_IFREG else {
      return .failure(Failure(description: "\(path) is not a regular file"))
    }
    guard status.st_size >= 0, status.st_size <= Int64(maxPDFBytes) else {
      return .failure(Failure(description: "PDF exceeds the \(maxPDFBytes)-byte limit"))
    }

    var data = Data()
    data.reserveCapacity(Int(status.st_size))
    var buffer = [UInt8](repeating: 0, count: readChunkBytes)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count == 0 { break }
      if count < 0 {
        if errno == EINTR { continue }
        return .failure(Failure(description: "could not read PDF at \(path)"))
      }
      if data.count + count > maxPDFBytes {
        return .failure(Failure(description: "PDF exceeds the \(maxPDFBytes)-byte limit"))
      }
      data.append(buffer, count: count)
    }
    return .success(data)
  }

  /// Bounded pixel dimensions and scale factor for one rendered PDF page.
  private struct ScaledSize {
    let width: Int
    let height: Int
    let scale: Double
  }

  /// Compute the bounded pixel dimensions and scale factor for one PDF page.
  private static func scaledPixelSize(
    for bounds: CGRect, pageNumber: Int, maxWidth: Int
  ) -> Result<ScaledSize, Failure> {
    let maxPixelEdge = 4096.0
    let maxPixelArea = 16_777_216.0
    let pageW = Double(bounds.width)
    let pageH = Double(bounds.height)
    guard pageW.isFinite, pageH.isFinite, pageW > 0, pageH > 0, maxWidth > 0 else {
      return .failure(
        Failure(description: "invalid PDF page dimensions on page \(pageNumber)"))
    }
    let cappedWidth = min(Double(maxWidth), maxPixelEdge)
    var scale = min(cappedWidth / pageW, maxScale)
    scale = min(scale, maxPixelEdge / pageH)
    let area = (pageW * scale) * (pageH * scale)
    if !area.isFinite || area > maxPixelArea {
      scale *= sqrt(maxPixelArea / area)
    }
    let scaledW = round(pageW * scale)
    let scaledH = round(pageH * scale)
    guard scaledW.isFinite, scaledH.isFinite else {
      return .failure(
        Failure(description: "invalid scaled PDF dimensions on page \(pageNumber)"))
    }
    let pixelW = Int(min(max(scaledW, 1.0), maxPixelEdge))
    let pixelH = Int(min(max(scaledH, 1.0), maxPixelEdge))
    return .success(ScaledSize(width: pixelW, height: pixelH, scale: scale))
  }

  /// Render one `PDFPage` into a white-backed RGBA `NSBitmapImageRep` and encode it as a PNG
  /// data URL.
  private static func renderPage(
    _ page: PDFPage, pageNumber: Int, maxWidth: Int
  ) -> Result<RenderedPdfPage, Failure> {
    let bounds = page.bounds(for: .mediaBox)
    let pixelW: Int
    let pixelH: Int
    let scale: Double
    switch scaledPixelSize(for: bounds, pageNumber: pageNumber, maxWidth: maxWidth) {
    case .failure(let error):
      return .failure(error)
    case .success(let sized):
      pixelW = sized.width
      pixelH = sized.height
      scale = sized.scale
    }

    guard
      let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: pixelW,
        pixelsHigh: pixelH,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
      ),
      let context = NSGraphicsContext(bitmapImageRep: rep)
    else {
      return .failure(
        Failure(description: "could not allocate bitmap for PDF page \(pageNumber)"))
    }

    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = context
    defer { NSGraphicsContext.restoreGraphicsState() }

    let cgContext = context.cgContext
    cgContext.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    cgContext.fill(CGRect(x: 0, y: 0, width: pixelW, height: pixelH))
    cgContext.scaleBy(x: scale, y: scale)
    cgContext.translateBy(x: -bounds.origin.x, y: -bounds.origin.y)
    page.draw(with: .mediaBox, to: cgContext)
    context.flushGraphics()

    guard let pngData = rep.representation(using: .png, properties: [:]) else {
      return .failure(Failure(description: "could not encode PNG for PDF page \(pageNumber)"))
    }
    let dataURL = "data:image/png;base64,\(pngData.base64EncodedString())"
    return .success(
      RenderedPdfPage(page: pageNumber, width: pixelW, height: pixelH, dataURL: dataURL))
  }
}
