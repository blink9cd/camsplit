// Single per-app WKWebView window with compact Back/Forward/Reload toolbar, FileWatch
// auto-reload (preserving scroll and checked CSS radio tabs), missing-file empty state,
// and Dock icon toggling while open.
//
// Excluded from coverage as a real-host AppKit/WebKit seam; proven live by
// MenubarKitViewsSmokeTests.
import AppKit
import Foundation
import MenubarKitCore
import WebKit

/// One status-page window per tray app, built once in the kit and inherited by every tray.
@MainActor
public final class PageWindowController: NSObject, PagePresenter {
  /// Shared per-process instance used by `MenuActions.open`.
  public static let shared = PageWindowController()
  /// Default debounce interval before checking a changed folder for HTML updates.
  public static let reloadDebounceSeconds: Double = 0.25

  private enum ToolbarID {
    static let bar = NSToolbar.Identifier("MenubarKitPageToolbar")
    static let back = NSToolbarItem.Identifier("MenubarKitPageBack")
    static let forward = NSToolbarItem.Identifier("MenubarKitPageForward")
    static let reload = NSToolbarItem.Identifier("MenubarKitPageReload")
  }

  private struct ToolbarSpec {
    let symbol: String
    let label: String
    let action: Selector
  }

  private static let defaultSize = NSSize(width: 1080, height: 760)
  private static let minSize = NSSize(width: 640, height: 440)
  private static let autosaveName = NSWindow.FrameAutosaveName("MenubarKitStatusWindow")

  private let setDockPolicy: ActivationPolicySetter
  private let openExternal: ExternalOpener
  private let appName: String
  private let debounceSeconds: Double

  private var state = PageWindowState()
  private var reloadTracker = PageReloadTracker()
  private var readAccessRoot: URL?
  private var currentURL: URL?
  private var fileWatch: FileWatch?
  private var pendingReload: DispatchWorkItem?
  private var savedRestoreState: PageRestoreState?

  /// Exposed internally for `MenubarKitViewsSmokeTests`.
  internal private(set) var window: NSWindow?
  internal private(set) var webView: WKWebView?
  internal private(set) var placeholderView: NSView?
  internal var onLoadFinished: (@MainActor () -> Void)?

  private var backButton: NSButton?
  private var forwardButton: NSButton?

  /// Create a controller with optional overrides for tests.
  public init(
    appName: String? = nil,
    debounceSeconds: Double = PageWindowController.reloadDebounceSeconds,
    setDockPolicy: @escaping ActivationPolicySetter = LiveHostSeams.setDockPolicy,
    openExternal: @escaping ExternalOpener = LiveHostSeams.openExternal
  ) {
    self.appName =
      appName
      ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String)
      ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String)
      ?? ProcessInfo.processInfo.processName
    self.debounceSeconds = debounceSeconds
    self.setDockPolicy = setDockPolicy
    self.openExternal = openExternal
    super.init()
  }

  /// Open or focus the single status window on `path`.
  public func showPage(at path: String) {
    let url = URL(fileURLWithPath: path).standardizedFileURL
    let fingerprint = PageWindowSupport.fingerprint(of: url.path)
    let transition = state.open(path: url.path, fileExists: fingerprint != nil)
    if let policy = transition.dockPolicyChanged { setDockPolicy(policy) }
    let win = ensureWindow()
    PageWindowSupport.ensureMainMenu(
      target: self, reload: #selector(reloadPage(_:)), back: #selector(goBack(_:)),
      forward: #selector(goForward(_:))
    )
    load(url: url, fingerprint: fingerprint, preserveScroll: false)
    win.makeKeyAndOrderFront(nil)
    NSApplication.shared.activate(ignoringOtherApps: true)
  }

  /// Reload the currently displayed page, preserving scroll position and checked radio tabs.
  @objc public func reloadPage(_ sender: Any? = nil) {
    guard let url = currentURL else { return }
    let fingerprint = PageWindowSupport.fingerprint(of: url.path)
    if case .missing = state.fileAvailabilityChanged(exists: fingerprint != nil) {
      showPlaceholder(for: url.path)
      return
    }
    PageWindowSupport.captureRestoreState(in: webView) { [weak self] restore in
      guard let self, self.state.phase != .closed, self.currentURL == url else { return }
      self.savedRestoreState = restore
      self.load(url: url, fingerprint: fingerprint, preserveScroll: true)
    }
  }

  /// Navigate back in the web view's history.
  @objc public func goBack(_ sender: Any? = nil) { webView?.goBack() }

  /// Navigate forward in the web view's history.
  @objc public func goForward(_ sender: Any? = nil) { webView?.goForward() }

  /// Close the window programmatically (used by tests and Command-W).
  public func closeWindow() { window?.close() }
}

