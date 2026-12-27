// The app's one window: a web view showing the client's page from the bundle's web folder.
//
// Excluded from coverage as a real-host seam: it builds an NSWindow and a WKWebView and wires
// WebKit's callbacks. PageAppLiveTests proves the message round trip through a real web view.
import AppKit
import PageAppCore
import WebKit

/// The presentation style of a page window.
public enum WindowStyle: Sendable {
  /// The app's primary document window.
  case main
  /// The separate Settings window.
  case settings
}

/// One window holding a `WKWebView` over the page in `webRoot`.
///
/// The web view keeps no data between launches (a non-persistent store) and serves the page
/// as `page-app://app/` through ``PageSchemeHandler``, which reads files from `webRoot` only.
/// No frame may navigate anywhere but that scheme and host, `file:` included, and the main
/// frame nowhere but the page's entry point. That is navigation only: the page's network
/// reach is set by its Content-Security-Policy, the one every response carries as a header
/// and any narrower meta policy of its own, which admits nothing but the page's origin and
/// `data:` images. (A `file://` page cannot run its module scripts in WebKit: its origin is
/// opaque, and modules are fetched in CORS mode.) Messages posted to
/// `window.webkit.messageHandlers.pageApp` from the page's own main frame and origin reach
/// `onMessage`; ``deliver(_:)`` calls the page's `pageApp.receive` with JSON text.
@MainActor
public final class PageWindow: NSObject, WKNavigationDelegate {
  /// The message handler's name, as the page addresses it.
  public static let handlerName = "pageApp"
  /// The main window's size when it first opens, and the smallest it may become.
  static let initialSize = NSSize(width: 1180, height: 820)
  static let minimumSize = NSSize(width: 820, height: 600)
  /// The Settings window's size when it first opens, and the smallest it may become.
  static let settingsInitialSize = NSSize(width: 620, height: 620)
  static let settingsMinimumSize = NSSize(width: 480, height: 440)
  /// Maximum number of pre-load deliveries kept in memory before the oldest is dropped.
  static let maxPendingDeliveries = 64

  /// The window.
  public let window: NSWindow
  /// The web view filling it.
  let webView: WKWebView
  /// The window's presentation style.
  private let style: WindowStyle
  /// How long one wait for `pageApp.receive` lasts, and the pause between its questions. A
  /// busy Mac runs the page's scripts late, so the wait is a generous one.
  var readyLimitSeconds = 60.0
  private static let readyPause = Duration.milliseconds(50)
  /// Whether the page has a `pageApp.receive` to call; `typeof` never throws for a name the
  /// page has not defined yet.
  private static let readyScript =
    "typeof pageApp !== 'undefined' && typeof pageApp.receive === 'function'"
  /// Where the current page load stands; only a `ready` page is handed anything.
  private enum Stage { case loading, finished, ready }
  private var stage = Stage.loading
  /// The running wait for the page's `pageApp.receive`, if there is one.
  private var readyWait: Task<Void, any Error>?
  /// JSON payloads queued by ``deliver(_:)`` before the page was ready.
  private var pendingDeliveries: [String] = []
  /// Called with each URL the page tried to leave its folder for, after it was refused.
  public var navigationRefused: (@MainActor (URL) -> Void)?

