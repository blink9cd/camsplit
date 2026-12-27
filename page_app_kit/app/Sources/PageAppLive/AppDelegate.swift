// The app itself: a regular Dock app with one window over the client's page.
//
// Excluded from coverage as a real-host seam: it reads the bundle's resources and wires
// AppKit's events to the window, the menus, and the bridge. What a message means is
// PageAppCore's, tested there; the bridge, the window, and the request files are proven by
// PageAppLiveTests.
import AppKit
import PageAppCore

/// The app's delegate: reads the baked settings, opens the page's window, builds the menus,
/// and stops a running backend action when the app quits.
@MainActor
public final class AppDelegate: NSObject, NSApplicationDelegate {
  private var page: PageWindow?
  private var settingsPage: PageWindow?
  private var bridge: BridgeHandler?
  private var menus: MenuBuilder?
  /// File URLs delivered via `application(_:open:)` before launch finishes.
  private var pendingOpenURLs: [URL] = []

  override public init() {
    super.init()
  }

  /// A regular app, with a Dock icon and a menu bar, even when started outside a bundle.
  public func applicationWillFinishLaunching(_ notification: Notification) {
    NSApp.setActivationPolicy(.regular)
  }

  public func applicationDidFinishLaunching(_ notification: Notification) {
    switch SettingsFile.load() {
    case .failure(let problem):
      Self.refuse(problem.message)
    case .success(let settings):
      open(settings)
    }
  }

  /// Build the window, the bridge, and the menus over `settings`, and load the page.
  private func open(_ settings: AppSettings) {
    // The page sits beside the settings file the seal check vouched for, in the same
    // sealed resources folder.
    guard
      let settingsFile = Bundle.main.url(
        forResource: SettingsTrust.resourceName, withExtension: nil),
      let requestFolder = RequestFiles.defaultFolder(name: settings.name)
    else { return Self.refuse("The app's folders could not be found; reinstall it.") }
    let web = settingsFile.deletingLastPathComponent()
      .appendingPathComponent(SettingsTrust.webFolder, isDirectory: true)
    // The window's handler needs the bridge, and the bridge's replies need the windows.
    var late: BridgeHandler?
    let onFileDrop: (@MainActor ([String]) -> Void)? =
      settings.documentKind == "file"
      ? { @MainActor paths in _ = late?.handleFileDrop(paths, source: .window) } : nil
    let page = PageWindow(
      title: settings.displayName, webRoot: web, onFileDrop: onFileDrop
    ) {
      late?.handle($0, from: .main)
    }
    let settingsPage: PageWindow? =
      if settings.settingsMenu {
        PageWindow(title: "Settings", webRoot: web, style: .settings) {
          late?.handle($0, from: .settings)
        }
      } else {
        nil
      }
    let recents = RecentFolders(defaults: .standard)
    let handler = makeBridge(
      settings: settings, requestFolder: requestFolder, recents: recents,
      page: page, settingsPage: settingsPage)
    late = handler
    let menus = makeMenuBuilder(
      settings: settings, handler: handler, recents: recents, settingsPage: settingsPage)
    handler.recentsChanged = { [weak menus] in menus?.updateRecents(recents.paths) }
    NSApp.mainMenu = menus.mainMenu()
    menus.updateRecents(recents.paths)
    self.page = page
    self.settingsPage = settingsPage
    self.bridge = handler
    self.menus = menus
    page.load()
    settingsPage?.load()
    if !pendingOpenURLs.isEmpty {
      let paths = pendingOpenURLs.filter(\.isFileURL).map(\.path)
      pendingOpenURLs.removeAll()
      if settings.documentKind == "file", !paths.isEmpty {
        handler.handleFileDrop(paths, source: .dock)
      }
    }
    page.window.makeKeyAndOrderFront(nil)
    NSApp.activate()
  }

  /// Build the bridge wired to `page` and optional `settingsPage`.
  private func makeBridge(
    settings: AppSettings, requestFolder: URL, recents: RecentFolders,
    page: PageWindow, settingsPage: PageWindow?
  ) -> BridgeHandler {
    let panels = AppKitPanels { [weak page, weak settingsPage] role in
      switch role {
      case .main: page?.window
      case .settings: settingsPage?.window
      }
    }
    return BridgeHandler(
      settings: settings, runner: LiveBackendRunner(),
      requests: RequestFiles(folder: requestFolder),
      panels: panels, recents: recents,
      showSettings: { [weak settingsPage] in settingsPage?.window.makeKeyAndOrderFront(nil) },
      receive: { [weak page, weak settingsPage] role, text in
        switch role {
        case .main: page?.deliver(text)
        case .settings: settingsPage?.deliver(text)
        }
      })
  }

  /// Where a menu item activation should be routed.
  enum MenuRoute: Equatable {
    /// Show the Settings window and post the `"settings"` menu event to `.settings`.
    case openSettings
    /// Close the Settings window (it is key or owns the active sheet).
    case closeSettings
    /// Post the menu item to the main window.
    case postToMain
  }

  /// Action to take when the Dock icon is clicked to reopen the main window.
  enum ReopenAction: Equatable {
    case none
    case show
    case deminiaturizeAndShow
  }