extension PageWindowController {
  private func ensureWindow() -> NSWindow {
    if let existing = window { return existing }
    let frame = NSRect(origin: .zero, size: Self.defaultSize)
    let config = WKWebViewConfiguration()
    config.websiteDataStore = .nonPersistent()
    config.defaultWebpagePreferences.allowsContentJavaScript = false
    let handler = WeakScriptMessageHandler { [weak self] href in
      self?.handleBridgedFileLink(href)
    }
    config.userContentController.add(
      handler, contentWorld: .defaultClient, name: PageWindowSupport.linkHandlerName
    )
    config.userContentController.addUserScript(PageWindowSupport.makeLinkBridgeScript())

    let view = WKWebView(frame: frame, configuration: config)
    view.navigationDelegate = self
    view.uiDelegate = self
    view.autoresizingMask = [.width, .height]

    let placeholder = PageWindowSupport.makePlaceholderView(frame: frame)
    let container = NSView(frame: frame)
    container.addSubview(view)
    container.addSubview(placeholder)

    let win = NSWindow(
      contentRect: frame,
      styleMask: [.titled, .closable, .miniaturizable, .resizable],
      backing: .buffered,
      defer: false
    )
    win.minSize = Self.minSize
    win.contentView = container
    win.isReleasedWhenClosed = false
    win.delegate = self
    win.toolbarStyle = .unifiedCompact
    let toolbar = NSToolbar(identifier: ToolbarID.bar)
    toolbar.delegate = self
    toolbar.displayMode = .iconOnly
    win.toolbar = toolbar
    if !win.setFrameUsingName(Self.autosaveName) { win.center() }
    win.setFrameAutosaveName(Self.autosaveName)

    self.webView = view
    self.placeholderView = placeholder
    self.window = win
    return win
  }

  private func handleBridgedFileLink(_ href: String) {
    guard let target = URL(string: href), let current = currentURL, let root = readAccessRoot else {
      return
    }
    switch PageLinkDecision.decide(target: target, current: current, readAccessRoot: root) {
    case .allowInPlace:
      webView?.loadFileURL(target, allowingReadAccessTo: root)
    case .reloadWithAccess(let nextURL):
      load(
        url: nextURL, fingerprint: PageWindowSupport.fingerprint(of: nextURL.path),
        preserveScroll: false
      )
    case .openExternal(let externalURL):
      openExternal(externalURL)
    case .cancel:
      break
    }
  }

  private func load(url: URL, fingerprint: FileFingerprint?, preserveScroll: Bool) {
    currentURL = url
    reloadTracker.reset(to: url.path, fingerprint: fingerprint)
    armWatch(for: url.path)
    window?.title = PageWindowTitle.format(appName: appName, pageTitle: nil, filePath: url.path)
    guard fingerprint != nil else {
      if !preserveScroll { savedRestoreState = nil }
      showPlaceholder(for: url.path)
      return
    }
    placeholderView?.isHidden = true
    webView?.isHidden = false
    let root = url.deletingLastPathComponent()
    readAccessRoot = root
    webView?.loadFileURL(url, allowingReadAccessTo: root)
    updateNavButtons()
  }

  private func showPlaceholder(for path: String) {
    webView?.isHidden = true
    placeholderView?.isHidden = false
    window?.title = PageWindowTitle.format(appName: appName, pageTitle: nil, filePath: path)
    updateNavButtons()
  }

  private func updateNavButtons() {
    backButton?.isEnabled = webView?.canGoBack ?? false
    forwardButton?.isEnabled = webView?.canGoForward ?? false
  }

  private func armWatch(for path: String) {
    fileWatch?.stop()
    let watch = FileWatch(file: path) { [weak self] in self?.scheduleFileCheck() }
    watch.start()
    fileWatch = watch
  }

  private func scheduleFileCheck() {
    pendingReload?.cancel()
    let work = DispatchWorkItem { [weak self] in
      MainActor.assumeIsolated { self?.handleWatchedFileEvent() }
    }
    pendingReload = work
    DispatchQueue.main.asyncAfter(deadline: .now() + debounceSeconds, execute: work)
  }

  private func handleWatchedFileEvent() {
    guard let path = currentURL?.path else { return }
    let fingerprint = PageWindowSupport.fingerprint(of: path)
    switch reloadTracker.observe(fingerprint) {
    case .none:
      return
    case .becameMissing:
      _ = state.fileAvailabilityChanged(exists: false)
      showPlaceholder(for: path)
    case .reload:
      _ = state.fileAvailabilityChanged(exists: true)
      reloadPage()
    }
  }
}

extension PageWindowController: NSWindowDelegate {
  public func windowWillClose(_ notification: Notification) {
    pendingReload?.cancel()
    pendingReload = nil
    fileWatch?.stop()
    fileWatch = nil
    currentURL = nil
    readAccessRoot = nil
    if let policy = state.close().dockPolicyChanged { setDockPolicy(policy) }
  }
}

