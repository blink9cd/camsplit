import AppKit
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// The File menu: New, Open, Open Recent, and Close, then the items the settings declare,
// each posting `{"event": "menu", "item": "<id>"}` through the bridge.

/// The File menu built over `items`, with every chosen item handed to `chosen`.
@MainActor
private func fileMenu(_ items: [MenuItemSpec], chosen: @escaping @MainActor (String) -> Void)
  -> (MenuBuilder, NSMenu)
{
  let builder = MenuBuilder(
    appName: "Example Page", items: items, onMenu: chosen, onRecent: { _ in },
    onClearRecents: {})
  return (builder, builder.fileMenu())
}

/// Choose `item` as AppKit would: send its action to its target.
@MainActor
private func choose(_ item: NSMenuItem) throws {
  let action = try #require(item.action)
  #expect(NSApplication.shared.sendAction(action, to: item.target, from: item))
}

@MainActor
@Test func declaredItemsFollowCloseWithTheirTitlesAndKeys() throws {
  let items = [
    MenuItemSpec(item: "export-svg", title: "Export SVG…", key: "e"),
    MenuItemSpec(item: "hand-over", title: "Hand Over", key: ""),
  ]
  let (builder, menu) = fileMenu(items) { _ in }
  defer { withExtendedLifetime(builder) {} }
  let titles = menu.items.filter { !$0.isSeparatorItem }.map(\.title)
  #expect(titles == ["New", "Open…", "Open Recent", "Close", "Export SVG…", "Hand Over"])
  #expect(menu.items.last?.keyEquivalent == "")
  #expect(menu.items.first { $0.title == "Export SVG…" }?.keyEquivalent == "e")
}

@MainActor
@Test func noDeclaredItemsEndTheMenuAtClose() throws {
  let (builder, menu) = fileMenu([]) { _ in }
  defer { withExtendedLifetime(builder) {} }
  #expect(menu.items.last?.title == "Close")
}

@MainActor
@Test func aDeclaredItemPostsAMenuEventWithItsID() async throws {
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  let items = [MenuItemSpec(item: "export-svg", title: "Export SVG…", key: "e")]
  let (builder, menu) = fileMenu(items) { bridge.postMenu($0) }
  defer { withExtendedLifetime(builder) {} }
  try choose(try #require(menu.items.first { $0.title == "Export SVG…" }))
  try choose(try #require(menu.items.first { $0.title == "Close" }))
  #expect(
    received.texts == [
      #"{"event":"menu","item":"export-svg"}"#, #"{"event":"menu","item":"close"}"#,
    ])
}

/// Every Command-key letter in `menu` and its submenus, at any depth, lowercased: a letter is
/// reserved whatever its modifiers, so a shifted uppercase shortcut counts as its letter.
@MainActor
private func keyLetters(_ menu: NSMenu) -> [String] {
  menu.items.flatMap { item in
    (item.keyEquivalent.isEmpty ? [] : [item.keyEquivalent.lowercased()])
      + (item.submenu.map(keyLetters) ?? [])
  }
}

@MainActor
@Test func theFixedMenusUseExactlyTheReservedKeyLetters() {
  let builder = MenuBuilder(
    appName: "Example Page", items: [], onMenu: { _ in }, onRecent: { _ in },
    onClearRecents: {})
  let letters = Set(keyLetters(builder.mainMenu()))
  #expect(letters == Set(MenuItemSpec.fixedKeys))
}

@MainActor
@Test func settingsMenuOmittedByDefaultAndShownWhenEnabled() async throws {
  let disabled = MenuBuilder(
    appName: "Example Page", items: [], settingsMenu: false, onMenu: { _ in },
    onRecent: { _ in }, onClearRecents: {})
  let disabledAppMenu = try #require(disabled.mainMenu().items.first?.submenu)
  #expect(!disabledAppMenu.items.contains { $0.title == "Settings…" })

  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  let enabled = MenuBuilder(
    appName: "Example Page", items: [], settingsMenu: true, onMenu: { bridge.postMenu($0) },
    onRecent: { _ in }, onClearRecents: {})
  defer { withExtendedLifetime(enabled) {} }
  let enabledAppMenu = try #require(enabled.mainMenu().items.first?.submenu)
  let items = enabledAppMenu.items
  #expect(items[0].title == "About Example Page")
  #expect(items[1].isSeparatorItem)
  #expect(items[2].title == "Settings…")
  #expect(items[2].keyEquivalent == ",")
  #expect(items[2].keyEquivalentModifierMask == .command)
  try choose(items[2])
  #expect(received.texts == [#"{"event":"menu","item":"settings"}"#])
}

@MainActor
@Test func doctorActionAndCustomNewTitleAppearInMenus() throws {
  var chosen: [String] = []
  let builder = MenuBuilder(
    appName: "ResumeXray", items: [], settingsMenu: false, doctorAction: "selfcheck",
    newTitle: "Open Resume", onMenu: { chosen.append($0) }, onRecent: { _ in },
    onClearRecents: {})
  defer { withExtendedLifetime(builder) {} }
  let main = builder.mainMenu()
  let appMenu = try #require(main.items.first?.submenu)
  let doctorItem = try #require(appMenu.items.first { $0.title == "Preflight / Doctor…" })
  #expect(doctorItem.keyEquivalent == "")
  try choose(doctorItem)

  let file = try #require(main.items[1].submenu)
  let newItem = try #require(file.items.first)
  #expect(newItem.title == "Open Resume")
  #expect(newItem.keyEquivalent == "n")
  try choose(newItem)

  #expect(chosen == [MenuItem.doctor.rawValue, MenuItem.new.rawValue])
}
