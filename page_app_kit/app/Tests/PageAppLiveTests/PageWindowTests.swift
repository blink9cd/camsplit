import AppKit
import Foundation
import Testing
import WebKit

@testable import PageAppLive

// The window's web view at its WebKit boundary: a page of the test's own, in a temporary
// web folder, posts through the `pageApp` handler, and a reply handed to `pageApp.receive`
// as JSON text arrives intact, quotes and a closing script tag included, with a `__proto__`
// key an own property (finding M2).

/// A page that records every `pageApp.receive` argument, parsed as the page's bridge parses
/// it (and noting whether it came as text), and posts one message on load.
private let pageText = """
  <!doctype html><html><head><meta charset="utf-8"><title>t</title></head><body>
  <script src="page.js"></script></body></html>
  """

/// The page's script, a file of its own: the policy every response carries admits no inline
/// script.
private let pageScript = """
  window.pageApp = { got: [], text: [], receive(m) {
    this.text.push(typeof m === "string");
    this.got.push(typeof m === "string" ? JSON.parse(m) : m); } };
  window.webkit.messageHandlers.pageApp.postMessage(
    {id: "w-1", action: "cancel", request: {}});
  """

/// Collects the bodies the handler saw.
@MainActor
private final class Posted {
  var bodies: [Any] = []
}

/// The test page, loaded in a window of its own, once it has posted its first message.
@MainActor
private func loadedPage(_ scratch: borrowing LiveScratch) async throws -> (PageWindow, Posted) {
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  try FileManager.default.createDirectory(at: web, withIntermediateDirectories: true)
  try Data(pageText.utf8).write(to: web.appendingPathComponent("index.html"))
  try Data(pageScript.utf8).write(to: web.appendingPathComponent("page.js"))
  let posted = Posted()
  let page = PageWindow(title: "Example Page", webRoot: web) { posted.bodies.append($0) }
  page.load()
  #expect(await eventually { !posted.bodies.isEmpty })
  return (page, posted)
}

