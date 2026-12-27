import DockCore
import Foundation
import Testing

@testable import DockLive

// The Settings window's tool settings file at the file system, and a run's record read
// under the folder its row names: its record base when it has one, else its item.

/// Two declarations: a number and a folder.
private func declared() throws -> [SettingSpec] {
  let text = """
    [{"key": "gap", "label": "Gap", "group": "Split", "kind": "number"},
     {"key": "work", "label": "Work", "group": "Output", "kind": "folder"}]
    """
  return try JSONDecoder().decode([SettingSpec].self, from: Data(text.utf8))
}

@Test func toolSettingsAreWrittenWholeIntoAPrivateFolderAndReadBack() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/\(ToolSettingsFile.fileName)")
  // Missing: no values, nothing written yet.
  #expect(ToolSettingsStore.read(path: file).isEmpty)
  #expect(!FileManager.default.fileExists(atPath: file))
  let values: [String: SettingValue] = ["gap": .number(2), "work": .text("/w")]
  try ToolSettingsStore.write(values, declared: try declared(), to: file)
  let mode =
    try FileManager.default.attributesOfItem(atPath: scratch.path("state"))[
      .posixPermissions] as? Int
  #expect(mode == 0o700)
  // The file itself is private too, as the manifest's doc says, from the moment it exists.
  let fileMode = try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(fileMode == 0o600)
  #expect(try Data(contentsOf: URL(filePath: file)) == ToolSettingsFile.data(values))
  // A rewrite keeps it private, and leaves no temporary file behind.
  try ToolSettingsStore.write(["gap": .number(3)], declared: try declared(), to: file)
  let rewritten = try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(rewritten == 0o600)
  let left = try FileManager.default.contentsOfDirectory(atPath: scratch.path("state"))
  #expect(left == [ToolSettingsFile.fileName])
  try ToolSettingsStore.write(values, declared: try declared(), to: file)
  #expect(ToolSettingsStore.read(path: file) == values)
}

@Test func aKeyNoSettingDeclaresIsNeverWritten() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/\(ToolSettingsFile.fileName)")
  try ToolSettingsStore.write(
    ["gap": .number(2), "stale": .on(true)], declared: try declared(), to: file)
  #expect(ToolSettingsStore.read(path: file) == ["gap": .number(2)])
}

@Test func anOversizedOrLinkedToolSettingsFileReadsAsUnreadable() throws {
  let scratch = try LiveScratch()
  #expect(ToolSettingsStore.load(path: scratch.path("missing.json")) == .loaded([:]))
  let padding = String(repeating: " ", count: ToolSettingsFile.maxBytes)
  try scratch.write(#"{"schema": 1, "values": {"gap": 2}}"# + padding, to: "big.json")
  #expect(ToolSettingsStore.read(path: scratch.path("big.json")).isEmpty)
  #expect(ToolSettingsStore.load(path: scratch.path("big.json")) == .unreadable)
  try FileManager.default.createDirectory(
    atPath: scratch.path("folder.json"), withIntermediateDirectories: false)
  #expect(ToolSettingsStore.read(path: scratch.path("folder.json")).isEmpty)
  #expect(ToolSettingsStore.load(path: scratch.path("folder.json")) == .unreadable)
  try scratch.write(#"{"schema": 1, "values": {"gap": 2}}"#, to: "real.json")
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("link.json"), withDestinationPath: scratch.path("real.json"))
  #expect(ToolSettingsStore.read(path: scratch.path("link.json")).isEmpty)
  #expect(ToolSettingsStore.load(path: scratch.path("link.json")) == .unreadable)
}

@Test func anOversizedToolSettingsWriteIsRefused() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/\(ToolSettingsFile.fileName)")
  let big = String(repeating: "x", count: ToolSettingsFile.maxBytes + 1)
  #expect(throws: ToolSettingsWriteError.self) {
    try ToolSettingsStore.write(["work": .text(big)], declared: try declared(), to: file)
  }
  #expect(!FileManager.default.fileExists(atPath: file))
}

@Test func moveAsideAndResetHandlesMissingCorruptAndSymlink() throws {
  let scratch = try LiveScratch()
  let missing = scratch.path("missing/\(ToolSettingsFile.fileName)")
  #expect(try ToolSettingsStore.moveAsideAndReset(path: missing, declared: try declared()) == nil)
  #expect(ToolSettingsStore.load(path: missing) == .loaded([:]))

  let corrupt = scratch.path("corrupt/\(ToolSettingsFile.fileName)")
  try FileManager.default.createDirectory(
    atPath: scratch.path("corrupt"), withIntermediateDirectories: true)
  try "{broken".write(toFile: corrupt, atomically: true, encoding: .utf8)
  let backup = try #require(
    try ToolSettingsStore.moveAsideAndReset(
      path: corrupt, declared: try declared(), stamp: "20261225T180000Z"))
  #expect(backup.contains("tool-settings.json.corrupt-20261225T180000Z-"))
  #expect(try String(contentsOfFile: backup, encoding: .utf8) == "{broken")
  #expect(ToolSettingsStore.load(path: corrupt) == .loaded([:]))

  let outside = scratch.path("outside.json")
  try "keep".write(toFile: outside, atomically: true, encoding: .utf8)
  let link = scratch.path("linked/\(ToolSettingsFile.fileName)")
  try FileManager.default.createDirectory(
    atPath: scratch.path("linked"), withIntermediateDirectories: true)
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: outside)
  let linkBackup = try #require(
    try ToolSettingsStore.moveAsideAndReset(
      path: link, declared: try declared(), stamp: "20261225T180001Z"))
  #expect(FileManager.default.fileExists(atPath: linkBackup))
  #expect(try String(contentsOfFile: outside, encoding: .utf8) == "keep")
  #expect(ToolSettingsStore.load(path: link) == .loaded([:]))
}

