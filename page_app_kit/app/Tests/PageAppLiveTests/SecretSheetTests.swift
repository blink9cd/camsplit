import AppKit
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// Native secret sheet, secret-status bridge actions, and Preflight / Doctor… menu wiring.

private func secretSettings(
  doctorAction: String? = "doctor"
) throws -> AppSettings {
  let doctorSpec: [String: Any] = [
    "command": ["{python}", "-c", "true", "sh", "{request}"],
    "timeout_seconds": 30,
    "cancelable": false,
  ]
  let tmdbSpec: [String: Any] = [
    "id": "tmdb-token",
    "label": "TMDB Read Access Token",
    "help": "Paste your TMDB v4 token.",
    "target": "~/.config/example/tmdb.env",
    "env_key": "EXAMPLE_TMDB_TOKEN",
    "mode": 384,
  ]
  var object: [String: Any] = [
    "name": "example-page",
    "display_name": "Example Page",
    "python": "/bin/sh",
    "actions": ["doctor": doctorSpec],
    "secrets": [tmdbSpec],
  ]
  if let doctorAction {
    object["doctor_action"] = doctorAction
  }
  let data = try JSONSerialization.data(withJSONObject: object)
  return try JSONDecoder().decode(AppSettings.self, from: data)
}

@MainActor
@Test func secretStatusAndOpenSecretSheetNeverLeakSecretValueToBridge() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  let settings = try secretSettings()
  let (bridge, received) = liveBridge(
    settings, scratch: scratch, panels: panels, secretsHome: scratch.folder)

  // Unconfigured initially.
  bridge.handle(message("s-1", "secret-status", ["id": "tmdb-token"]))
  let first = bodyOf(received.reply("s-1"))
  #expect(first["id"] as? String == "tmdb-token")
  #expect(first["configured"] as? Bool == false)
  #expect(first["mode_ok"] as? Bool == false)

  // Save through native sheet.
  let secretValue = "SUPER-SECRET-TOKEN-99999"
  panels.secretResult = .save(secretValue)
  bridge.handle(message("s-2", "open-secret-sheet", ["id": "tmdb-token"]))
  let saved = bodyOf(received.reply("s-2"))
  #expect(saved["id"] as? String == "tmdb-token")
  #expect(saved["configured"] as? Bool == true)
  #expect(saved["mode_ok"] as? Bool == true)
  #expect(panels.askedSecrets.count == 1)
  #expect(panels.askedSecrets[0].state.configured == false)

  // Secret value must NEVER appear in any message delivered to the WebView.
  for text in received.texts {
    #expect(!text.contains(secretValue))
  }

  // Cancel leaves secret intact.
  panels.secretResult = .cancel
  bridge.handle(message("s-3", "open-secret-sheet", ["id": "tmdb-token"]))
  let afterCancel = bodyOf(received.reply("s-3"))
  #expect(afterCancel["configured"] as? Bool == true)
  #expect(afterCancel["mode_ok"] as? Bool == true)

  // Remove deletes the file and reports unconfigured.
  panels.secretResult = .remove
  bridge.handle(message("s-4", "open-secret-sheet", ["id": "tmdb-token"]))
  let afterRemove = bodyOf(received.reply("s-4"))
  #expect(afterRemove["configured"] as? Bool == false)
  #expect(afterRemove["mode_ok"] as? Bool == false)

  // Unknown secret id returns a native error without opening a sheet.
  bridge.handle(message("s-5", "secret-status", ["id": "unknown"]))
  #expect(errorOf(received.reply("s-5"))["kind"] as? String == "native")
  bridge.handle(message("s-6", "open-secret-sheet", ["id": "unknown"]))
  #expect(errorOf(received.reply("s-6"))["kind"] as? String == "native")
}

@MainActor
@Test func openSecretSheetRecoversFromLoosePermissionsAndLeafSymlinks() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  let settings = try secretSettings()
  let (bridge, received) = liveBridge(
    settings, scratch: scratch, panels: panels, secretsHome: scratch.folder)

  // Save a token, loosen its permissions, then tighten via the sheet's Fix Permissions action.
  panels.secretResult = .save("initial-secret")
  bridge.handle(message("p-1", "open-secret-sheet", ["id": "tmdb-token"]))
  let filePath = scratch.folder.appendingPathComponent(".config/example/tmdb.env").path
  #expect(chmod(filePath, 0o644) == 0)
  panels.secretResult = .fixPermissions
  bridge.handle(message("p-2", "open-secret-sheet", ["id": "tmdb-token"]))
  #expect(panels.askedSecrets.last?.state.modeOK == false)
  #expect(panels.askedSecrets.last?.state.symlinked == false)
  let tightened = bodyOf(received.reply("p-2"))
  #expect(tightened["configured"] as? Bool == true)
  #expect(tightened["mode_ok"] as? Bool == true)

  // Replace file with a leaf symlink; sheet opens in symlink recovery mode.
  let victim = scratch.folder.appendingPathComponent("victim.txt")
  try Data("keep\n".utf8).write(to: victim)
  try FileManager.default.removeItem(atPath: filePath)
  try FileManager.default.createSymbolicLink(
    at: URL(filePath: filePath), withDestinationURL: victim)
  panels.secretResult = .save("replacement-secret")
  bridge.handle(message("p-3", "open-secret-sheet", ["id": "tmdb-token"]))
  #expect(panels.askedSecrets.last?.state.symlinked == true)
  let replaced = bodyOf(received.reply("p-3"))
  #expect(replaced["configured"] as? Bool == true)
  #expect(replaced["mode_ok"] as? Bool == true)
  #expect(try String(contentsOf: victim, encoding: .utf8) == "keep\n")
  for text in received.texts {
    #expect(!text.contains("replacement-secret"))
  }

  // Leaf symlink can also be removed directly from the sheet.
  try FileManager.default.removeItem(atPath: filePath)
  try FileManager.default.createSymbolicLink(
    at: URL(filePath: filePath), withDestinationURL: victim)
  panels.secretResult = .removeSymlink
  bridge.handle(message("p-4", "open-secret-sheet", ["id": "tmdb-token"]))
  let unlinked = bodyOf(received.reply("p-4"))
  #expect(unlinked["configured"] as? Bool == false)
  #expect(unlinked["mode_ok"] as? Bool == false)
  #expect(try String(contentsOf: victim, encoding: .utf8) == "keep\n")
}

@MainActor
@Test func doctorMenuItemShownOnlyWhenDoctorActionDeclared() throws {
  let withoutDoctor = MenuBuilder(
    appName: "Example Page", items: [], doctorAction: nil,
    onMenu: { _ in }, onRecent: { _ in }, onClearRecents: {})
  let appMenuWithout = try #require(withoutDoctor.mainMenu().items.first?.submenu)
  #expect(!appMenuWithout.items.contains { $0.title == "Preflight / Doctor…" })

  var chosen: [String] = []
  let withDoctor = MenuBuilder(
    appName: "Example Page", items: [], doctorAction: "doctor",
    onMenu: { chosen.append($0) }, onRecent: { _ in }, onClearRecents: {})
  defer { withExtendedLifetime(withDoctor) {} }
  let appMenuWith = try #require(withDoctor.mainMenu().items.first?.submenu)
  let doctorItem = try #require(appMenuWith.items.first { $0.title == "Preflight / Doctor…" })
  #expect(doctorItem.keyEquivalent == "")
  let action = try #require(doctorItem.action)
  #expect(NSApplication.shared.sendAction(action, to: doctorItem.target, from: doctorItem))
  #expect(chosen == ["doctor"])
}
