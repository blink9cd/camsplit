import AppKit
import Foundation
import PageAppCore
import Testing
import WebKit

@testable import PageAppLive

// The web view's confinement, proven through a real WKWebView and the real delegate: a frame
// inside the page cannot speak for it, navigation leaves neither for another folder nor for
// the network, and the page cannot read a file beside its web folder. Each page and file
// lives in a temporary folder of the test's own. The network target is an RFC 5737
// documentation address, and the delegate refuses it before any request is made.

/// Collects the bodies the handler saw, and the navigations the delegate refused.
@MainActor
private final class Seen {
  var bodies: [[String: Any]] = []
  var refused: [URL] = []

  func ids() -> [String] { bodies.compactMap { $0["id"] as? String } }
}

/// A window over `scratch`'s `web/` folder holding `files`, with `secret.txt` beside that
/// folder, loaded and recording into a fresh `Seen`.
@MainActor
private func loadedPage(
  _ scratch: borrowing LiveScratch, files: [String: String]
) throws -> (PageWindow, Seen) {
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  try FileManager.default.createDirectory(at: web, withIntermediateDirectories: true)
  for (name, text) in files {
    let file = web.appendingPathComponent(name)
    try FileManager.default.createDirectory(
      at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data(text.utf8).write(to: file)
  }
  try Data("outside-secret".utf8).write(to: URL(filePath: scratch.path("secret.txt")))
  let seen = Seen()
  let page = PageWindow(title: "Example Page", webRoot: web) { body in
    if let body = body as? [String: Any] { seen.bodies.append(body) }
  }
  page.navigationRefused = { seen.refused.append($0) }
  page.load()
  return (page, seen)
}

/// The files of a page `<name>.html` whose script, `<name>.js`, is `body`, with
/// `post(object)` posting to the handler. The script is a file of its own, since the policy
/// every response carries admits no inline script.
private func page(_ body: String, named name: String = "index") -> [String: String] {
  [
    "\(name).html": """
    <!doctype html><html><head><meta charset="utf-8"><title>t</title></head><body>
    <script src="\(name).js"></script></body></html>
    """,
    "\(name).js": """
    function post(m) { window.webkit.messageHandlers.pageApp.postMessage(m); }
    \(body)
    """,
  ]
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aMessageFromAFrameIsIgnored() async throws {
  let scratch = try LiveScratch()
  let frame = page(#"post({id: "frame", action: "cancel", request: {}});"#, named: "frame")
  let main = page(
    """
    var frame = document.createElement("iframe");
    frame.onload = function () {
      post({id: "main", action: "cancel", request: {}, shown: frame.contentWindow.location.href});
    };
    frame.src = "frame.html";
    document.body.appendChild(frame);
    """)
  let (window, seen) = try loadedPage(scratch, files: main.merging(frame) { $1 })
  #expect(await eventually { seen.ids().contains("main") })
  #expect(seen.ids() == ["main"])
  // The frame was allowed and loaded its page: its message was ignored, not never sent.
  #expect(seen.refused.isEmpty)
  let shown = seen.bodies.first?["shown"] as? String ?? ""
  #expect(shown.hasSuffix("frame.html"), "\(shown)")
  window.window.close()
}

// The page is served as page-app://app/, so a `file:` URL, the folder's own files included,
// is another scheme. WebKit itself refuses a page of another scheme a `file:` navigation,
// before the delegate is asked (which would refuse it too, as the next test shows): the page
// stays where it is and keeps running.
@MainActor
@Test(.timeLimit(.minutes(1)))
func navigationToAFileGoesNowhere() async throws {
  let scratch = try LiveScratch()
  for target in [
    scratch.folder.appendingPathComponent("secret.txt").absoluteString, "file:///etc/hosts",
  ] {
    let script = """
      setTimeout(function () { location.href = "\(target)"; }, 50);
      setTimeout(function () { post({id: "still-here"}); }, 1000);
      """
    let (window, seen) = try loadedPage(scratch, files: page(script))
    #expect(await eventually { seen.ids().contains("still-here") })
    #expect(seen.refused.allSatisfy { $0.absoluteString == target })
    #expect(window.webView.url?.absoluteString == "page-app://app/index.html")
    window.window.close()
  }
}

/// A navigation action for `url` with no target frame, which the delegate takes as the main
/// frame, for asking the delegate directly. (A `WKFrameInfo` cannot be made outside WebKit,
/// so the delegate allowing a frame inside the page is proven live instead:
/// `aMessageFromAFrameIsIgnored` sees no refusal and the frame showing `frame.html`. The rule
/// itself is PageAppCore's `pageNavigationAllowed`, tested there.)
private final class FakeNavigationAction: WKNavigationAction {
  private let url: URL

  init(_ url: URL) {
    self.url = url
    super.init()
  }

  override var request: URLRequest { URLRequest(url: url) }
  override var targetFrame: WKFrameInfo? { nil }
}

// The delegate allows only the page's own scheme and host, and in the main frame only the
// page's entry point: a file, inside the web folder or not, another host, the network, and
// another file of the page are refused and reported.
@MainActor
@Test func theDelegateAllowsOnlyThePagesOwnURLs() throws {
  let scratch = try LiveScratch()
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  let window = PageWindow(title: "Example Page", webRoot: web) { _ in }
  var refused: [URL] = []
  window.navigationRefused = { refused.append($0) }
  var decisions: [WKNavigationActionPolicy] = []
  let outside = scratch.folder.appendingPathComponent("secret.txt")
  let inside = web.appendingPathComponent("index.html")
  let other = try #require(URL(string: "page-app://other/index.html"))
  let network = try #require(URL(string: "https://192.0.2.1/"))
  let frame = try #require(URL(string: "page-app://app/frame.html"))
  for url in [outside, inside, PageScheme.indexURL, other, network, frame] {
    window.webView(
      window.webView, decidePolicyFor: FakeNavigationAction(url),
      decisionHandler: { decisions.append($0) })
  }
  #expect(decisions == [.cancel, .cancel, .allow, .cancel, .cancel, .cancel])
  #expect(refused == [outside, inside, other, network, frame])
}

// The main frame cannot be sent to another file of the page: the delegate refuses it, and
// the page stays on its entry point and keeps running.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theMainFrameStaysOnTheEntryPoint() async throws {
  let scratch = try LiveScratch()
  let script = """
    setTimeout(function () { location.href = "other.html"; }, 50);
    setTimeout(function () { post({id: "still-here"}); }, 1000);
    """
  let files = page(script).merging(page(#"post({id: "other"});"#, named: "other")) { $1 }
  let (window, seen) = try loadedPage(scratch, files: files)
  #expect(await eventually { seen.ids().contains("still-here") })
  #expect(seen.ids() == ["still-here"])
  #expect(seen.refused.map(\.lastPathComponent) == ["other.html"])
  #expect(window.webView.url?.absoluteString == "page-app://app/index.html")
  window.window.close()
}

// The policy every response carries as a header is enforced: an inline script, which no
// meta policy forbids here, does not run, while the page's own script file does.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theHeaderPolicyRefusesAnInlineScript() async throws {
  let scratch = try LiveScratch()
  let index = """
    <!doctype html><html><head><meta charset="utf-8"><title>t</title></head><body>
    <script>window.webkit.messageHandlers.pageApp.postMessage({id: "inline"});</script>
    <script src="index.js"></script></body></html>
    """
  var files = page(#"setTimeout(function () { post({id: "file"}); }, 300);"#)
  files["index.html"] = index
  let (window, seen) = try loadedPage(scratch, files: files)
  #expect(await eventually { seen.ids().contains("file") })
  #expect(seen.ids() == ["file"])
  window.window.close()
}

// Only the page's own origin speaks for the app. With the delegate set aside, a main frame
// of another origin posts first and is ignored; a main frame of the page's own origin is
// heard. Both documents are handed over as text, so nothing is fetched.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aMessageFromAnotherOriginIsIgnored() async throws {
  let scratch = try LiveScratch()
  let seen = Seen()
  let window = PageWindow(title: "Example Page", webRoot: URL(filePath: scratch.path("web"))) {
    if let body = $0 as? [String: Any] { seen.bodies.append(body) }
  }
  window.webView.navigationDelegate = nil
  let html = { (id: String) in
    "<script>window.webkit.messageHandlers.pageApp.postMessage({id: \"\(id)\"});</script>"
  }
  let foreign = try #require(URL(string: "https://192.0.2.1/"))
  window.webView.loadHTMLString(html("foreign"), baseURL: foreign)
  #expect(await eventually { window.webView.url == foreign && !window.webView.isLoading })
  window.webView.loadHTMLString(html("page"), baseURL: PageScheme.indexURL)
  #expect(await eventually { seen.ids().contains("page") })
  #expect(seen.ids() == ["page"])
  window.window.close()
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func navigationToTheNetworkIsRefused() async throws {
  let scratch = try LiveScratch()
  let script = #"setTimeout(function () { location.href = "https://192.0.2.1/"; }, 50);"#
  let (window, seen) = try loadedPage(scratch, files: page(script))
  #expect(await eventually { !seen.refused.isEmpty })
  #expect(seen.refused.first?.scheme == "https")
  #expect(window.webView.url?.lastPathComponent == "index.html")
  window.window.close()
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePageCannotReadAFileBesideItsWebFolder() async throws {
  let scratch = try LiveScratch()
  // Both routes a page has to a file: fetch, and XMLHttpRequest. Each reports what it read,
  // or that it failed.
  // Each target, by fetch and by XMLHttpRequest: the file beside the folder by a climb, plain
  // and encoded, the same file and the system's hosts file by `file:`, and another host of
  // the page's own scheme.
  let secret = scratch.folder.appendingPathComponent("secret.txt").absoluteString
  let targets = [
    "../secret.txt", "a%2F..%2F..%2Fsecret.txt", secret, "file:///etc/hosts",
    "page-app://other/secret.txt",
  ]
  let script = """
    \(String(bytes: try JSONEncoder().encode(targets), encoding: .utf8) ?? "[]")
      .forEach(function (target, n) {
        fetch(target).then(function (r) { return r.text(); })
          .then(function (t) { post({id: "fetch-" + n, text: t}); })
          .catch(function () { post({id: "fetch-" + n, failed: true}); });
        try {
          var x = new XMLHttpRequest();
          x.onload = function () { post({id: "xhr-" + n, text: x.responseText}); };
          x.onerror = function () { post({id: "xhr-" + n, failed: true}); };
          x.open("GET", target); x.send();
        } catch (e) { post({id: "xhr-" + n, failed: true}); }
      });
    """
  let (window, seen) = try loadedPage(scratch, files: page(script))
  let expected = Set(targets.indices.flatMap { ["fetch-\($0)", "xhr-\($0)"] })
  #expect(await eventually { Set(seen.ids()) == expected })
  for body in seen.bodies {
    let text = body["text"] as? String ?? ""
    #expect(!text.contains("outside-secret") && !text.contains("localhost"), "\(body)")
  }
  window.window.close()
}

// The client's own Content-Security-Policy under the page's scheme: `'self'` must admit its
// module script, its stylesheet, and a `data:` image, as the page needs all three.
@MainActor
@Test(.timeLimit(.minutes(1)))
func thePagePolicyAdmitsItsModuleStylesheetAndDataImage() async throws {
  let scratch = try LiveScratch()
  let svg = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='4' height='4'/%3E"
  let index = """
    <!doctype html><html><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'self'; \
    img-src 'self' data:; base-uri 'none'; form-action 'none'">
    <title>t</title><link rel="stylesheet" href="css/p.css">
    <script type="module" src="js/m.js"></script></head>
    <body><img id="i" alt="" src="\(svg)"></body></html>
    """
  let module = """
    import { word } from "./w.js";
    const post = (m) => window.webkit.messageHandlers.pageApp.postMessage(m);
    const image = document.getElementById("i");
    const report = () => post({id: "module", word,
      margin: getComputedStyle(document.body).marginTop, image: image.naturalWidth});
    if (image.complete) { report(); } else { image.onload = report; image.onerror = report; }
    """
  let files = [
    "index.html": index, "css/p.css": "body { margin-top: 7px; }", "js/m.js": module,
    "js/w.js": #"export const word = "loaded";"#,
  ]
  let (window, seen) = try loadedPage(scratch, files: files)
  #expect(await eventually { seen.ids().contains("module") })
  let report = seen.bodies.first { $0["id"] as? String == "module" } ?? [:]
  #expect(report["word"] as? String == "loaded")
  #expect(report["margin"] as? String == "7px")
  #expect(report["image"] as? Int == 4)
  window.window.close()
}