/// A status listing one finished run of *item* whose record is *record*, under *base*
/// when given.
private func detail(item: String, record: String, base: String?) throws -> RunDetail {
  let baseField = base.map { #", "record_base": "\#($0)""# } ?? ""
  let text = """
    {"format": 1, "name": "example-tool", "state_dir": "/state",
     "history_file": "/state/history.jsonl", "notifications_file": "/state/n.json",
     "draining": false, "waiting": [], "running": null,
     "history": [{"job_id": "00000001765180000000-3fa2c91e", "item": "\(item)",
       "action": "run", "exit_code": 0, "summary": "done", "started": "2026-12-08T09:00:00Z",
       "ended": "2026-12-08T09:05:00Z", "values": {},
       "record": "\(record)"\(baseField)}],
     "skipped_history_lines": 0, "history_total": 1, "cleared_items": [],
     "actions": [{"name": "run", "label": "Process", "confirm": null, "offer_when": null}]}
    """
  let status = try StatusDecode.decode(Data(text.utf8)).get()
  return try #require(RunDetails.detail(jobID: "00000001765180000000-3fa2c91e", in: status))
}

@Test func aRecordIsReadUnderItsRowsRecordBase() throws {
  let scratch = try LiveScratch()
  let files = FileManager.default
  try files.createDirectory(atPath: scratch.path("work/run-1"), withIntermediateDirectories: true)
  try scratch.write("{}", to: "work/run-1/record.json")
  // The item holds no record and need not exist: the base is the folder read under.
  let based = try detail(
    item: scratch.path("tape.mov"), record: "run-1/record.json", base: scratch.path("work"))
  #expect(RecordFile.read(based, maxBytes: 10) == Data("{}".utf8))
}

@Test func aRecordBehindALinkOutOfItsBaseIsRefused() throws {
  let scratch = try LiveScratch()
  let files = FileManager.default
  try files.createDirectory(atPath: scratch.path("work"), withIntermediateDirectories: true)
  try files.createDirectory(atPath: scratch.path("outside"), withIntermediateDirectories: true)
  try scratch.write("{}", to: "outside/record.json")
  try files.createSymbolicLink(
    atPath: scratch.path("work/run-2"), withDestinationPath: scratch.path("outside"))
  let escaping = try detail(
    item: scratch.path("tape.mov"), record: "run-2/record.json", base: scratch.path("work"))
  #expect(RecordFile.read(escaping, maxBytes: 10) == nil)
}

@Test func aRecordWithNoBaseIsReadUnderItsItem() throws {
  let scratch = try LiveScratch()
  try FileManager.default.createDirectory(
    atPath: scratch.path("Album/.tool"), withIntermediateDirectories: true)
  try scratch.write("{}", to: "Album/.tool/record.json")
  let plain = try detail(item: scratch.path("Album"), record: ".tool/record.json", base: nil)
  #expect(RecordFile.read(plain, maxBytes: 10) == Data("{}".utf8))
}

@Test func fileExistsAcceptsRegularFilesAndSymlinksToFilesOnly() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("tool")
  try scratch.write("ok", to: "tool")
  let link = scratch.path("tool-link")
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: file)
  let folder = scratch.path("dir")
  try FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: false)
  let fifo = scratch.path("pipe")
  #expect(mkfifo(fifo, 0o600) == 0)

  #expect(StatusModel.fileExists(file))
  #expect(StatusModel.fileExists(link))
  #expect(!StatusModel.fileExists(folder))
  #expect(!StatusModel.fileExists(fifo))
  #expect(!StatusModel.fileExists(scratch.path("missing")))
}

@Test @MainActor func statusBarTextStaysVisibleWhenToolSettingsAreUnreadable() throws {
  let settingsJSON = """
    {"name": "example-tool", "display_name": "Example", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "/bin/echo",
     "accepts": {"folders": true, "extensions": []},
     "settings": [{"key": "gap", "label": "Gap", "group": "Split", "kind": "number"}]}
    """
  let appSettings = try JSONDecoder().decode(AppSettings.self, from: Data(settingsJSON.utf8))
  let model = StatusModel(settings: appSettings)
  #expect(model.statusBarText == nil)
  model.toolSettingsUnreadable = true
  model.statusLine = ToolSettingsFile.unreadableMessage
  // Selecting a run row or dismissing clears statusLine, but unreadable settings stay surfaced.
  model.dismissStatusBar()
  #expect(model.statusLine == nil)
  #expect(model.statusBarText == ToolSettingsFile.unreadableMessage)
  model.toolSettingsUnreadable = false
  #expect(model.statusBarText == nil)
}
