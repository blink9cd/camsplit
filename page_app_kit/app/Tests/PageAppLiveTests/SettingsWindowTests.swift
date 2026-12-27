import AppKit
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// Separate Settings window and cross-window routing: `open-settings`, `sync-window`,
// `settings_menu: false` refusal, per-window reply routing, and panel anchoring by window role.

/// Records texts delivered to `.main` and `.settings`, plus how many times `showSettings` fired.
@MainActor
private final class TwoWindowSink {
  let main = Received()
  let settings = Received()
  var showSettingsCount = 0

  func deliver(role: WindowRole, text: String) {
    switch role {
    case .main: main.texts.append(text)
    case .settings: settings.texts.append(text)
    }
  }
}

@MainActor
private func twoWindowBridge(
  _ settings: AppSettings, scratch: borrowing LiveScratch, panels: FakePanels = FakePanels()
) -> (BridgeHandler, TwoWindowSink) {
  let sink = TwoWindowSink()
  let recents = RecentFolders(
    defaults: UserDefaults(suiteName: "page-app-live-\(UUID().uuidString)") ?? .standard)
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: panels, recents: recents,
    showSettings: { sink.showSettingsCount += 1 },
    receive: { role, text in sink.deliver(role: role, text: text) })
  return (bridge, sink)
}

@MainActor
@Test func openSettingsShowsWindowDeliversMenuEventAndRepliesToCaller() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: [:], settingsMenu: true)
  let (bridge, sink) = twoWindowBridge(settings, scratch: scratch)

  bridge.handle(message("s-1", "open-settings"), from: .main)
  #expect(sink.showSettingsCount == 1)
  #expect(sink.main.reply("s-1")?["ok"] as? Bool == true)
  #expect(bodyOf(sink.main.reply("s-1")).isEmpty)
  #expect(sink.main.events.isEmpty)
  #expect(sink.settings.events.count == 1)
  #expect(sink.settings.events[0]["event"] as? String == "menu")
  #expect(sink.settings.events[0]["item"] as? String == "settings")
  #expect(sink.settings.events[0]["target"] == nil)

  bridge.handle(message("s-2", "open-settings", ["target": "sources"]), from: .main)
  #expect(sink.showSettingsCount == 2)
  #expect(sink.main.reply("s-2")?["ok"] as? Bool == true)
  #expect(sink.settings.events.count == 2)
  #expect(sink.settings.events[1]["target"] as? String == "sources")
}

@MainActor
@Test func syncWindowDeliversEventToPeerAndRepliesToCaller() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: [:], settingsMenu: true)
  let (bridge, sink) = twoWindowBridge(settings, scratch: scratch)

  bridge.handle(message("w-1", "sync-window", ["state": ["theme": "dark"]]), from: .main)
  #expect(sink.main.reply("w-1")?["ok"] as? Bool == true)
  #expect(sink.main.events.isEmpty)
  #expect(sink.settings.events.count == 1)
  #expect(sink.settings.events[0]["event"] as? String == "window-sync")
  #expect((sink.settings.events[0]["state"] as? [String: Any])?["theme"] as? String == "dark")

  bridge.handle(message("w-2", "sync-window", ["state": ["font": 14]]), from: .settings)
  #expect(sink.settings.reply("w-2")?["ok"] as? Bool == true)
  #expect(sink.settings.events.count == 1)
  #expect(sink.main.events.count == 1)
  #expect(sink.main.events[0]["event"] as? String == "window-sync")
  #expect((sink.main.events[0]["state"] as? [String: Any])?["font"] as? Int == 14)
}

@MainActor
@Test func settingsWindowActionsAreRefusedWhenSettingsMenuIsFalse() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: [:], settingsMenu: false)
  let (bridge, sink) = twoWindowBridge(settings, scratch: scratch)

  bridge.handle(message("d-1", "open-settings"), from: .main)
  #expect(errorOf(sink.main.reply("d-1"))["kind"] as? String == "native")
  #expect(sink.showSettingsCount == 0)
  #expect(sink.settings.events.isEmpty)

  bridge.handle(message("d-2", "sync-window", ["state": ["a": 1]]), from: .main)
  #expect(errorOf(sink.main.reply("d-2"))["kind"] as? String == "native")
  #expect(sink.settings.events.isEmpty)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func repliesAndPanelsFromSettingsWindowRouteBackToSettings() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.folder = "/path/SettingsFolder"
  panels.file = "/path/settings.toml"
  panels.confirmAnswer = true
  let okScript = #"printf '{"schema":1,"exit":0,"action":"ping","result":{"ok":true}}'"#
  let settings = try liveSettings(actions: ["ping": shellAction(okScript)], settingsMenu: true)
  let (bridge, sink) = twoWindowBridge(settings, scratch: scratch, panels: panels)

  bridge.handle(message("sr-1", "choose-folder"), from: .settings)
  #expect(bodyOf(sink.settings.reply("sr-1"))["path"] as? String == "/path/SettingsFolder")
  #expect(sink.main.reply("sr-1") == nil)
  #expect(panels.lastRole == .settings)

  bridge.handle(message("sr-2", "choose-file", ["extensions": ["toml"]]), from: .settings)
  #expect(bodyOf(sink.settings.reply("sr-2"))["path"] as? String == "/path/settings.toml")
  #expect(sink.main.reply("sr-2") == nil)
  #expect(panels.lastRole == .settings)

  bridge.handle(
    message("sr-3", "confirm", ["title": "T", "message": "M", "confirm": "OK"]), from: .settings)
  #expect(bodyOf(sink.settings.reply("sr-3"))["confirmed"] as? Bool == true)
  #expect(sink.main.reply("sr-3") == nil)
  #expect(panels.lastRole == .settings)

  bridge.handle(message("sr-4", "ping"), from: .settings)
  #expect(await eventually { sink.settings.reply("sr-4") != nil })
  #expect(sink.settings.reply("sr-4")?["ok"] as? Bool == true)
  #expect(sink.main.reply("sr-4") == nil)
}

