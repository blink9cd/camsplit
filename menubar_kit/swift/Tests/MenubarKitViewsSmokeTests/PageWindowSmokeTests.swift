import AppKit
import Foundation
import MenubarKitCore
import Testing
import WebKit

@testable import MenubarKitViews

@Suite("PageWindowSmoke")
@MainActor
struct PageWindowSmokeTests {
  private final class FakePresenter: PagePresenter {
    var shownPaths: [String] = []
    func showPage(at path: String) { shownPaths.append(path) }
  }

  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-kit-page-smoke-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    return dir
  }

  /// Poll `condition` on the main actor every 50 ms so WebKit and FileWatch main-queue
  /// callbacks run between checks.
  private func eventually(within seconds: Double = 5.0, _ condition: () -> Bool) async -> Bool {
    let polls = Int(seconds / 0.05)
    for _ in 0..<polls {
      if condition() { return true }
      try? await Task.sleep(for: .milliseconds(50))
    }
    return condition()
  }

  private func strictCSPHTML(version: String) -> String {
    """
    <!doctype html>
    <html>
    <head>
      <meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy"
        content="default-src 'none'; style-src 'unsafe-inline'">
      <title>Status \(version)</title>
    </head>
    <body>
      <input type="radio" name="tab" id="tab-1" checked>
      <input type="radio" name="tab" id="tab-2">
      <p id="ver">\(version)</p>
    </body>
    </html>
    """
  }

  private func evalBool(_ script: String, in webView: WKWebView?) async -> Bool {
    var resultValue = false
    var done = false
    webView?.callAsyncJavaScript(
      script, arguments: [:], in: nil, in: .defaultClient
    ) { result in
      MainActor.assumeIsolated {
        if case .success(let val) = result, let flag = val as? Bool {
          resultValue = flag
        }
        done = true
      }
    }
    #expect(await eventually { done })
    return resultValue
  }

  @Test("MenuActions.open routes HTML to presenter and non-HTML to externalOpener")
  func menuActionsRouting() {
    let savedPresenter = MenuActions.presenter
    let savedOpener = MenuActions.externalOpener
    defer {
      MenuActions.presenter = savedPresenter
      MenuActions.externalOpener = savedOpener
    }

    let fake = FakePresenter()
    var externalURLs: [URL] = []
    MenuActions.presenter = fake
    MenuActions.externalOpener = { externalURLs.append($0) }

    MenuActions.open("/tmp/status.html")
    MenuActions.open("/tmp/agent.log")
    MenuActions.open("/tmp/FINDING.md")

    #expect(fake.shownPaths == ["/tmp/status.html"])
    #expect(externalURLs.map(\.lastPathComponent) == ["agent.log", "FINDING.md"])
  }

  @Test(
    "PageWindowController loads strict-CSP HTML, toggles Dock policy, and preserves radio tabs",
    .timeLimit(.minutes(1))
  )
  func liveLoadDockPolicyAndAtomicReload() async throws {
    _ = NSApplication.shared
    let dir = try makeTempDir()
    defer { try? FileManager.default.removeItem(at: dir) }

    let pageURL = dir.appendingPathComponent("status.html")
    try strictCSPHTML(version: "V1").write(to: pageURL, atomically: true, encoding: .utf8)

    var policies: [DockPolicy] = []
    var externals: [URL] = []
    let controller = PageWindowController(
      appName: "SmokeApp",
      debounceSeconds: 0.05,
      setDockPolicy: { policies.append($0) },
      openExternal: { externals.append($0) }
    )
    defer { controller.closeWindow() }

    var loads = 0
    controller.onLoadFinished = { loads += 1 }
    controller.showPage(at: pageURL.path)

    #expect(policies == [.regular])
    #expect(await eventually { loads >= 1 })
    #expect(
      controller.webView?.configuration.defaultWebpagePreferences.allowsContentJavaScript == false
    )
    #expect(controller.window?.title == "SmokeApp: Status V1")

    #expect(
      await evalBool(
        "document.getElementById('tab-2').checked = true; return true;", in: controller.webView
      )
    )

    try strictCSPHTML(version: "V2").write(to: pageURL, atomically: true, encoding: .utf8)
    #expect(await eventually { loads >= 2 })
    #expect(controller.window?.title == "SmokeApp: Status V2")
    #expect(
      await evalBool("return document.getElementById('tab-2').checked;", in: controller.webView)
    )

    let firstWindow = controller.window
    controller.showPage(at: pageURL.path)
    #expect(controller.window === firstWindow)
    #expect(policies == [.regular])

    controller.closeWindow()
    #expect(policies == [.regular, .accessory])
    #expect(externals.isEmpty)
  }

  @Test(
    "PageWindowController shows placeholder when file is missing and loads once it appears",
    .timeLimit(.minutes(1))
  )
  func missingFileThenAppears() async throws {
    _ = NSApplication.shared
    let dir = try makeTempDir()
    defer { try? FileManager.default.removeItem(at: dir) }

    let pageURL = dir.appendingPathComponent("status.html")
    let controller = PageWindowController(
      appName: "SmokeApp",
      debounceSeconds: 0.05,
      setDockPolicy: { _ in },
      openExternal: { _ in }
    )
    defer { controller.closeWindow() }

    var loads = 0
    controller.onLoadFinished = { loads += 1 }
    controller.showPage(at: pageURL.path)

    #expect(controller.placeholderView?.isHidden == false)
    #expect(controller.webView?.isHidden == true)

    try "<!doctype html><html><head><title>Ready</title></head><body>ok</body></html>"
      .write(to: pageURL, atomically: true, encoding: .utf8)

    #expect(await eventually { loads >= 1 })
    #expect(controller.placeholderView?.isHidden == true)
    #expect(controller.webView?.isHidden == false)
    #expect(controller.window?.title == "SmokeApp: Ready")
  }

  private func writeLinkFixture(in root: URL) throws -> URL {
    let dirA = root.appendingPathComponent("dash", isDirectory: true)
    let subDir = dirA.appendingPathComponent("sub", isDirectory: true)
    let dirB = root.appendingPathComponent("agent", isDirectory: true)
    for folder in [subDir, dirB] {
      try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }
    let pageA = dirA.appendingPathComponent("index.html")
    let subPage = subDir.appendingPathComponent("detail.html")
    let pageB = dirB.appendingPathComponent("index.html")
    let noteFile = root.appendingPathComponent("open.md")
    try "# Notes".write(to: noteFile, atomically: true, encoding: .utf8)
    try "<!doctype html><html><head><title>Agent</title></head><body>agent</body></html>"
      .write(to: pageB, atomically: true, encoding: .utf8)
    let subHTML = """
      <!doctype html>
      <html><head><title>Detail</title></head><body>
        <a id="other" href="../../agent/index.html">agent</a>
      </body></html>
      """
    try subHTML.write(to: subPage, atomically: true, encoding: .utf8)
    let htmlA = """
      <!doctype html>
      <html><head><title>Dashboard</title></head><body>
        <a id="ext" href="https://example.com">ext</a>
        <a id="md" href="../open.md">md</a>
        <a id="sub" href="sub/detail.html">detail</a>
      </body></html>
      """
    try htmlA.write(to: pageA, atomically: true, encoding: .utf8)
    return pageA
  }

  @Test(
    "Navigation routes in-root HTML, cross-folder HTML, and external links",
    .timeLimit(.minutes(1))
  )
  func liveLinkRouting() async throws {
    _ = NSApplication.shared
    let root = try makeTempDir()
    defer { try? FileManager.default.removeItem(at: root) }
    let pageA = try writeLinkFixture(in: root)

    var externals: [URL] = []
    let controller = PageWindowController(
      appName: "SmokeApp",
      debounceSeconds: 0.05,
      setDockPolicy: { _ in },
      openExternal: { externals.append($0) }
    )
    defer { controller.closeWindow() }

    var loads = 0
    controller.onLoadFinished = { loads += 1 }
    controller.showPage(at: pageA.path)
    #expect(await eventually { loads >= 1 })

    _ = try await controller.webView?.evaluateJavaScript("document.getElementById('ext').click();")
    #expect(
      await eventually {
        externals.contains {
          $0.absoluteString == "https://example.com/" || $0.absoluteString == "https://example.com"
        }
      }
    )

    _ = try await controller.webView?.evaluateJavaScript("document.getElementById('md').click();")
    #expect(await eventually { externals.contains { $0.lastPathComponent == "open.md" } })

    _ = try await controller.webView?.evaluateJavaScript("document.getElementById('sub').click();")
    #expect(await eventually { loads >= 2 })
    #expect(controller.window?.title == "SmokeApp: Detail")

    _ = try await controller.webView?.evaluateJavaScript(
      "document.getElementById('other').click();"
    )
    #expect(await eventually { loads >= 3 })
    #expect(controller.window?.title == "SmokeApp: Agent")
  }
}