  /// A window titled `title` over the page in `webRoot`, styled according to `style`, posting
  /// each message's body to `onMessage`, and optionally routing native file URL drops to
  /// `onFileDrop`.
  public init(
    title: String, webRoot: URL, style: WindowStyle = .main,
    onFileDrop: (@MainActor ([String]) -> Void)? = nil,
    onMessage: @escaping @MainActor (Any) -> Void
  ) {
    self.style = style
    let size = style == .settings ? Self.settingsInitialSize : Self.initialSize
    let minSize = style == .settings ? Self.settingsMinimumSize : Self.minimumSize
    let mask: NSWindow.StyleMask =
      style == .settings
      ? [.titled, .closable, .resizable]
      : [.titled, .closable, .miniaturizable, .resizable]
    let autosave = style == .settings ? "PageAppSettingsWindow" : "PageAppWindow"

    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    configuration.setURLSchemeHandler(
      PageSchemeHandler(webRoot: webRoot), forURLScheme: PageScheme.scheme)
    // The content controller keeps its handler strongly; the relay holds only the closure,
    // so the window and the controller do not keep each other alive.
    configuration.userContentController.add(
      MessageRelay(onMessage), name: Self.handlerName)
    webView = WKWebView(
      frame: NSRect(origin: .zero, size: size), configuration: configuration)
    window = NSWindow(
      contentRect: NSRect(origin: .zero, size: size),
      styleMask: mask, backing: .buffered,
      defer: false)
    super.init()
    webView.navigationDelegate = self
    window.title = title
    window.contentMinSize = minSize
    // Closing hides the window: the page and its state stay, and the Dock icon reopens it.
    window.isReleasedWhenClosed = false
    if let onFileDrop {
      webView.unregisterDraggedTypes()
      let host = FileDropHostView(frame: NSRect(origin: .zero, size: size), onFileDrop: onFileDrop)
      webView.autoresizingMask = [.width, .height]
      host.addSubview(webView)
      host.highlightOverlay.frame = host.bounds
      host.addSubview(host.highlightOverlay, positioned: .above, relativeTo: webView)
      window.contentView = host
    } else {
      window.contentView = webView
    }
    window.center()
    window.setFrameAutosaveName(autosave)
  }

  /// Load the page's entry URL through its own scheme (or an explicit `url` when given).
  public func load(url: URL? = nil) {
    stopWaiting(at: .loading)
    let target = url ?? (style == .settings ? PageScheme.settingsURL : PageScheme.indexURL)
    webView.load(URLRequest(url: target))
  }

  /// Hand `json`, one JSON text from PageAppCore, to the page's `pageApp.receive`.
  ///
  /// The text arrives as one string, for the page to parse with `JSON.parse`
  /// (``receiveScript(_:)``). It is never spliced in as an object literal: JSON text read as
  /// JavaScript is not the same value, since a literal's `__proto__` key sets the object's
  /// prototype where `JSON.parse` makes it an own property. Messages sent before the page is
  /// ready (loaded, with its `pageApp.receive` set up) are buffered in order (up to
  /// ``maxPendingDeliveries``) and handed over once it is.
  public func deliver(_ json: String) {
    guard stage == .ready else {
      if pendingDeliveries.count >= Self.maxPendingDeliveries {
        pendingDeliveries.removeFirst()
      }
      pendingDeliveries.append(json)
      // An earlier wait may have ended with no answer; what was just sent asks again.
      if stage == .finished, readyWait == nil { waitUntilReady() }
      return
    }
    hand(json)
  }

  /// Run `pageApp.receive` with `json`, logging a page that refused it (never its content).
  private func hand(_ json: String) {
    webView.evaluateJavaScript(receiveScript(json)) { _, error in
      if error != nil { NSLog("page-app: the page did not take a message") }
    }
  }

  public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    stopWaiting(at: .finished)
    waitUntilReady()
  }

  /// End any running wait, the page load now standing at `stage`.
  private func stopWaiting(at stage: Stage) {
    readyWait?.cancel()
    readyWait = nil
    self.stage = stage
  }

  /// Hand over the queue once the page has set up `pageApp.receive`.
  ///
  /// WebKit can report a page finished before its module script has run, and a message handed
  /// over then is lost for good: the call throws, and nothing sends it again. So the page is
  /// asked until it is ready. A page that is not within `readyLimitSeconds` keeps its queue,
  /// and the next delivery asks again.
  private func waitUntilReady() {
    let deadline = ProcessInfo.processInfo.systemUptime + readyLimitSeconds
    readyWait = Task { [weak self] in
      while true {
        // Weak between questions, so a wait does not keep a dropped window alive.
        guard let webView = self?.webView else { return }
        let ready = (try? await webView.evaluateJavaScript(Self.readyScript)) as? Bool
        // A wait that was ended (a new load, say) must not speak for the page now loading.
        try Task.checkCancellation()
        guard let self else { return }
        if ready == true { return self.handOverQueue() }
        if ProcessInfo.processInfo.systemUptime >= deadline {
          NSLog("page-app: the page loaded but was not ready for messages in time")
          self.readyWait = nil
          return
        }
        try await Task.sleep(for: Self.readyPause)
      }
    }
  }

  /// Mark the page ready and hand it everything queued, in order.
  private func handOverQueue() {
    stopWaiting(at: .ready)
    let queued = pendingDeliveries
    pendingDeliveries.removeAll()
    queued.forEach(hand)
  }

  public func webView(
    _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
  ) {
    let request = navigationAction.request
    let url = request.url
    // No target frame means a new window, which would be a main frame of its own.
    let mainFrame = navigationAction.targetFrame?.isMainFrame ?? true
    if pageNavigationAllowed(request, isMainFrame: mainFrame) {
      decisionHandler(.allow)
    } else {
      decisionHandler(.cancel)
      if let url { navigationRefused?(url) }
    }
  }
}

