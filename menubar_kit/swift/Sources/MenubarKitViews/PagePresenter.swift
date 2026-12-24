// The presentation seam: today backed by PageWindowController (WKWebView); a future
// native status.json window plugs into this same protocol.
//
// Excluded from coverage as a real-host seam; exercised live by MenubarKitViewsSmokeTests.
import AppKit
import Darwin
import Foundation
import MenubarKitCore
import WebKit

/// Presents a tray's status page inside the app.
@MainActor
public protocol PagePresenter: AnyObject {
  /// Open or focus the tray's status window showing the HTML file at `path`.
  func showPage(at path: String)
}

/// Injectable AppKit activation-policy seam so smoke tests verify Dock toggling without
/// mutating the test runner's real activation policy.
public typealias ActivationPolicySetter = @MainActor (DockPolicy) -> Void

/// Injectable external URL/file opener seam so smoke tests verify browser and default-app
/// handoffs without launching real apps.
public typealias ExternalOpener = @MainActor (URL) -> Void

/// Default live activation-policy and external-opener implementations.
@MainActor
public enum LiveHostSeams {
  /// Switch the app's macOS activation policy between menu-bar-only and Dock-visible.
  public static func setDockPolicy(_ policy: DockPolicy) {
    let appPolicy: NSApplication.ActivationPolicy = (policy == .regular) ? .regular : .accessory
    NSApplication.shared.setActivationPolicy(appPolicy)
  }

  /// Hand `url` to macOS to open in its default app or browser.
  public static func openExternal(_ url: URL) {
    NSWorkspace.shared.open(url)
  }
}

/// Snapshot of scroll position and checked CSS radio tabs preserved across page reloads.
internal struct PageRestoreState {
  let scrollX: Double
  let scrollY: Double
  let checkedRadioIDs: [String]
}

/// Weak bridge for `WKScriptMessageHandler` so `WKUserContentController` does not retain
/// `PageWindowController`.
@MainActor
internal final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
  private let onMessage: @MainActor (String) -> Void

  init(onMessage: @escaping @MainActor (String) -> Void) {
    self.onMessage = onMessage
    super.init()
  }

  func userContentController(
    _ userContentController: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    guard let href = message.body as? String else { return }
    onMessage(href)
  }
}

/// Helpers for file stat fingerprinting, JS state preservation, link capture, and placeholder UI.
@MainActor
internal enum PageWindowSupport {
  /// Script message channel used to forward local `file://` anchor clicks to Swift before
  /// WebKit's cross-directory `file://` security origin silently drops them.
  static let linkHandlerName = "menubarKitLink"

  /// User script injected into `.defaultClient` (unaffected by page CSP) to forward `file://`
  /// link clicks so `PageLinkDecision` can route cross-folder HTML and non-HTML files.
  static func makeLinkBridgeScript() -> WKUserScript {
    let source = """
      document.addEventListener('click', (event) => {
        const el = event.target;
        const link = el && el.closest ? el.closest('a[href]') : null;
        if (!link || !link.href || !link.href.startsWith('file://')) return;
        const cur = window.location.href.split('#')[0];
        const dst = link.href.split('#')[0];
        if (link.href.includes('#') && dst === cur) return;
        event.preventDefault();
        window.webkit.messageHandlers.\(linkHandlerName).postMessage(link.href);
      }, true);
      """
    return WKUserScript(
      source: source,
      injectionTime: .atDocumentStart,
      forMainFrameOnly: true,
      in: .defaultClient
    )
  }

  static func fingerprint(of path: String) -> FileFingerprint? {
    var info = stat()
    guard stat(path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { return nil }
    return FileFingerprint(
      inode: UInt64(info.st_ino),
      mtimeSeconds: Int64(info.st_mtimespec.tv_sec),
      mtimeNanos: Int64(info.st_mtimespec.tv_nsec),
      size: Int64(info.st_size)
    )
  }

  static func makePlaceholderView(frame: NSRect) -> NSView {
    let view = NSView(frame: frame)
    view.isHidden = true
    view.autoresizingMask = [.width, .height]
    let title = NSTextField(labelWithString: MenuWords.noPageYet)
    title.font = NSFont.systemFont(ofSize: 16, weight: .medium)
    title.textColor = .secondaryLabelColor
    title.alignment = .center
    title.translatesAutoresizingMaskIntoConstraints = false
    view.addSubview(title)
    NSLayoutConstraint.activate([
      title.centerXAnchor.constraint(equalTo: view.centerXAnchor),
      title.centerYAnchor.constraint(equalTo: view.centerYAnchor),
    ])
    return view
  }

  static func captureRestoreState(
    in webView: WKWebView?, completion: @escaping @MainActor (PageRestoreState?) -> Void
  ) {
    guard let webView, !webView.isHidden else {
      completion(nil)
      return
    }
    let script = """
      const ids = Array.from(document.querySelectorAll('input[type="radio"]:checked'))
        .map(el => el.id).filter(Boolean);
      return { x: window.scrollX, y: window.scrollY, ids };
      """
    webView.callAsyncJavaScript(script, arguments: [:], in: nil, in: .defaultClient) { result in
      MainActor.assumeIsolated {
        guard case .success(let value) = result,
          let dict = value as? [String: Any],
          let scrollX = (dict["x"] as? NSNumber)?.doubleValue,
          let scrollY = (dict["y"] as? NSNumber)?.doubleValue,
          let ids = dict["ids"] as? [String]
        else {
          completion(nil)
          return
        }
        completion(PageRestoreState(scrollX: scrollX, scrollY: scrollY, checkedRadioIDs: ids))
      }
    }
  }

  static func applyRestoreState(_ restore: PageRestoreState, in webView: WKWebView) {
    let script = """
      for (const id of ids) { const el = document.getElementById(id); if (el) el.checked = true; }
      window.scrollTo(x, y);
      """
    let args: [String: Any] = [
      "ids": restore.checkedRadioIDs, "x": restore.scrollX, "y": restore.scrollY,
    ]
    webView.callAsyncJavaScript(script, arguments: args, in: nil, in: .defaultClient) { _ in }
  }

  static func readDocumentTitle(
    in webView: WKWebView, completion: @escaping @MainActor (String?) -> Void
  ) {
    webView.callAsyncJavaScript(
      "return document.title;", arguments: [:], in: nil, in: .defaultClient
    ) { result in
      MainActor.assumeIsolated {
        if case .success(let value) = result, let title = value as? String {
          completion(title)
        } else {
          completion(webView.title)
        }
      }
    }
  }

  static func ensureMainMenu(
    target: AnyObject, reload: Selector, back: Selector, forward: Selector
  ) {
    let app = NSApplication.shared
    let main = app.mainMenu ?? NSMenu()
    if !main.items.contains(where: { $0.title == "File" }) {
      let item = NSMenuItem(title: "File", action: nil, keyEquivalent: "")
      let menu = NSMenu(title: "File")
      menu.addItem(
        NSMenuItem(title: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
      )
      item.submenu = menu
      main.addItem(item)
    }
    if !main.items.contains(where: { $0.title == "View" }) {
      let item = NSMenuItem(title: "View", action: nil, keyEquivalent: "")
      let menu = NSMenu(title: "View")
      for (title, action) in [("Reload", reload), ("Back", back), ("Forward", forward)] {
        let key = title == "Reload" ? "r" : (title == "Back" ? "[" : "]")
        let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
        entry.target = target
        menu.addItem(entry)
      }
      item.submenu = menu
      main.addItem(item)
    }
    if app.mainMenu == nil { app.mainMenu = main }
  }
}
