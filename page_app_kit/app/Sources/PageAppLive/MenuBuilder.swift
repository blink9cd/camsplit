// The menu bar: the app menu, File (whose items the page handles, the client's declared
// items after Close), Edit, and Window.
//
// Excluded from coverage as a real-host seam: it builds NSMenus. What each File item tells
// the page is PageAppCore's (`shapeEvent`), and BridgeHandler sends it.
import AppKit
import PageAppCore

/// Builds the main menu and keeps File > Open Recent in step with the recent folders.
@MainActor
public final class MenuBuilder: NSObject {
  private let appName: String
  private let items: [MenuItemSpec]
  private let settingsMenu: Bool
  private let doctorAction: String?
  private let newTitle: String
  private let onMenu: @MainActor (String) -> Void
  private let onRecent: @MainActor (String) -> Void
  private let onClearRecents: @MainActor () -> Void
  private let recentMenu = NSMenu(title: "Open Recent")

  /// A builder naming the app `appName`, adding `items` to File after Close, optionally adding
  /// `Settings…` (`Cmd-,`) to the app menu when `settingsMenu` is true, optionally adding
  /// `Preflight / Doctor…` when `doctorAction` is non-nil, titling `File > New` with
  /// `newTitle`, sending each menu item's id to `onMenu`, a chosen recent document to
  /// `onRecent`, and Clear Menu to `onClearRecents`.
  public init(
    appName: String, items: [MenuItemSpec], settingsMenu: Bool = false,
    doctorAction: String? = nil, newTitle: String = "New",
    onMenu: @escaping @MainActor (String) -> Void,
    onRecent: @escaping @MainActor (String) -> Void,
    onClearRecents: @escaping @MainActor () -> Void
  ) {
    self.appName = appName
    self.items = items
    self.settingsMenu = settingsMenu
    self.doctorAction = doctorAction
    self.newTitle = newTitle
    self.onMenu = onMenu
    self.onRecent = onRecent
    self.onClearRecents = onClearRecents
  }

  /// The whole menu bar.
  public func mainMenu() -> NSMenu {
    let bar = NSMenu()
    for menu in [appMenu(), fileMenu(), editMenu(), windowMenu()] {
      let holder = NSMenuItem()
      holder.submenu = menu
      bar.addItem(holder)
    }
    return bar
  }

  /// Rebuild File > Open Recent from `paths`, newest first, each shown by its display name
  /// (file or folder).
  public func updateRecents(_ paths: [String]) {
    recentMenu.removeAllItems()
    for path in paths {
      let item = NSMenuItem(
        title: FileManager.default.displayName(atPath: path),
        action: #selector(chooseRecent(_:)), keyEquivalent: "")
      item.target = self
      item.representedObject = path
      item.toolTip = path
      recentMenu.addItem(item)
    }
    if !paths.isEmpty { recentMenu.addItem(.separator()) }
    let clear = NSMenuItem(
      title: "Clear Menu", action: #selector(clearRecents), keyEquivalent: "")
    clear.target = self
    clear.isEnabled = !paths.isEmpty
    recentMenu.addItem(clear)
  }

  // MARK: - Menus

  private func appMenu() -> NSMenu {
    let menu = NSMenu(title: appName)
    menu.addItem(
      withTitle: "About \(appName)",
      action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
    if settingsMenu || doctorAction != nil {
      menu.addItem(.separator())
    }
    if settingsMenu {
      menu.addItem(pageItem("Settings…", MenuItem.settings.rawValue, key: ","))
    }
    if doctorAction != nil {
      menu.addItem(pageItem("Preflight / Doctor…", MenuItem.doctor.rawValue, key: ""))
    }
    menu.addItem(.separator())
    menu.addItem(
      withTitle: "Hide \(appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
    let others = menu.addItem(
      withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)),
      keyEquivalent: "h")
    others.keyEquivalentModifierMask = [.command, .option]
    menu.addItem(
      withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)),
      keyEquivalent: "")
    menu.addItem(.separator())
    menu.addItem(
      withTitle: "Quit \(appName)", action: #selector(NSApplication.terminate(_:)),
      keyEquivalent: "q")
    return menu
  }

  /// File: the fixed items, then the declared ones, each telling the page its id.
  func fileMenu() -> NSMenu {
    let menu = NSMenu(title: "File")
    menu.addItem(pageItem(newTitle, MenuItem.new.rawValue, key: "n"))
    menu.addItem(pageItem("Open…", MenuItem.open.rawValue, key: "o"))
    let recent = NSMenuItem(title: "Open Recent", action: nil, keyEquivalent: "")
    recent.submenu = recentMenu
    menu.addItem(recent)
    menu.addItem(.separator())
    menu.addItem(pageItem("Close", MenuItem.close.rawValue, key: "w"))
    if !items.isEmpty { menu.addItem(.separator()) }
    for item in items { menu.addItem(pageItem(item.title, item.item, key: item.key)) }
    return menu
  }

  /// The standard editing items, routed down the responder chain to the web view, so text
  /// fields in the page take copy, paste, and undo from the keyboard.
  private func editMenu() -> NSMenu {
    let menu = NSMenu(title: "Edit")
    menu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
    let redo = menu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
    redo.keyEquivalentModifierMask = [.command, .shift]
    menu.addItem(.separator())
    menu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    menu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    menu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    menu.addItem(
      withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    return menu
  }

  private func windowMenu() -> NSMenu {
    let menu = NSMenu(title: "Window")
    menu.addItem(
      withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)),
      keyEquivalent: "m")
    menu.addItem(
      withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
    NSApplication.shared.windowsMenu = menu
    return menu
  }

  /// A menu item that tells the page `item` was chosen.
  private func pageItem(_ title: String, _ item: String, key: String) -> NSMenuItem {
    let menuItem = NSMenuItem(
      title: title, action: #selector(choosePageItem(_:)), keyEquivalent: key)
    menuItem.target = self
    menuItem.representedObject = item
    return menuItem
  }

  // MARK: - Actions

  @objc private func choosePageItem(_ sender: NSMenuItem) {
    guard let item = sender.representedObject as? String else { return }
    onMenu(item)
  }

  @objc private func chooseRecent(_ sender: NSMenuItem) {
    guard let path = sender.representedObject as? String else { return }
    onRecent(path)
  }

  @objc private func clearRecents() {
    onClearRecents()
  }
}
