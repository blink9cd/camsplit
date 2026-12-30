import CoreGraphics
import Darwin
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// `render-pdf`: real PDFKit rendering from a programmatically generated PDF, page capping,
// PNG data URL validation, filesystem safety checks (missing, directory, FIFO, non-PDF), and
// async BridgeHandler dispatch.

/// PNG magic signature bytes.
private let pngMagic: [UInt8] = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]

/// Create a valid multi-page PDF at `path` using CoreGraphics.
private func writeSamplePDF(to path: String, pageCount: Int) throws {
  let buffer = NSMutableData()
  var mediaBox = CGRect(x: 0, y: 0, width: 612, height: 792)
  guard let consumer = CGDataConsumer(data: buffer as CFMutableData),
    let context = CGContext(consumer: consumer, mediaBox: &mediaBox, nil)
  else {
    throw CocoaError(.fileWriteUnknown)
  }
  for index in 0..<pageCount {
    context.beginPDFPage(nil)
    let shade = CGFloat(index) * 0.2
    context.setFillColor(CGColor(red: shade, green: 0.2, blue: 0.6, alpha: 1))
    context.fill(CGRect(x: 40, y: 40, width: 200, height: 100))
    context.endPDFPage()
  }
  context.closePDF()
  try (buffer as Data).write(to: URL(filePath: path))
}

@Test func pdfRendererRendersPagesWithCapAndValidPNGDataURLs() throws {
  let scratch = try LiveScratch()
  let pdfPath = scratch.path("sample.pdf")
  try writeSamplePDF(to: pdfPath, pageCount: 3)

  let result = try PdfRenderer.render(path: pdfPath, maxPages: 2, maxWidth: 400).get()
  #expect(result.pageCount == 3)
  #expect(result.renderedPages == 2)
  #expect(result.pages.count == 2)

  for (offset, page) in result.pages.enumerated() {
    #expect(page.page == offset + 1)
    #expect(page.width == 400)
    #expect(page.height > 0)
    let prefix = "data:image/png;base64,"
    #expect(page.dataURL.hasPrefix(prefix))
    let b64 = String(page.dataURL.dropFirst(prefix.count))
    let decoded = try #require(Data(base64Encoded: b64))
    #expect(Array(decoded.prefix(pngMagic.count)) == pngMagic)
  }
}

@Test func pdfRendererRefusesMissingDirectoryFifoAndNonPDF() throws {
  let scratch = try LiveScratch()

  if case .failure = PdfRenderer.render(
    path: scratch.path("missing.pdf"), maxPages: 2, maxWidth: 400)
  {
  } else {
    Issue.record("expected failure for missing file")
  }

  let dirPath = scratch.path("dir.pdf")
  try FileManager.default.createDirectory(atPath: dirPath, withIntermediateDirectories: true)
  if case .failure = PdfRenderer.render(path: dirPath, maxPages: 2, maxWidth: 400) {
  } else {
    Issue.record("expected failure for directory")
  }

  let fifoPath = scratch.path("pipe.pdf")
  #expect(mkfifo(fifoPath, 0o600) == 0)
  if case .failure = PdfRenderer.render(path: fifoPath, maxPages: 2, maxWidth: 400) {
  } else {
    Issue.record("expected failure for FIFO")
  }

  let textPath = scratch.path("not-a-pdf.pdf")
  try Data("plain text, not a pdf\n".utf8).write(to: URL(filePath: textPath))
  if case .failure = PdfRenderer.render(path: textPath, maxPages: 2, maxWidth: 400) {
  } else {
    Issue.record("expected failure for non-PDF bytes")
  }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func bridgeHandlerDispatchesRenderPDFAndRepliesAsynchronously() async throws {
  let scratch = try LiveScratch()
  let pdfPath = scratch.path("bridge.pdf")
  try writeSamplePDF(to: pdfPath, pageCount: 2)

  let settings = try liveSettings(actions: [:])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(
    message("pdf-1", "render-pdf", ["path": pdfPath, "max_pages": 1, "max_width": 300]))
  #expect(await eventually { received.reply("pdf-1") != nil })

  let okReply = try #require(received.reply("pdf-1"))
  #expect(okReply["ok"] as? Bool == true)
  let body = bodyOf(okReply)
  #expect(body["page_count"] as? Int == 2)
  #expect(body["rendered_pages"] as? Int == 1)
  let pages = try #require(body["pages"] as? [[String: Any]])
  #expect(pages.count == 1)
  #expect((pages[0]["data_url"] as? String)?.hasPrefix("data:image/png;base64,") == true)

  bridge.handle(message("pdf-2", "render-pdf", ["path": scratch.path("absent.pdf")]))
  #expect(await eventually { received.reply("pdf-2") != nil })
  let errReply = try #require(received.reply("pdf-2"))
  #expect(errorOf(errReply)["kind"] as? String == "native")
}
