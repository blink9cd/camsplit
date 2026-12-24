import AppKit
import Foundation
import PageAppCore
import PageAppLive
import Testing

// Proves that an external Swift package importing `PageAppLive` without `@testable` can load
// settings, inspect code seals, and construct and wire a `PageWindow` + `BridgeHandler` host.

private let hostSettingsJSON = #"""
  {"name": "example-host", "display_name": "Example Host", "python": "/bin/sh",
   "actions": {"echo": {"command": ["{python}", "-c", "cat", "sh", "{request}"],
                        "timeout_seconds": 30, "cancelable": true}}}
  """#

@Test(.timeLimit(.minutes(1)))
func externalHostCanLoadSettingsAndInspectCodeSeal() throws {
  let scratch = try LiveScratch()
  let settingsPath = scratch.path("page-app.json")
  try Data(hostSettingsJSON.utf8).write(to: URL(filePath: settingsPath))

  let defaultLoad = SettingsFile.load()
  if case .success = defaultLoad {
    Issue.record("The test runner bundle should not admit default page-app.json")
  }
  #expect(!SettingsFile.isRelease)
  let loaded = SettingsFile.load(
    bundled: settingsPath, isRelease: false, seal: SettingsTrust.Seal.unchecked)
  let settings = try loaded.get()
  #expect(settings.name == "example-host")

  let selfSeal = CodeSeal.ofSelf(resource: settingsPath)
  #expect(!selfSeal.resourceInsideBundle)
  let folderSeal = CodeSeal.ofCode(at: scratch.folder.path, resource: settingsPath)
  #expect(folderSeal == SettingsTrust.Seal.unchecked)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func externalHostCanWirePageWindowAndBridgeHandler() throws {
  let scratch = try LiveScratch()
  let settingsPath = scratch.path("page-app.json")
  try Data(hostSettingsJSON.utf8).write(to: URL(filePath: settingsPath))
  let settings = try SettingsFile.load(
    bundled: settingsPath, isRelease: false, seal: SettingsTrust.Seal.unchecked
  ).get()

  let defaultRequests = RequestFiles.defaultFolder(name: settings.name)
  #expect(defaultRequests?.lastPathComponent == "requests")
  let (recents, discardRecents) = scratchRecents()
  defer { discardRecents() }
  _ = PageSchemeHandler(webRoot: scratch.folder)

  var lateBridge: BridgeHandler?
  let pageWindow = PageWindow(
    title: settings.displayName, webRoot: scratch.folder, style: .main
  ) { body in lateBridge?.handle(body, from: .main) }
  defer { pageWindow.window.close() }
  #expect(pageWindow.window.title == "Example Host")

  let panels = AppKitPanels { [weak pageWindow] role in
    role == .main ? pageWindow?.window : nil
  }
  var delivered: [(WindowRole, String)] = []
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: panels, recents: recents,
    receive: { role, text in delivered.append((role, text)) })
  lateBridge = bridge

  #expect(!bridge.isRunning)
  bridge.postMenu("new", to: .main)
  #expect(delivered.count == 1)
  #expect(delivered[0].0 == .main)
  #expect(delivered[0].1.contains(#""item":"new""#))

  let menus = MenuBuilder(
    appName: settings.displayName, items: settings.menuItems,
    settingsMenu: settings.settingsMenu,
    onMenu: { bridge.postMenu($0) }, onRecent: { bridge.chooseRecent($0) },
    onClearRecents: { recents.clear() })
  #expect(!menus.mainMenu().items.isEmpty)
}