/// The value of `script` in the page, once it is ready and not "null" within `seconds`;
/// the last answer otherwise.
@MainActor
func pageValue(_ page: PageWindow, _ script: String, within seconds: Double = 10) async
  -> String?
{
  var got: String?
  _ = await eventually(within: seconds) {
    got = (try? syncEvaluate(page.webView, script))
    return got != nil && got != "null"
  }
  return got
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aProtoKeyInAReplyArrivesAsAnOwnProperty() async throws {
  let scratch = try LiveScratch()
  let (page, _) = try await loadedPage(scratch)
  page.deliver(#"{"id":"w-2","ok":true,"reply":{"__proto__":{"polluted":true}}}"#)
  let script =
    "pageApp.got.length ? JSON.stringify([pageApp.text[0],"
    + " Object.hasOwn(pageApp.got[0].reply, '__proto__'),"
    + " pageApp.got[0].reply.polluted === true]) : null"
  #expect(await pageValue(page, script) == "[true,true,false]")
  page.window.close()
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePageReachesSwiftAndRepliesReachThePage() async throws {
  let scratch = try LiveScratch()
  let (page, posted) = try await loadedPage(scratch)
  let body = try #require(posted.bodies.first as? [String: Any])
  #expect(body["id"] as? String == "w-1")
  let reply = #"{"id":"w-1","ok":true,"reply":{"text":"a \"quote\" and </script>"}}"#
  page.deliver(reply)
  let got = await pageValue(page, "JSON.stringify(pageApp.got[0] || null)")
  let parsed = try JSONSerialization.jsonObject(with: Data((got ?? "").utf8)) as? [String: Any]
  #expect((parsed?["reply"] as? [String: Any])?["text"] as? String == #"a "quote" and </script>"#)
  #expect(page.webView.configuration.websiteDataStore.isPersistent == false)
  page.window.close()
}

/// The result of `script` in `webView` as a string, or nil until it is ready; it starts the
/// evaluation and records the answer, so the caller polls for it.
@MainActor
private func syncEvaluate(_ webView: WKWebView, _ script: String) throws -> String? {
  if let answer = Evaluations.answers[script] {
    Evaluations.answers[script] = nil
    return answer
  }
  webView.evaluateJavaScript(script) { value, _ in
    MainActor.assumeIsolated { Evaluations.answers[script] = value as? String }
  }
  return nil
}

/// Answers to started evaluations, by script.
@MainActor
private enum Evaluations {
  static var answers: [String: String] = [:]
}

@MainActor
@Test func theWindowIsTitledAndKeptWhenClosed() throws {
  let scratch = try LiveScratch()
  let page = PageWindow(title: "Example Page", webRoot: scratch.folder) { _ in }
  #expect(page.window.title == "Example Page")
  #expect(page.window.isReleasedWhenClosed == false)
  #expect(page.window.contentView === page.webView)
}

@MainActor
@Test func theSettingsWindowUsesSettingsGeometryAutosaveAndStyleMask() throws {
  let scratch = try LiveScratch()
  let settingsWindow = PageWindow(
    title: "Settings", webRoot: scratch.folder, style: .settings
  ) { _ in }
  #expect(settingsWindow.window.title == "Settings")
  #expect(settingsWindow.window.isReleasedWhenClosed == false)
  #expect(settingsWindow.window.contentMinSize == NSSize(width: 480, height: 440))
  #expect(
    settingsWindow.window.contentRect(forFrameRect: settingsWindow.window.frame).size
      == NSSize(width: 620, height: 620))
  #expect(settingsWindow.window.styleMask.contains([.titled, .closable, .resizable]))
  #expect(!settingsWindow.window.styleMask.contains(.miniaturizable))
  #expect(settingsWindow.window.frameAutosaveName == "PageAppSettingsWindow")
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func deliverBeforePageFinishesLoadingBuffersAndFlushesInOrder() async throws {
  let scratch = try LiveScratch()
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  try FileManager.default.createDirectory(at: web, withIntermediateDirectories: true)
  try Data(pageText.utf8).write(to: web.appendingPathComponent("index.html"))
  try Data(pageScript.utf8).write(to: web.appendingPathComponent("page.js"))
  let page = PageWindow(title: "Settings", webRoot: web, style: .settings) { _ in }
  defer { page.window.close() }
  page.load()
  // Deliver immediately after starting the load, before `webView(_:didFinish:)` fires.
  page.deliver(#"{"event":"window-sync","state":{"step":1}}"#)
  page.deliver(#"{"event":"menu","item":"settings","target":"sources"}"#)
  let got = await pageValue(
    page, "pageApp.got.length === 2 ? JSON.stringify(pageApp.got) : null", within: 5)
  let parsed =
    try JSONSerialization.jsonObject(with: Data((got ?? "").utf8)) as? [[String: Any]]
  #expect(parsed?.count == 2)
  #expect(parsed?[0]["event"] as? String == "window-sync")
  #expect((parsed?[0]["state"] as? [String: Any])?["step"] as? Int == 1)
  #expect(parsed?[1]["event"] as? String == "menu")
  #expect(parsed?[1]["item"] as? String == "settings")
  #expect(parsed?[1]["target"] as? String == "sources")
}

/// A page like the one above whose script sets `pageApp` up only `milliseconds` after it
/// runs, as a module script may on a busy Mac: the page has finished loading by then.
@MainActor
private func lateReadyPage(_ scratch: borrowing LiveScratch, after milliseconds: Int) throws
  -> PageWindow
{
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  try FileManager.default.createDirectory(at: web, withIntermediateDirectories: true)
  try Data(pageText.utf8).write(to: web.appendingPathComponent("index.html"))
  let late = "setTimeout(() => {\n\(pageScript)\n}, \(milliseconds));"
  try Data(late.utf8).write(to: web.appendingPathComponent("page.js"))
  return PageWindow(title: "Example Page", webRoot: web) { _ in }
}

/// The page's record once it holds `count` messages, as one JSON text.
private func gotScript(_ count: Int) -> String {
  "pageApp.got.length === \(count) ? JSON.stringify(pageApp.got.map((m) => m.step)) : null"
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aDeliveryWaitsForAPageThatIsReadyOnlyAfterItLoaded() async throws {
  let scratch = try LiveScratch()
  let page = try lateReadyPage(scratch, after: 700)
  defer { page.window.close() }
  page.load()
  page.deliver(#"{"step":1}"#)
  page.deliver(#"{"step":2}"#)
  #expect(await pageValue(page, gotScript(2), within: 20) == "[1,2]")
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aDeliveryAfterTheWaitEndedAsksThePageAgain() async throws {
  let scratch = try LiveScratch()
  let page = try lateReadyPage(scratch, after: 1500)
  defer { page.window.close() }
  page.readyLimitSeconds = 0.1
  page.load()
  page.deliver(#"{"step":1}"#)
  // The page is up, and the wait for it ended long before.
  #expect(await pageValue(page, "String(pageApp.got.length)", within: 20) == "0")
  page.deliver(#"{"step":2}"#)
  #expect(await pageValue(page, gotScript(2), within: 20) == "[1,2]")
}

/// Minimal `NSDraggingInfo` stub carrying a test `NSPasteboard` for `FileDropHostView` tests.
@MainActor
private final class FakeDraggingInfo: NSObject, @MainActor NSDraggingInfo {
  let draggingPasteboard: NSPasteboard

  init(pasteboard: NSPasteboard) {
    self.draggingPasteboard = pasteboard
  }

  var draggingDestinationWindow: NSWindow? { nil }
  var draggingSourceOperationMask: NSDragOperation { .copy }
  var draggingLocation: NSPoint { .zero }
  var draggedImageLocation: NSPoint { .zero }
  var draggedImage: NSImage? { nil }
  var draggingSource: Any? { nil }
  var draggingSequenceNumber: Int { 0 }
  var draggingFormation: NSDraggingFormation = .default
  var animatesToDestination = false
  var numberOfValidItemsForDrop = 1
  var springLoadingHighlight: NSSpringLoadingHighlight { .none }

  func slideDraggedImage(to screenPoint: NSPoint) {}
  func enumerateDraggingItems(
    options enumOpts: NSDraggingItemEnumerationOptions, for view: NSView?,
    classes classArray: [AnyClass], searchOptions: [NSPasteboard.ReadingOptionKey: Any],
    using block: @escaping (NSDraggingItem, Int, UnsafeMutablePointer<ObjCBool>) -> Void
  ) {}
  func resetSpringLoading() {}
}

@MainActor
@Test func fileDropHostViewOverlaySitsAboveWebViewAndTogglesOnHoverAndEnd() throws {
  let scratch = try LiveScratch()
  let page = PageWindow(
    title: "Drop", webRoot: scratch.folder, onFileDrop: { _ in }, onMessage: { _ in })
  let host = try #require(page.window.contentView as? FileDropHostView)
  let overlay = host.highlightOverlay
  let webViewIndex = try #require(host.subviews.firstIndex { $0 === page.webView })
  let overlayIndex = try #require(host.subviews.firstIndex { $0 === overlay })
  #expect(overlayIndex > webViewIndex)
  #expect(overlay.frame == host.bounds)
  #expect(overlay.autoresizingMask == [.width, .height])
  #expect(overlay.hitTest(.zero) == nil)
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)

  let fileBoard = NSPasteboard.withUniqueName()
  defer { fileBoard.releaseGlobally() }
  fileBoard.writeObjects([URL(filePath: scratch.path("resume.pdf")) as NSURL])
  let fileDrag = FakeDraggingInfo(pasteboard: fileBoard)

  #expect(host.draggingEntered(fileDrag) == .copy)
  #expect(host.isDragHighlighted)
  #expect(!overlay.isHidden)
  #expect(overlay.layer?.borderWidth == 3)

  host.draggingExited(fileDrag)
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)
  #expect(overlay.layer?.borderWidth == 0)

  #expect(host.draggingEntered(fileDrag) == .copy)
  #expect(!overlay.isHidden)
  host.draggingEnded(fileDrag)
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)
  #expect(overlay.layer?.borderWidth == 0)
}

@MainActor
@Test func fileDropHostViewDeliversDroppedPathsAndClearsOverlayOnPerformAndConclude() throws {
  let scratch = try LiveScratch()
  var dropped: [[String]] = []
  let page = PageWindow(
    title: "Drop", webRoot: scratch.folder, onFileDrop: { dropped.append($0) },
    onMessage: { _ in })
  let host = try #require(page.window.contentView as? FileDropHostView)
  let overlay = host.highlightOverlay

  let emptyBoard = NSPasteboard.withUniqueName()
  defer { emptyBoard.releaseGlobally() }
  let emptyDrag = FakeDraggingInfo(pasteboard: emptyBoard)
  #expect(host.draggingEntered(emptyDrag) == [])
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)
  #expect(!host.performDragOperation(emptyDrag))

  let fileBoard = NSPasteboard.withUniqueName()
  defer { fileBoard.releaseGlobally() }
  let fileURL = URL(filePath: scratch.path("resume.pdf"))
  fileBoard.writeObjects([fileURL as NSURL])
  let fileDrag = FakeDraggingInfo(pasteboard: fileBoard)

  #expect(host.draggingEntered(fileDrag) == .copy)
  #expect(!overlay.isHidden)
  #expect(host.performDragOperation(fileDrag))
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)
  #expect(overlay.layer?.borderWidth == 0)
  #expect(dropped == [[fileURL.path]])

  #expect(host.draggingEntered(fileDrag) == .copy)
  #expect(!overlay.isHidden)
  host.concludeDragOperation(fileDrag)
  #expect(!host.isDragHighlighted)
  #expect(overlay.isHidden)
  #expect(overlay.layer?.borderWidth == 0)
}
