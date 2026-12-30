import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// Real-host file I/O and StatusModel state for manifest-declared TOML boolean switches
// (`toml_switches`): default reads when absent, 0600 atomic writes preserving comments and
// sibling keys (such as `[discogs].token`), symlink refusal, and round-trip toggling.

private func switchSpec(
  id: String = "source_discogs",
  label: String = "Discogs",
  group: String = "Cover sources",
  help: String = "Search Discogs for album covers.",
  target: String = "~/.config/example/sources.toml",
  section: String = "discogs",
  key: String = "enabled",
  defaultValue: Bool = true
) -> TomlSwitchSpec {
  TomlSwitchSpec(
    id: id, label: label, group: group, help: help,
    target: target, section: section, key: key, defaultValue: defaultValue)
}

@Test func tomlSwitchReadsDefaultWhenFileAbsent() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  #expect(SecretFileStore.readTomlBool(switchSpec(defaultValue: true), home: home))
  #expect(!SecretFileStore.readTomlBool(switchSpec(defaultValue: false), home: home))
}

@Test func tomlSwitchWritesPrivatelyPreservingCommentsAndSiblingKeys() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let dir = scratch.path("home/.config/example")
  let file = scratch.path("home/.config/example/sources.toml")
  try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
  let initial = """
    # Cover search sources
    [discogs]
    token = "demo-token-value"
    """
  try initial.write(toFile: file, atomically: true, encoding: .utf8)

  let spec = switchSpec()
  #expect(SecretFileStore.readTomlBool(spec, home: home))

  try SecretFileStore.writeTomlBool(spec, value: false, home: home)
  let fileMode = try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(fileMode == 0o600)
  #expect(!SecretFileStore.readTomlBool(spec, home: home))

  let afterFalse = try String(contentsOfFile: file, encoding: .utf8)
  #expect(afterFalse.contains("# Cover search sources"))
  #expect(afterFalse.contains("token = \"demo-token-value\""))
  #expect(afterFalse.contains("enabled = false"))

  try SecretFileStore.writeTomlBool(spec, value: true, home: home)
  #expect(SecretFileStore.readTomlBool(spec, home: home))
  let afterTrue = try String(contentsOfFile: file, encoding: .utf8)
  #expect(afterTrue.contains("token = \"demo-token-value\""))
  #expect(afterTrue.contains("enabled = true"))
}

@Test func tomlSwitchRefusesSymlinkTarget() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  try FileManager.default.createDirectory(
    atPath: scratch.path("home/.config/example"), withIntermediateDirectories: true)
  try scratch.write("[discogs]\nenabled = true\n", to: "outside.toml")
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("home/.config/example/sources.toml"),
    withDestinationPath: scratch.path("outside.toml"))

  let spec = switchSpec()
  #expect(throws: Error.self) {
    try SecretFileStore.writeTomlBool(spec, value: false, home: home)
  }
  let outside = try String(contentsOfFile: scratch.path("outside.toml"), encoding: .utf8)
  #expect(outside == "[discogs]\nenabled = true\n")
}

@MainActor
@Test func statusModelLoadsAndTogglesTomlSwitches() async throws {
  _ = NSApplication.shared
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let settingsJSON = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "/bin/sh",
     "accepts": {"folders": true, "extensions": []},
     "toml_switches": [
       {"id": "source_apple", "label": "Apple / iTunes", "group": "Cover sources",
        "help": "Search Apple Music for covers.",
        "target": "~/.config/example/sources.toml", "section": "apple",
        "key": "enabled", "default": true}
     ]}
    """#
  let settings = try JSONDecoder().decode(AppSettings.self, from: Data(settingsJSON.utf8))
  let model = StatusModel(settings: settings, tomlSwitchHome: home)
  await model.refreshTomlSwitches()?.value

  let appleSpec = try #require(model.tomlSwitchSpecs.first)
  #expect(model.tomlSwitchValues["source_apple"] == true)
  #expect(model.tomlSwitchError == nil)

  model.setTomlSwitch(appleSpec, value: false)
  #expect(model.tomlSwitchValues["source_apple"] == false)
  #expect(model.tomlSwitchError == nil)

  let file = scratch.path("home/.config/example/sources.toml")
  let mode = try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(mode == 0o600)
  let contents = try String(contentsOfFile: file, encoding: .utf8)
  #expect(contents.contains("[apple]"))
  #expect(contents.contains("enabled = false"))

  model.setTomlSwitch(appleSpec, value: true)
  #expect(model.tomlSwitchValues["source_apple"] == true)
}
