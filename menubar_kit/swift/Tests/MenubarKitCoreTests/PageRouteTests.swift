import Foundation
import MenubarKitCore
import Testing

@Suite("PageRoute")
struct PageRouteTests {
  @Test("classify routes html and htm case-insensitively to inAppHTML")
  func classifyHTML() {
    #expect(PageOpenRoute.classify(path: "/tmp/status.html") == .inAppHTML)
    #expect(PageOpenRoute.classify(path: "/tmp/INDEX.HTM") == .inAppHTML)
    #expect(PageOpenRoute.classify(path: "/tmp/leads.Html") == .inAppHTML)
  }

  @Test("classify routes non-HTML files to external")
  func classifyNonHTML() {
    #expect(PageOpenRoute.classify(path: "/tmp/agent.log") == .external)
    #expect(PageOpenRoute.classify(path: "/tmp/FINDING.md") == .external)
    #expect(PageOpenRoute.classify(path: "/tmp/noext") == .external)
  }

  @Test("decide allows same-file fragment anchor in place")
  func sameFileAnchor() throws {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/status.html")
    let target = try #require(URL(string: "file:///tmp/state/status.html#findings"))
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: root)
        == .allowInPlace
    )
  }

  @Test("decide allows local html inside readAccessRoot in place")
  func inRootLocalHTML() {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/status.html")
    let target = URL(fileURLWithPath: "/tmp/state/coverage/app/index.html")
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: root)
        == .allowInPlace
    )
    let fsRoot = URL(fileURLWithPath: "/", isDirectory: true)
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: fsRoot)
        == .allowInPlace
    )
  }

  @Test("decide reloads cross-root local html with new read access")
  func crossRootLocalHTML() {
    let root = URL(fileURLWithPath: "/tmp/project_dashboard", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/project_dashboard/index.html")
    let target = URL(fileURLWithPath: "/tmp/project_dashboard/../agent_status/index.html")
    let expected = URL(fileURLWithPath: "/tmp/agent_status/index.html")
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: root)
        == .reloadWithAccess(expected)
    )
  }

  @Test("decide does not confuse sibling directory sharing a string prefix with readAccessRoot")
  func siblingPrefixNotInsideRoot() {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/status.html")
    let target = URL(fileURLWithPath: "/tmp/state-other/index.html")
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: root)
        == .reloadWithAccess(target)
    )
  }

  @Test("decide opens non-HTML local files externally")
  func localNonHTML() {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/status.html")
    let target = URL(fileURLWithPath: "/tmp/docs/open.md")
    #expect(
      PageLinkDecision.decide(target: target, current: current, readAccessRoot: root)
        == .openExternal(target)
    )
  }

  @Test("decide opens http and https URLs externally")
  func externalWebLinks() throws {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/sweep.html")
    let httpsURL = try #require(URL(string: "https://example.com/item"))
    let httpURL = try #require(URL(string: "http://example.com/item"))
    #expect(
      PageLinkDecision.decide(target: httpsURL, current: current, readAccessRoot: root)
        == .openExternal(httpsURL)
    )
    #expect(
      PageLinkDecision.decide(target: httpURL, current: current, readAccessRoot: root)
        == .openExternal(httpURL)
    )
  }

  @Test("decide cancels unknown, unsafe, or schemeless URLs")
  func unknownSchemeCanceled() throws {
    let root = URL(fileURLWithPath: "/tmp/state", isDirectory: true)
    let current = URL(fileURLWithPath: "/tmp/state/status.html")
    let jsURL = try #require(URL(string: "javascript:alert(1)"))
    let customURL = try #require(URL(string: "custom-app://open"))
    let schemelessURL = try #require(URL(string: "relative/page.html"))
    #expect(
      PageLinkDecision.decide(target: jsURL, current: current, readAccessRoot: root) == .cancel
    )
    #expect(
      PageLinkDecision.decide(target: customURL, current: current, readAccessRoot: root) == .cancel
    )
    #expect(
      PageLinkDecision.decide(target: schemelessURL, current: current, readAccessRoot: root)
        == .cancel
    )
  }
}
