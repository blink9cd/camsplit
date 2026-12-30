import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// DockLive regressions: unreadable tool-settings gating, private file modes, dismissing
// tomlSwitchError, and basename-only reveal errors.

@MainActor
private func unreadableSettingsModel(in scratch: borrowing LiveScratch) throws -> StatusModel {
  _ = NSApplication.shared
  let state = scratch.path("state")
  try FileManager.default.createDirectory(atPath: state, withIntermediateDirectories: true)
  try "{corrupt".write(
    toFile: (state as NSString).appendingPathComponent(ToolSettingsFile.fileName),
    atomically: true, encoding: .utf8)
  let run = try finishedRun(1, album: "Album", record: "", in: scratch)
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null, "history": [\#(run)],
     "skipped_history_lines": 0,
     "actions": [
       {"name": "run", "label": "Fix", "confirm": null, "offer_when": null,
        "symbol": null, "tracks": null, "offered_on": ["run"], "pictures": null},
       {"name": "sweep", "label": "Sweep", "confirm": null, "offer_when": null,
        "symbol": null, "tracks": null, "offered_on": [], "pictures": null,
        "scope": "global", "requires_setting": true},
       {"name": "doctor", "label": "Doctor", "confirm": null, "offer_when": null,
        "symbol": null, "tracks": null, "offered_on": [], "pictures": null,
        "scope": "global", "requires_setting": false}
     ],
     "tracks": null, "cover": null}
    """#
  try scratch.write(status, to: "status.json")
  let script = #"""
    dir="$(dirname "$0")"
    if [ "$1" = "--mode" ] && [ "$2" = "status" ]; then
      exec /bin/cat "$dir/status.json"
    fi
    printf '%s\n' "$@" > "$dir/argv.txt"
    """#
  try scratch.write(script, to: "entry.sh")
  let settings = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
     "accepts": {"folders": true, "extensions": []},
     "settings": [
       {"key": "work", "label": "Work", "group": "Paths", "kind": "folder",
        "args": {"option": "--work"}, "required": true}
     ]}
    """#
  return StatusModel(
    settings: try JSONDecoder().decode(AppSettings.self, from: Data(settings.utf8)),
    showPriorHistory: true,
    tomlSwitchHome: scratch.path("home"),
    secretHome: scratch.path("home"))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func unreadableToolSettingsBlocksRunAndRequiresSettingGlobalButAllowsDoctor() async throws {
  let scratch = try LiveScratch()
  let model = try unreadableSettingsModel(in: scratch)
  var openedSettings = 0
  model.openSettings = { openedSettings += 1 }
  await model.readStatus()
  #expect(model.toolSettingsUnreadable)

  let detail = try #require(model.detail)
  let runAction = try #require(detail.actions.first { $0.name == ActionInfo.run })
  let sweepAction = try #require(detail.actions.first { $0.name == "sweep" })
  let doctorAction = try #require(detail.actions.first { $0.name == "doctor" })

  // 1. enqueue refuses and opens Settings.
  model.enqueue([URL(filePath: detail.item, directoryHint: .isDirectory)])
  #expect(await eventually { openedSettings == 1 })
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  // 2. request(run) refuses and opens Settings.
  model.request(.action(runAction, item: detail.item), on: detail)
  #expect(openedSettings == 2)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  // 3. requestGlobal(requiresSetting: true) refuses and opens Settings.
  model.requestGlobal(sweepAction)
  #expect(openedSettings == 3)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  // 4. requestGlobal(requiresSetting: false) runs.
  model.requestGlobal(doctorAction)
  #expect(openedSettings == 3)
  #expect(await eventually { FileManager.default.fileExists(atPath: scratch.path("argv.txt")) })
}

@MainActor
@Test func dismissStatusBarClearsTomlSwitchErrorAndMissingRevealUsesBasenameOnly() throws {
  let scratch = try LiveScratch()
  let model = try unreadableSettingsModel(in: scratch)
  model.tomlSwitchError = "failed"
  model.dismissStatusBar()
  #expect(model.tomlSwitchError == nil)

  let missingPath = "/private/secret/folder/missing-report.txt"
  let action = GlobalRecordAction(label: "Reveal", kind: .reveal, target: missingPath)
  model.performGlobalRecordAction(action)
  let line = try #require(model.statusLine)
  #expect(line.contains("missing-report.txt"))
  #expect(!line.contains("/private/secret/folder"))
}

@Test func seenAndPreferencesFilesAreWrittenAtMode0600() throws {
  let scratch = try LiveScratch()
  let seenPath = scratch.path("state/seen.json")
  let prefsPath = scratch.path("state/app-settings.json")
  try SeenFile.write(.fresh(now: .now), to: seenPath)
  try PreferencesFile.write(AppPreferences(), to: prefsPath)
  let seenMode =
    try FileManager.default.attributesOfItem(atPath: seenPath)[.posixPermissions] as? Int
  let prefsMode =
    try FileManager.default.attributesOfItem(atPath: prefsPath)[.posixPermissions] as? Int
  #expect(seenMode == 0o600)
  #expect(prefsMode == 0o600)
}
