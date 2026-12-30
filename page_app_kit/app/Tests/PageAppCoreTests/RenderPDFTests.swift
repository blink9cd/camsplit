import Foundation
import Testing

@testable import PageAppCore

// `render-pdf`: message decoding, strict request validation (path, optional integer bounds,
// no booleans/floats/unknown keys), and `NativeReply.pdfPages` JSON shaping.

@Test func renderPDFDecodesAsANativeMessage() throws {
  let body: [String: Any] = [
    "id": "r-pdf-1", "action": "render-pdf", "request": ["path": "/tmp/resume.pdf"],
  ]
  let message = try decodeMessage(body, settings: try exampleSettings()).get()
  guard case .native(let id, let action, _) = message else {
    Issue.record("not a native message: \(message)")
    return
  }
  #expect(id == "r-pdf-1")
  #expect(action == .renderPDF)
}

@Test func renderPDFRequestDecodesDefaultsAndInclusiveBounds() {
  let defaults = NativeRequest.decode(
    .renderPDF, request: Data(#"{"path": "/tmp/resume.pdf"}"#.utf8))
  #expect(
    defaults
      == .success(
        .renderPDF(
          path: "/tmp/resume.pdf",
          maxPages: NativeRequest.defaultRenderMaxPages,
          maxWidth: NativeRequest.defaultRenderMaxWidth)))

  let lower = NativeRequest.decode(
    .renderPDF,
    request: Data(#"{"path": "/tmp/a.pdf", "max_pages": 1, "max_width": 200}"#.utf8))
  #expect(lower == .success(.renderPDF(path: "/tmp/a.pdf", maxPages: 1, maxWidth: 200)))

  let upper = NativeRequest.decode(
    .renderPDF,
    request: Data(#"{"path": "/tmp/a.pdf", "max_pages": 10, "max_width": 2000}"#.utf8))
  #expect(upper == .success(.renderPDF(path: "/tmp/a.pdf", maxPages: 10, maxWidth: 2000)))
}

@Test(arguments: [
  "[]",
  "{}",
  #"{"path": "/tmp/a.pdf", "extra": 1}"#,
  #"{"path": ""}"#,
  #"{"path": 42}"#,
  #"{"path": "/tmp/bad\tname.pdf"}"#,
  #"{"path": "/tmp/bad\nname.pdf"}"#,
  #"{"path": "/tmp/bad\u0000name.pdf"}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": 0}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": 11}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": -1}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": true}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": false}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": 3.5}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": 3.0}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": "5"}"#,
  #"{"path": "/tmp/a.pdf", "max_pages": null}"#,
  #"{"path": "/tmp/a.pdf", "max_width": 199}"#,
  #"{"path": "/tmp/a.pdf", "max_width": 2001}"#,
  #"{"path": "/tmp/a.pdf", "max_width": true}"#,
  #"{"path": "/tmp/a.pdf", "max_width": false}"#,
  #"{"path": "/tmp/a.pdf", "max_width": 500.5}"#,
  #"{"path": "/tmp/a.pdf", "max_width": 500.0}"#,
  #"{"path": "/tmp/a.pdf", "max_width": "500"}"#,
  #"{"path": "/tmp/a.pdf", "max_width": null}"#,
])
func renderPDFRefusesInvalidPayloads(_ payload: String) {
  if case .failure(.native) = NativeRequest.decode(.renderPDF, request: Data(payload.utf8)) {
  } else {
    Issue.record("expected .native refusal for \(payload)")
  }
}

@Test(arguments: formatScalars)
func renderPDFRefusesFormatScalarsInPath(_ scalar: String) throws {
  let data = try JSONSerialization.data(withJSONObject: ["path": "/tmp/a\(scalar)b.pdf"])
  if case .failure(.native) = NativeRequest.decode(.renderPDF, request: data) {
  } else {
    Issue.record("expected .native refusal for format scalar in path")
  }
}

@Test func pdfPagesReplyShapesContractJSON() throws {
  let page1 = RenderedPdfPage(
    page: 1, width: 612, height: 792, dataURL: "data:image/png;base64,AAAA")
  let page2 = RenderedPdfPage(
    page: 2, width: 612, height: 792, dataURL: "data:image/png;base64,BBBB")
  let result = PdfRenderResult(pageCount: 4, renderedPages: 2, pages: [page1, page2])
  #expect(result == PdfRenderResult(pageCount: 4, renderedPages: 2, pages: [page1, page2]))

  let text = shapeNativeReply(id: "r-pdf-2", reply: .pdfPages(result))
  let parsedReply = try parsed(text)
  #expect(parsedReply["id"] as? String == "r-pdf-2")
  #expect(parsedReply["ok"] as? Bool == true)
  let body = try #require(parsedReply["reply"] as? [String: Any])
  #expect(body["page_count"] as? Int == 4)
  #expect(body["rendered_pages"] as? Int == 2)
  let pages = try #require(body["pages"] as? [[String: Any]])
  #expect(pages.count == 2)
  #expect(pages[0]["page"] as? Int == 1)
  #expect(pages[0]["width"] as? Int == 612)
  #expect(pages[0]["height"] as? Int == 792)
  #expect(pages[0]["data_url"] as? String == "data:image/png;base64,AAAA")
  #expect(pages[1]["page"] as? Int == 2)
  #expect(pages[1]["data_url"] as? String == "data:image/png;base64,BBBB")
}
