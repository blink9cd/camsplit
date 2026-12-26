import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// Requesting a `pick_file` action: canceling queues nothing, picking a file with a confirm
// template opens a sheet with `{file_name}` filled and queues with `--file` on confirm, and
// picking a file without a confirm queues directly with `--file`.

/// Build a status document with one finished run and two `pick_file` item actions
/// (`choose-cover` with confirm, `apply-art` without), plus an entry script that logs
/// `enqueue-and-drain` argv lines to `argv.txt` and prints `status.json` for `status`.
@MainActor
private func pickFileModel(in scratch: borrowing LiveScratch) throws -> StatusModel {
  _ = NSApplication.shared
  let run = try finishedRun(1, album: "Album", record: "", in: scratch)
  let state = scratch.path("state")
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null, "history": [\#(run)],
     "skipped_history_lines": 0,
     "actions": [
       {"name": "run", "label": "Fix", "confirm": null, "offer_when": null,
        "symbol": null, "tracks": null, "offered_on": ["run"], "pictures": null},
       {"name": "choose-cover", "label": "Choose cover\u2026",
        "confirm": "Use {file_name} for {item_name}?", "offer_when": null,
        "symbol": "photo", "tracks": null, "offered_on": ["run"], "pictures": null,
        "pick_file": {"extensions": ["jpg", "png"], "prompt": "Choose cover image"}},
       {"name": "apply-art", "label": "Apply art\u2026",
        "confirm": null, "offer_when": null,
        "symbol": null, "tracks": null, "offered_on": ["run"], "pictures": null,
        "pick_file": {"extensions": ["png"], "prompt": "Pick art"}},
       {"name": "use-track-cover", "label": "Use track's cover\u2026",
        "confirm": "Use {file_name} for {item_name}?", "offer_when": null,
        "symbol": "music.note", "tracks": null, "offered_on": ["run"], "pictures": null,
        "pick_file": {"extensions": ["mp3"], "prompt": "Choose a track", "in_item": true}}
     ],
     "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "name",
       "outcome": "outcome", "unreached": "ended", "details": [], "look_if_nonempty": [],
       "outcomes": {"fixed": "done"}}}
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
     "accepts": {"folders": true, "extensions": []}}
    """#
  return StatusModel(
    settings: try JSONDecoder().decode(AppSettings.self, from: Data(settings.utf8)),
    showPriorHistory: true)
}

/// The logged argv lines at *path*, or nil when the file has not been written.
private func loggedArgv(at path: String) -> [String]? {
  guard let text = try? String(contentsOfFile: path, encoding: .utf8) else {
    return nil
  }
  return text.split(separator: "\n", omittingEmptySubsequences: false).dropLast().map(String.init)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func pickFileCancelDoesNothing() async throws {
  let scratch = try LiveScratch()
  let model = try pickFileModel(in: scratch)
  await model.readStatus()
  let detail = try #require(model.detail)
  let action = try #require(detail.actions.first { $0.name == "choose-cover" })
  var seenSpec: FilePickSpec?
  var seenDir: String?
  model.pickFile = { spec, dir in
    seenSpec = spec
    seenDir = dir
    return nil
  }
  model.request(.action(action, item: detail.item), on: detail)
  #expect(seenSpec == FilePickSpec(extensions: ["jpg", "png"], prompt: "Choose cover image"))
  #expect(seenDir == nil)
  #expect(model.sheet == nil)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func pickFileWithConfirmOpensSheetAndQueuesWithFile() async throws {
  let scratch = try LiveScratch()
  let model = try pickFileModel(in: scratch)
  await model.readStatus()
  let detail = try #require(model.detail)
  let action = try #require(detail.actions.first { $0.name == "choose-cover" })
  let chosen = scratch.path("picked/front cover.jpg")
  model.pickFile = { _, _ in URL(filePath: chosen) }

  model.request(.action(action, item: detail.item), on: detail)
  let pending = try #require(model.sheet)
  #expect(pending.text == "Use front cover.jpg for Album?")
  #expect(pending.title == "Choose cover\u{2026}")
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  model.sheet = nil
  model.perform(pending.answer)
  let argvPath = scratch.path("argv.txt")
  #expect(await eventually { loggedArgv(at: argvPath) != nil })
  let argv = try #require(loggedArgv(at: argvPath))
  #expect(
    argv == [
      "--mode", "enqueue-and-drain", "--action", "choose-cover",
      "--items", detail.item, "--file", chosen,
    ])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func pickFileWithoutConfirmQueuesDirectlyWithFile() async throws {
  let scratch = try LiveScratch()
  let model = try pickFileModel(in: scratch)
  await model.readStatus()
  let detail = try #require(model.detail)
  let action = try #require(detail.actions.first { $0.name == "apply-art" })
  let chosen = scratch.path("art.png")
  model.pickFile = { _, _ in URL(filePath: chosen) }

  model.request(.action(action, item: detail.item), on: detail)
  #expect(model.sheet == nil)
  let argvPath = scratch.path("argv.txt")
  #expect(await eventually { loggedArgv(at: argvPath) != nil })
  let argv = try #require(loggedArgv(at: argvPath))
  #expect(
    argv == [
      "--mode", "enqueue-and-drain", "--action", "apply-art",
      "--items", detail.item, "--file", chosen,
    ])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func pickFileInItemPassesItemDirectoryAndAcceptsInsideFile() async throws {
  let scratch = try LiveScratch()
  let model = try pickFileModel(in: scratch)
  await model.readStatus()
  let detail = try #require(model.detail)
  let action = try #require(detail.actions.first { $0.name == "use-track-cover" })
  try FileManager.default.createDirectory(
    atPath: detail.item, withIntermediateDirectories: true)
  let trackURL = URL(filePath: detail.item).appendingPathComponent("01 Track.mp3")
  try Data("mp3".utf8).write(to: trackURL)
  let expectedPath = try #require(ItemURLs.canonicalPath(trackURL))

  var seenDir: String?
  model.pickFile = { _, dir in
    seenDir = dir
    return trackURL
  }

  model.request(.action(action, item: detail.item), on: detail)
  #expect(seenDir == detail.item)
  #expect(model.statusLine == nil)
  let pending = try #require(model.sheet)
  #expect(pending.text == "Use 01 Track.mp3 for Album?")

  model.sheet = nil
  model.perform(pending.answer)
  let argvPath = scratch.path("argv.txt")
  #expect(await eventually { loggedArgv(at: argvPath) != nil })
  let argv = try #require(loggedArgv(at: argvPath))
  #expect(
    argv == [
      "--mode", "enqueue-and-drain", "--action", "use-track-cover",
      "--items", detail.item, "--file", expectedPath,
    ])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func pickFileInItemRefusesOutsideFileAndItemItself() async throws {
  let scratch = try LiveScratch()
  let model = try pickFileModel(in: scratch)
  await model.readStatus()
  let detail = try #require(model.detail)
  let action = try #require(detail.actions.first { $0.name == "use-track-cover" })
  try FileManager.default.createDirectory(
    atPath: detail.item, withIntermediateDirectories: true)
  let outsideURL = URL(filePath: scratch.path("outside.mp3"))
  try Data("mp3".utf8).write(to: outsideURL)

  model.pickFile = { _, _ in outsideURL }
  model.request(.action(action, item: detail.item), on: detail)
  #expect(model.sheet == nil)
  #expect(model.statusLine == "Choose a file inside Album.")
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  model.statusLine = nil
  model.pickFile = { _, _ in URL(filePath: detail.item) }
  model.request(.action(action, item: detail.item), on: detail)
  #expect(model.sheet == nil)
  #expect(model.statusLine == "Choose a file inside Album.")
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))
}

private func writeExemptGlobalFixture(in scratch: borrowing LiveScratch) throws -> AppSettings {
  let state = scratch.path("state")
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null, "history": [], "skipped_history_lines": 0,
     "actions": [
       {"name": "run", "label": "Run", "confirm": null, "offer_when": null},
       {"name": "doctor", "label": "Doctor", "confirm": null, "offer_when": null,
        "scope": "global", "requires_setting": false},
       {"name": "sweep", "label": "Sweep", "confirm": null, "offer_when": null,
        "scope": "global"}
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
  let settingsJSON = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
     "accepts": {"folders": true, "extensions": []},
     "settings": [{"key": "work", "label": "Work folder", "group": "Output",
       "kind": "folder", "required": true}]}
    """#
  return try JSONDecoder().decode(AppSettings.self, from: Data(settingsJSON.utf8))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func exemptGlobalActionRunsEvenWhenSettingNoticeIsActive() async throws {
  _ = NSApplication.shared
  let scratch = try LiveScratch()
  let settings = try writeExemptGlobalFixture(in: scratch)
  let model = StatusModel(settings: settings)
  var openedSettings = 0
  model.openSettings = { openedSettings += 1 }
  await model.readStatus()
  let doc = try #require(model.status)
  let doctor = try #require(doc.actions.first { $0.name == "doctor" })
  let sweep = try #require(doc.actions.first { $0.name == "sweep" })

  // Non-exempt global action is blocked and opens Settings.
  model.requestGlobal(sweep)
  #expect(openedSettings == 1)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("argv.txt")))

  // Exempt global action bypasses settingNotice and runs immediately.
  model.requestGlobal(doctor)
  #expect(openedSettings == 1)
  let argvPath = scratch.path("argv.txt")
  #expect(await eventually { loggedArgv(at: argvPath) != nil })
  #expect(loggedArgv(at: argvPath) == ["--mode", "enqueue-and-drain", "--action", "doctor"])

  // StatusBar dismiss clears both statusLine and statusProblem.
  model.statusLine = "Temporary error"
  model.dismissStatusBar()
  #expect(model.statusLine == nil)
  #expect(model.statusProblem == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func performGlobalRecordActionRoutesOpenSecretAndOpenSettings() async throws {
  _ = NSApplication.shared
  let scratch = try LiveScratch()
  let settingsJSON = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
     "accepts": {"folders": true, "extensions": []},
     "secrets": [{"id": "api_token", "label": "API Token", "target": "~/.cfg/tok",
       "format": "raw"}]}
    """#
  let settings = try JSONDecoder().decode(AppSettings.self, from: Data(settingsJSON.utf8))
  let model = StatusModel(settings: settings)
  var openedSettings = 0
  model.openSettings = { openedSettings += 1 }

  model.performGlobalRecordAction(
    GlobalRecordAction(label: "Set token", kind: .openSecret, target: "api_token"))
  #expect(model.secretFocus == "api_token")
  #expect(model.settingsFocus == nil)
  #expect(openedSettings == 1)

  model.secretFocus = nil
  model.performGlobalRecordAction(
    GlobalRecordAction(label: "Open Settings", kind: .openSettings, target: "work"))
  #expect(model.settingsFocus == "work")
  #expect(model.secretFocus == nil)
  #expect(openedSettings == 2)
}

private func writeGlobalRecordFixture(
  in scratch: borrowing LiveScratch, jid: String
) throws -> AppSettings {
  let state = scratch.path("state")
  let globalRecord = #"""
    {"schema": 1, "title": "Doctor report",
     "items": [{"name": "ffmpeg", "status": "ok", "detail": "Found."}]}
    """#
  try FileManager.default.createDirectory(
    atPath: scratch.path("state/records"), withIntermediateDirectories: true)
  try scratch.write(globalRecord, to: "state/records/\(jid).json")
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null,
     "history": [
       {"job_id": "\#(jid)", "item": "", "action": "doctor", "exit_code": 0,
        "summary": "1 ok", "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
        "values": {}, "record": "records/\#(jid).json", "record_base": "\#(state)"}
     ],
     "skipped_history_lines": 0,
     "actions": [
       {"name": "run", "label": "Run", "confirm": null, "offer_when": null},
       {"name": "doctor", "label": "Doctor", "confirm": null, "offer_when": null,
        "scope": "global", "requires_setting": false}
     ],
     "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "name",
       "outcome": "outcome", "unreached": "ended", "details": [], "look_if_nonempty": [],
       "outcomes": {"fixed": "done"}}}
    """#
  try scratch.write(status, to: "status.json")
  let script = #"""
    dir="$(dirname "$0")"
    exec /bin/cat "$dir/status.json"
    """#
  try scratch.write(script, to: "entry.sh")
  let settingsJSON = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
     "accepts": {"folders": true, "extensions": []}}
    """#
  return try JSONDecoder().decode(AppSettings.self, from: Data(settingsJSON.utf8))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func statusModelDecodesGlobalRecordWhenTopLevelTracksDeclared() async throws {
  _ = NSApplication.shared
  let scratch = try LiveScratch()
  let jid = "00000001765180000001-00000001"
  let settings = try writeGlobalRecordFixture(in: scratch, jid: jid)
  let model = StatusModel(settings: settings, showPriorHistory: true)
  await model.readStatus()
  model.select(jid, origin: .hand)
  #expect(model.detail?.usesGlobalRecord == true)
  #expect(model.detail?.tracks == nil)
  let decoded = await eventually {
    if case .global(let record) = model.tracks {
      return record.title == "Doctor report" && record.items.count == 1
    }
    return false
  }
  #expect(decoded)
}