extension PageWindowController: WKNavigationDelegate {
  public func webView(
    _ webView: WKWebView,
    decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void
  ) {
    guard let target = navigationAction.request.url else {
      decisionHandler(.cancel)
      return
    }
    // Allow our own programmatic loadFileURL calls and back/forward history steps.
    if navigationAction.navigationType == .other || navigationAction.navigationType == .backForward,
      target.isFileURL,
      let root = readAccessRoot,
      PageLinkDecision.decide(target: target, current: currentURL ?? target, readAccessRoot: root)
        == .allowInPlace
    {
      decisionHandler(.allow)
      return
    }
    guard let current = currentURL, let root = readAccessRoot else {
      decisionHandler(.cancel)
      return
    }
    switch PageLinkDecision.decide(target: target, current: current, readAccessRoot: root) {
    case .allowInPlace:
      decisionHandler(.allow)
    case .reloadWithAccess(let nextURL):
      decisionHandler(.cancel)
      load(
        url: nextURL, fingerprint: PageWindowSupport.fingerprint(of: nextURL.path),
        preserveScroll: false
      )
    case .openExternal(let externalURL):
      decisionHandler(.cancel)
      openExternal(externalURL)
    case .cancel:
      decisionHandler(.cancel)
    }
  }

  public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    let loadedPath = webView.url?.isFileURL == true ? webView.url?.standardizedFileURL : nil
    if let std = loadedPath, std.path != currentURL?.path {
      currentURL = std
      reloadTracker.reset(to: std.path, fingerprint: PageWindowSupport.fingerprint(of: std.path))
      armWatch(for: std.path)
    }
    updateNavButtons()
    if let restore = savedRestoreState {
      savedRestoreState = nil
      PageWindowSupport.applyRestoreState(restore, in: webView)
    }
    PageWindowSupport.readDocumentTitle(in: webView) { [weak self] docTitle in
      guard let self else { return }
      if let path = loadedPath?.path ?? self.currentURL?.path {
        self.window?.title = PageWindowTitle.format(
          appName: self.appName, pageTitle: docTitle, filePath: path
        )
      }
      self.onLoadFinished?()
    }
  }
}

extension PageWindowController: WKUIDelegate {
  public func webView(
    _ webView: WKWebView,
    createWebViewWith configuration: WKWebViewConfiguration,
    for navigationAction: WKNavigationAction,
    windowFeatures: WKWindowFeatures
  ) -> WKWebView? {
    // Handle target="_blank" without spawning a second window.
    guard let target = navigationAction.request.url, let current = currentURL,
      let root = readAccessRoot
    else { return nil }
    switch PageLinkDecision.decide(target: target, current: current, readAccessRoot: root) {
    case .allowInPlace, .reloadWithAccess:
      let std = target.standardizedFileURL
      load(
        url: std, fingerprint: PageWindowSupport.fingerprint(of: std.path), preserveScroll: false
      )
    case .openExternal(let externalURL):
      openExternal(externalURL)
    case .cancel:
      break
    }
    return nil
  }
}

extension PageWindowController: NSToolbarDelegate {
  public func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
    [ToolbarID.back, ToolbarID.forward, .flexibleSpace, ToolbarID.reload]
  }

  public func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
    [ToolbarID.back, ToolbarID.forward, .flexibleSpace, ToolbarID.reload]
  }

  public func toolbar(
    _ toolbar: NSToolbar,
    itemForItemIdentifier itemIdentifier: NSToolbarItem.Identifier,
    willBeInsertedIntoToolbar flag: Bool
  ) -> NSToolbarItem? {
    let spec: ToolbarSpec
    switch itemIdentifier {
    case ToolbarID.back:
      spec = ToolbarSpec(symbol: "chevron.backward", label: "Back", action: #selector(goBack(_:)))
    case ToolbarID.forward:
      spec = ToolbarSpec(
        symbol: "chevron.forward", label: "Forward", action: #selector(goForward(_:))
      )
    case ToolbarID.reload:
      spec = ToolbarSpec(
        symbol: "arrow.clockwise", label: "Reload", action: #selector(reloadPage(_:))
      )
    default:
      return nil
    }
    let image = NSImage(systemSymbolName: spec.symbol, accessibilityDescription: spec.label)
    let button = NSButton(image: image ?? NSImage(), target: self, action: spec.action)
    button.bezelStyle = .texturedRounded
    button.toolTip = spec.label
    if itemIdentifier == ToolbarID.back { backButton = button }
    if itemIdentifier == ToolbarID.forward { forwardButton = button }
    let item = NSToolbarItem(itemIdentifier: itemIdentifier)
    item.view = button
    item.label = spec.label
    return item
  }
}
