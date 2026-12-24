import AppKit
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// A client's real page, loaded through `PageWindow` exactly as the app loads it, skipped
// unless both variables are set:
//
// - `PAGE_APP_KIT_LIVE_WEB_ROOT`: the folder holding the page's `index.html`, such as a
//   built bundle's `Contents/Resources/web`.
// - `PAGE_APP_KIT_LIVE_WEB_STYLE`: a JSON object `{"selector", "property", "value"}`
//   naming one rule of the page's own stylesheet: the computed `property` of the first
//   element `selector` matches must read `value`.
//
// Optional: `PAGE_APP_KIT_LIVE_WEB_GLOBALS`, a JSON list of global names the page's own
// classic scripts must have defined (a vendored script's global, say), so a script the
// page loads but the app never served fails here rather than only at its first use.
//
// The other live tests load inline pages with no Content-Security-Policy, and a client's
// browser suite serves its page over HTTP, so only this test proves that the page's own
// scripts and stylesheet load in the app's web view under the page's own policy: its
// scripts must have set up `window.pageApp.receive`, each named global must be defined,
// and the named rule must have applied.
//
// A second test, `test_real_page_confirm_sheet`, also needs `PAGE_APP_KIT_LIVE_CONFIRM`, a
// JSON object `{"title", "message", "confirm"}`: the words the client's page shows in its
// native `confirm`. Over the real page it wires the bridge as the app does (the real
// panels on the page's window, each reply delivered to the page), has the page itself post
// the `confirm`, and requires the warning sheet on the page's window, Escape to answer
// `confirmed: false`, and a click on the confirm button `confirmed: true`.

/// The page's folder, the rule its stylesheet must apply, and the globals it must define.
private struct LivePage {
  let webRoot: URL
  let selector: String
  let property: String
  let value: String
  let globals: [String]

  /// Read from the environment, or nil when either required variable is unset or any
  /// variable set is unreadable.
  static func fromEnvironment() -> LivePage? {
    let environment = ProcessInfo.processInfo.environment
    guard let root = environment["PAGE_APP_KIT_LIVE_WEB_ROOT"],
      let styleText = environment["PAGE_APP_KIT_LIVE_WEB_STYLE"],
      let style = try? JSONDecoder().decode([String: String].self, from: Data(styleText.utf8)),
      let selector = style["selector"], let property = style["property"],
      let value = style["value"],
      let globals = try? JSONDecoder().decode(
        [String].self, from: Data((environment["PAGE_APP_KIT_LIVE_WEB_GLOBALS"] ?? "[]").utf8))
    else { return nil }
    return LivePage(
      webRoot: URL(fileURLWithPath: root, isDirectory: true), selector: selector,
      property: property, value: value, globals: globals)
  }

  /// A script answering `[typeof pageApp.receive, the rule's computed value, then
  /// "defined" or "undefined" for each global]` as JSON text, or null until the page has
  /// set up `pageApp` and holds the selector's element. The selector, property, and
  /// globals travel as one JSON array, so none is spliced into the script as code.
  var probe: String { script(waiting: true) }

  /// The same answer at once, whatever state the page is in, for a failure's message.
  var state: String { script(waiting: false) }

  private func script(waiting: Bool) -> String {
    let arguments = jsonText([selector, property] + globals) ?? "[]"
    return """
      (([selector, property, ...globals]) => {
        const element = document.querySelector(selector);
        if (\(waiting) && (!window.pageApp || !element)) { return null; }
        return JSON.stringify([typeof window.pageApp?.receive,
          element ? getComputedStyle(element).getPropertyValue(property).trim() : null,
          ...globals.map((name) => typeof window[name] === "undefined" ? "undefined"
            : "defined")]);
      })(\(arguments))
      """
  }

  /// What `probe` answers once the page is set up, every global defined, the rule applied.
  var expected: String {
    jsonText(["function", value] + globals.map { _ in "defined" }) ?? ""
  }
}

/// `strings` as one JSON array's text, or nil should encoding fail.
private func jsonText(_ strings: [String]) -> String? {
  guard let data = try? JSONEncoder().encode(strings) else { return nil }
  return String(bytes: data, encoding: .utf8)
}

/// How long the real page may take to load and set itself up.
private let pageLoadSeconds: Double = 30

/// The real page in its window, its navigations refused so far, once it is set up; a
/// failure to set up is recorded with what the page did answer.
@MainActor
private func loadedLivePage(_ live: LivePage, onMessage: @escaping @MainActor (Any) -> Void)
  async -> (PageWindow, Refusals)
{
  let page = PageWindow(title: "Live Page", webRoot: live.webRoot, onMessage: onMessage)
  let refusals = Refusals()
  page.navigationRefused = { refusals.urls.append($0) }
  page.load()
  let got = await pageValue(page, live.probe, within: pageLoadSeconds)
  if got != live.expected {
    let state = await pageValue(page, live.state)
    Issue.record("the page answered \(state ?? "nothing"), not \(live.expected)")
  }
  return (page, refusals)
}