/// Forwards each `pageApp` message's body from the page's own main frame to a closure.
@MainActor
private final class MessageRelay: NSObject, WKScriptMessageHandler {
  private let onMessage: @MainActor (Any) -> Void

  init(_ onMessage: @escaping @MainActor (Any) -> Void) {
    self.onMessage = onMessage
  }

  func userContentController(
    _ userContentController: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    // Only the page itself speaks for the app: not a frame inside it, and not a main frame
    // of any other origin.
    let frame = message.frameInfo
    guard frame.isMainFrame,
      PageScheme.isPageOrigin(
        protocol: frame.securityOrigin.protocol, host: frame.securityOrigin.host)
    else { return }
    onMessage(message.body)
  }
}

/// Non-interactive overlay drawing the file-drop highlight border above the web view.
@MainActor
final class DragHighlightOverlayView: NSView {
  override init(frame: NSRect) {
    super.init(frame: frame)
    wantsLayer = true
    autoresizingMask = [.width, .height]
    isHidden = true
  }

  @available(*, unavailable)
  required init?(coder: NSCoder) {
    fatalError("init(coder:) has not been implemented")
  }

  override func hitTest(_ point: NSPoint) -> NSView? {
    nil
  }
}

/// Content view wrapper accepting AppKit `.fileURL` drags and delivering raw filesystem paths.
@MainActor
final class FileDropHostView: NSView {
  private let onFileDrop: @MainActor ([String]) -> Void
  /// Non-interactive overlay added above the web view to draw the drag-hover border.
  let highlightOverlay: DragHighlightOverlayView
  /// Whether a file drag is currently hovering over the view.
  private(set) var isDragHighlighted = false

  init(frame: NSRect, onFileDrop: @escaping @MainActor ([String]) -> Void) {
    self.onFileDrop = onFileDrop
    self.highlightOverlay = DragHighlightOverlayView(frame: NSRect(origin: .zero, size: frame.size))
    super.init(frame: frame)
    registerForDraggedTypes([.fileURL])
  }

  @available(*, unavailable)
  required init?(coder: NSCoder) {
    fatalError("init(coder:) has not been implemented")
  }

  override func draggingEntered(_ sender: any NSDraggingInfo) -> NSDragOperation {
    let hasFiles = !Self.filePaths(from: sender.draggingPasteboard).isEmpty
    setDragHighlighted(hasFiles)
    return hasFiles ? .copy : []
  }

  override func draggingExited(_ sender: (any NSDraggingInfo)?) {
    setDragHighlighted(false)
  }

  override func draggingEnded(_ sender: any NSDraggingInfo) {
    setDragHighlighted(false)
  }

  override func performDragOperation(_ sender: any NSDraggingInfo) -> Bool {
    setDragHighlighted(false)
    let paths = Self.filePaths(from: sender.draggingPasteboard)
    guard !paths.isEmpty else { return false }
    onFileDrop(paths)
    return true
  }

  override func concludeDragOperation(_ sender: (any NSDraggingInfo)?) {
    setDragHighlighted(false)
  }

  private func setDragHighlighted(_ highlighted: Bool) {
    isDragHighlighted = highlighted
    highlightOverlay.wantsLayer = true
    highlightOverlay.layer?.borderWidth = highlighted ? 3 : 0
    highlightOverlay.layer?.borderColor = highlighted ? NSColor.controlAccentColor.cgColor : nil
    highlightOverlay.isHidden = !highlighted
  }

  private static func filePaths(from pasteboard: NSPasteboard) -> [String] {
    let options: [NSPasteboard.ReadingOptionKey: Any] = [.urlReadingFileURLsOnly: true]
    guard
      let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: options) as? [URL]
    else { return [] }
    return urls.filter(\.isFileURL).map(\.path)
  }
}