@MainActor
@Test func saveFileFromSettingsAnchorsPanelToSettingsAndRoutesReply() throws {
  let scratch = try LiveScratch()
  let source = scratch.path("config.toml")
  let destination = scratch.path("exported.toml")
  try Data("mode = \"dark\"\n".utf8).write(to: URL(filePath: source))
  let panels = FakePanels()
  panels.destination = destination
  let settings = try liveSettings(actions: [:], settingsMenu: true)
  let (bridge, sink) = twoWindowBridge(settings, scratch: scratch, panels: panels)

  bridge.handle(
    message("sr-save", "save-file", ["source": source, "suggested_name": "exported.toml"]),
    from: .settings)
  #expect(panels.lastRole == .settings)
  #expect(bodyOf(sink.settings.reply("sr-save"))["path"] as? String == destination)
  #expect(sink.main.reply("sr-save") == nil)
  #expect(try String(contentsOfFile: destination, encoding: .utf8) == "mode = \"dark\"\n")
}

@MainActor
@Test func menuRoutingHandlesSettingsCloseAndMain() {
  #expect(
    AppDelegate.routeMenu(item: "settings", settingsMenu: true, settingsOwnsClose: false)
      == .openSettings)
  #expect(
    AppDelegate.routeMenu(item: "settings", settingsMenu: false, settingsOwnsClose: false)
      == .postToMain)
  #expect(
    AppDelegate.routeMenu(item: "close", settingsMenu: true, settingsOwnsClose: true)
      == .closeSettings)
  #expect(
    AppDelegate.routeMenu(item: "close", settingsMenu: true, settingsOwnsClose: false)
      == .postToMain)
  #expect(
    AppDelegate.routeMenu(item: "new", settingsMenu: true, settingsOwnsClose: true)
      == .postToMain)

  #expect(AppDelegate.shouldReopenMainForMenu("open"))
  #expect(AppDelegate.shouldReopenMainForMenu("new"))
  #expect(AppDelegate.shouldReopenMainForMenu("doctor"))
  #expect(!AppDelegate.shouldReopenMainForMenu("close"))
  #expect(!AppDelegate.shouldReopenMainForMenu("settings"))
  #expect(!AppDelegate.shouldReopenMainForMenu("custom"))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func settingsOwnsCloseRecognizesKeyWindowAndAttachedSheet() async throws {
  let mainWindow = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 320, height: 240), styleMask: [.titled, .closable],
    backing: .buffered, defer: false)
  let settingsWindow = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 320, height: 240), styleMask: [.titled, .closable],
    backing: .buffered, defer: false)
  let sheet = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 200, height: 120), styleMask: [.titled],
    backing: .buffered, defer: false)
  mainWindow.isReleasedWhenClosed = false
  settingsWindow.isReleasedWhenClosed = false
  sheet.isReleasedWhenClosed = false
  defer {
    settingsWindow.endSheet(sheet)
    settingsWindow.close()
    mainWindow.close()
  }

  #expect(!AppDelegate.settingsOwnsClose(settingsWindow: nil, keyWindow: mainWindow))
  #expect(!AppDelegate.settingsOwnsClose(settingsWindow: settingsWindow, keyWindow: mainWindow))
  #expect(AppDelegate.settingsOwnsClose(settingsWindow: settingsWindow, keyWindow: settingsWindow))

  settingsWindow.orderFront(nil)
  settingsWindow.beginSheet(sheet, completionHandler: nil)
  #expect(await eventually { settingsWindow.attachedSheet === sheet })
  #expect(sheet.sheetParent === settingsWindow)
  #expect(AppDelegate.settingsOwnsClose(settingsWindow: settingsWindow, keyWindow: sheet))
}

@MainActor
@Test func reopenActionHandlesHiddenMiniaturizedAndVisibleMainWindow() {
  #expect(AppDelegate.reopenAction(isVisible: false, isMiniaturized: false) == .show)
  #expect(
    AppDelegate.reopenAction(isVisible: false, isMiniaturized: true) == .deminiaturizeAndShow)
  #expect(
    AppDelegate.reopenAction(isVisible: true, isMiniaturized: true) == .deminiaturizeAndShow)
  #expect(AppDelegate.reopenAction(isVisible: true, isMiniaturized: false) == .none)
}

@MainActor
@Test func reopenMainWindowShowsClosedMainWindowEvenWhenSettingsIsVisible() {
  let mainWindow = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 320, height: 240), styleMask: [.titled, .closable],
    backing: .buffered, defer: false)
  let settingsWindow = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 320, height: 240), styleMask: [.titled, .closable],
    backing: .buffered, defer: false)
  mainWindow.isReleasedWhenClosed = false
  settingsWindow.isReleasedWhenClosed = false
  defer {
    mainWindow.close()
    settingsWindow.close()
  }

  settingsWindow.orderFront(nil)
  mainWindow.orderOut(nil)
  #expect(settingsWindow.isVisible)
  #expect(!mainWindow.isVisible)

  AppDelegate.reopenMainWindow(mainWindow)
  #expect(mainWindow.isVisible)
  AppDelegate.reopenMainWindow(nil)
}