/// The URLs a page tried to leave its folder for.
@MainActor
private final class Refusals {
  var urls: [URL] = []
}

@MainActor
@Test(
  .enabled(
    if: LivePage.fromEnvironment() != nil,
    "PAGE_APP_KIT_LIVE_WEB_ROOT and _WEB_STYLE unset"),
  .timeLimit(.minutes(1)))
func test_real_page_loads() async throws {
  let live = try #require(LivePage.fromEnvironment())
  let (page, refused) = await loadedLivePage(live) { _ in }
  #expect(refused.urls.isEmpty, "navigations refused: \(refused.urls)")
  page.window.close()
}

/// The words the client's page shows in its `confirm`, from `PAGE_APP_KIT_LIVE_CONFIRM`,
/// as one JSON object's text; nil when unset, unreadable, or missing a key.
private func liveConfirmWords() -> String? {
  guard let text = ProcessInfo.processInfo.environment["PAGE_APP_KIT_LIVE_CONFIRM"],
    let words = try? JSONDecoder().decode([String: String].self, from: Data(text.utf8)),
    Set(words.keys) == ["title", "message", "confirm"],
    let data = try? JSONEncoder().encode(words)
  else { return nil }
  return String(bytes: data, encoding: .utf8)
}

/// Where the page's messages go: set once the bridge exists, after the window that the
/// bridge's panels and replies need.
@MainActor
private final class Inbox {
  var handle: (@MainActor (Any) -> Void)?
  var alert: NSAlert?
}

/// Have the page post its own `confirm` with id `id` and `words` (JSON object text),
/// through the same handler its bridge posts with. Started once and not awaited: the
/// reply, not the script's value, is what the test waits for.
@MainActor
private func postConfirm(_ page: PageWindow, _ id: String, _ words: String) {
  let script =
    #"window.webkit.messageHandlers.pageApp.postMessage({"id": "\#(id)", "action": "#
    + #""confirm", "request": \#(words)}); "posted""#
  page.webView.evaluateJavaScript(script, completionHandler: nil)
}

/// Whether the reply to `id` arrived and answered `confirmed` as `expected`.
@MainActor
private func answered(_ received: Received, _ id: String, _ expected: Bool) async -> Bool {
  await eventually { received.reply(id) != nil }
    && bodyOf(received.reply(id))["confirmed"] as? Bool == expected
}

@MainActor
@Test(
  .enabled(
    if: LivePage.fromEnvironment() != nil && liveConfirmWords() != nil,
    "PAGE_APP_KIT_LIVE_WEB_ROOT, _WEB_STYLE and _CONFIRM unset"),
  .timeLimit(.minutes(1)))
func test_real_page_confirm_sheet() async throws {
  let live = try #require(LivePage.fromEnvironment())
  let words = try #require(liveConfirmWords())
  let scratch = try LiveScratch()
  let inbox = Inbox()
  let (page, refused) = await loadedLivePage(live) { inbox.handle?($0) }
  defer { page.window.close() }
  page.window.orderFront(nil)
  let panels = AppKitPanels { [weak page] in page?.window }
  panels.alertShown = { inbox.alert = $0 }
  let received = Received()
  let bridge = BridgeHandler(
    settings: try liveSettings(actions: [:]), runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: panels,
    recents: RecentFolders(
      defaults: UserDefaults(suiteName: "page-app-live-\(UUID().uuidString)") ?? .standard),
    receive: { [weak page] text in
      received.texts.append(text)
      page?.deliver(text)
    })
  inbox.handle = { bridge.handle($0) }
  // Escape, the key a person presses without reading, answers "not confirmed".
  postConfirm(page, "live-c1", words)
  #expect(await eventually { page.window.attachedSheet != nil && inbox.alert != nil })
  let alert = try #require(inbox.alert)
  #expect(alert.alertStyle == .warning)
  #expect(alert.window.defaultButtonCell === alert.buttons.first?.cell)
  NSApp.sendEvent(try keyDown("\u{1b}", keyCode: 53, in: alert.window))
  #expect(await answered(received, "live-c1", false), "replies: \(received.texts)")
  #expect(await eventually { page.window.attachedSheet == nil })
  // Only a click on the confirm button confirms.
  inbox.alert = nil
  postConfirm(page, "live-c2", words)
  #expect(await eventually { page.window.attachedSheet != nil && inbox.alert != nil })
  inbox.alert?.buttons.last?.performClick(nil)
  #expect(await answered(received, "live-c2", true), "replies: \(received.texts)")
  #expect(refused.urls.isEmpty, "navigations refused: \(refused.urls)")
}