  /// Whether `settingsWindow` currently owns the `"close"` menu command (either as the key
  /// window or as the parent of the active sheet).
  static func settingsOwnsClose(settingsWindow: NSWindow?, keyWindow: NSWindow?) -> Bool {
    guard let settingsWindow else { return false }
    return settingsWindow.isKeyWindow || keyWindow === settingsWindow
      || keyWindow?.sheetParent === settingsWindow
  }

  /// Decide how to route menu item `item` given whether `settingsMenu` is enabled and whether
  /// the Settings window currently owns `"close"`.
  static func routeMenu(
    item: String, settingsMenu: Bool, settingsOwnsClose: Bool
  ) -> MenuRoute {
    if item == MenuItem.settings.rawValue, settingsMenu {
      return .openSettings
    }
    if item == MenuItem.close.rawValue, settingsOwnsClose {
      return .closeSettings
    }
    return .postToMain
  }

  /// Decide how to reopen the main window given its visibility and miniaturization state.
  static func reopenAction(isVisible: Bool, isMiniaturized: Bool) -> ReopenAction {
    if isMiniaturized { return .deminiaturizeAndShow }
    if !isVisible { return .show }
    return .none
  }

  /// Reopen `mainWindow` if it is closed or miniaturized, even when another window (such as
  /// Settings) is visible.
  static func reopenMainWindow(_ mainWindow: NSWindow?) {
    guard let mainWindow else { return }
    let action = reopenAction(
      isVisible: mainWindow.isVisible, isMiniaturized: mainWindow.isMiniaturized)
    switch action {
    case .none:
      break
    case .show:
      mainWindow.makeKeyAndOrderFront(nil)
    case .deminiaturizeAndShow:
      mainWindow.deminiaturize(nil)
      mainWindow.makeKeyAndOrderFront(nil)
    }
  }

  /// Whether posting menu `item` to the main window should reopen it first when closed or
  /// miniaturized.
  static func shouldReopenMainForMenu(_ item: String) -> Bool {
    item == MenuItem.open.rawValue
      || item == MenuItem.new.rawValue
      || item == MenuItem.doctor.rawValue
  }

  /// Build the menu bar wired to `handler`, `recents`, and optional `settingsPage`.
  private func makeMenuBuilder(
    settings: AppSettings, handler: BridgeHandler, recents: RecentFolders,
    settingsPage: PageWindow?
  ) -> MenuBuilder {
    MenuBuilder(
      appName: settings.displayName, items: settings.menuItems,
      settingsMenu: settings.settingsMenu, doctorAction: settings.doctorAction,
      newTitle: settings.newTitle,
      onMenu: { [weak self, weak settingsPage] item in
        let ownsClose = Self.settingsOwnsClose(
          settingsWindow: settingsPage?.window, keyWindow: NSApp.keyWindow)
        let route = Self.routeMenu(
          item: item, settingsMenu: settings.settingsMenu, settingsOwnsClose: ownsClose)
        switch route {
        case .openSettings:
          settingsPage?.window.makeKeyAndOrderFront(nil)
          handler.postMenu(item, to: .settings)
        case .closeSettings:
          settingsPage?.window.performClose(nil)
        case .postToMain:
          if Self.shouldReopenMainForMenu(item) {
            Self.reopenMainWindow(self?.page?.window)
          }
          let menuTarget = item == MenuItem.doctor.rawValue ? settings.doctorAction : nil
          handler.postMenu(item, target: menuTarget)
        }
      },
      onRecent: { [weak self] path in
        Self.reopenMainWindow(self?.page?.window)
        handler.chooseRecent(path)
      },
      onClearRecents: {
        recents.clear()
        handler.recentsChanged?()
      })
  }

  /// Say why the app cannot open, then quit.
  private static func refuse(_ problem: String) {
    let alert = NSAlert()
    alert.messageText = "This app cannot open"
    alert.informativeText = problem
    alert.runModal()
    NSApp.terminate(nil)
  }

  /// Closing the window leaves the app running, so a click on the Dock icon reopens the page
  /// as it was.
  public func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    false
  }

  /// A click on the Dock icon brings back a closed or miniaturized main window, even while
  /// Settings is open.
  public func applicationShouldHandleReopen(
    _ sender: NSApplication, hasVisibleWindows flag: Bool
  ) -> Bool {
    Self.reopenMainWindow(page?.window)
    return true
  }

  /// Files opened via Dock icon drop, Finder Open With, or Finder Quick Action.
  public func application(_ sender: NSApplication, open urls: [URL]) {
    let fileURLs = urls.filter(\.isFileURL)
    guard !fileURLs.isEmpty else { return }
    guard let bridge else {
      pendingOpenURLs.append(contentsOf: fileURLs)
      return
    }
    guard bridge.settings.documentKind == "file" else { return }
    Self.reopenMainWindow(page?.window)
    bridge.handleFileDrop(fileURLs.map(\.path), source: .dock)
  }

  /// A running backend action's process group is killed before the app quits, rather than
  /// left behind: the quit waits for the run's report, which follows the kill.
  public func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let bridge, bridge.isRunning else { return .terminateNow }
    bridge.stopRunning { sender.reply(toApplicationShouldTerminate: true) }
    return .terminateLater
  }
}

/// The app's entry point for the `page-app` executable.
@MainActor
public enum PageApp {
  /// Run the app until it quits.
  public static func main() {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    // NSApplication holds its delegate weakly; this keeps it alive for the run.
    withExtendedLifetime(delegate) { app.run() }
  }
}
