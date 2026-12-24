import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// Runs that share one record file, as an undo and the run it undoes do, each still showing
// its own; and a finished run that kept no record of its own. Every status is printed by a
// script in a temporary folder of the test's own.

/// A run and its undo, which read one record: the undo's images are the run's, swapped.
private let actions = #"""
  [{"name": "run", "label": "Fix", "confirm": null, "offer_when": null, "offered_on": ["run"]},
   {"name": "undo", "label": "Undo", "confirm": null, "offer_when": null, "offered_on": ["run"],
    "media": {"before": "a", "after": "b", "before_label": "Fixed", "after_label": "Restored"},
    "callouts": [{"field": "off", "tone": "review", "text": "Cover is {how} off",
                  "fallback_text": "Cover is off"}]}]
  """#

/// An app with both cover keys and the images of a run declared.
private let opted = #"""
  "media": {"before": "b", "after": "a", "before_label": "Before", "after_label": "After"},
  "cover": {"files": ["cover.png"], "embedded": true, "row_thumbnail": true,
            "show_on_finished": true}
  """#

/// The history row of finished run *number* of *item*, whose record is the file *record* in
/// it, or none.
private func row(
  _ number: Int, action: String = "run", item: String, record: String? = "record.json"
) -> String {
  #"""
  {"job_id": "\#(jobID(number))", "item": "\#(item)", "action": "\#(action)",
   "exit_code": 0, "summary": "done", "started": "2026-12-08T09:00:00Z",
   "ended": "2026-12-08T09:01:00Z", "values": {"off": "1"},
   "record": \#(record.map { "\"\($0)\"" } ?? "null")}
  """#
}

/// Make the script print a status of *history*, newest first, and *running*.
private func writeStatus(
  _ history: [String], running: String = "null", keys: String = opted,
  actions: String = actions, in scratch: borrowing LiveScratch
) throws {
  let state = scratch.path("state")
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": \#(running), "history": [\#(history.joined(separator: ","))],
     "skipped_history_lines": 0, \#(keys), "actions": \#(actions),
     "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "name",
       "outcome": "outcome", "unreached": "ended", "details": [], "look_if_nonempty": [],
       "outcomes": {"fixed": "done"}, "run_notes": "notes"}}
    """#
  try scratch.write(status, to: "status.json")
}

/// Write the album's one record: its note, its two images, and its one track.
private func writeRecord(
  note: String, before: String = "small.png", after: String = "large.png",
  track: String = "01.mp3", to name: String = "Album/record.json",
  in scratch: borrowing LiveScratch
) throws {
  try scratch.write(
    #"""
    {"schema": 1, "notes": ["\#(note)"], "b": "\#(before)", "a": "\#(after)", "how": "\#(note)",
     "tracks": [{"name": "\#(track)", "outcome": "fixed", "ended": 1}]}
    """#, to: name)
}

/// An album with images 4, 5 and 6 pixels wide and its record; returns its path.
private func makeAlbum(in scratch: borrowing LiveScratch) throws -> String {
  let album = try makeFolder("Album", in: scratch)
  for (name, side) in [("small", 4), ("large", 5), ("other", 6)] {
    try pngData(side: side).write(to: URL(filePath: album + "/\(name).png"))
  }
  try writeRecord(note: "one", in: scratch)
  return album
}

/// Each tile *model* shows, as its label and its picture's width or what stands in for it.
@MainActor
private func tiles(_ model: StatusModel) -> [String] {
  model.pictureStrip?.tiles.map { tile in
    "\(tile.label) \(tile.image.map { "\(widestPixels($0))" } ?? tile.standIn)"
  } ?? []
}

/// Whether *model* comes to show *expected* with *notes*, with no status read meanwhile.
@MainActor
private func shows(_ expected: [String], notes: [String], _ model: StatusModel) async -> Bool {
  let shown = await eventually { tiles(model) == expected && model.runNotes == notes }
  if !shown { print("shown instead:", tiles(model), model.runNotes) }
  return shown
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func rowsSharingARecordEachShowTheirOwnSideOfIt() async throws {
  let scratch = try LiveScratch()
  let album = try makeAlbum(in: scratch)
  try writeStatus([row(2, action: "undo", item: album), row(1, item: album)], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(model.selection == jobID(2))
  let undone = ["Fixed 5", "Restored 4"]
  #expect(await shows(undone, notes: ["one"], model))
  #expect(model.callouts.map(\.text) == ["Cover is one off"])
  model.select(jobID(1), origin: .hand)
  #expect(await shows(["Before 4", "After 5"], notes: ["one"], model))
  #expect(model.callouts.isEmpty)
  model.select(jobID(2), origin: .hand)
  #expect(await shows(undone, notes: ["one"], model))
  #expect(model.callouts.map(\.text) == ["Cover is one off"])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aSharedRecordRewrittenBetweenTwoRowsIsReadAgain() async throws {
  let scratch = try LiveScratch()
  let album = try makeAlbum(in: scratch)
  try writeStatus([row(2, action: "undo", item: album), row(1, item: album)], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(await shows(["Fixed 5", "Restored 4"], notes: ["one"], model))
  try writeRecord(note: "two", after: "other.png", in: scratch)
  model.select(jobID(1), origin: .hand)
  #expect(await shows(["Before 4", "After 6"], notes: ["two"], model))
  try writeRecord(note: "three", in: scratch)
  model.select(jobID(2), origin: .hand)
  #expect(await shows(["Fixed 5", "Restored 4"], notes: ["three"], model))
}

// The undo is first seen already finished, its run selected all the while. The second case
// is a run of another item that names the same file.
@MainActor
@Test(.timeLimit(.minutes(1)), arguments: [true, false])
func aRunThatRewroteTheSelectedRecordHasItReadAgain(sameItem: Bool) async throws {
  let scratch = try LiveScratch()
  let album = try makeAlbum(in: scratch)
  let first = row(1, item: album)
  try writeStatus([first], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  model.select(jobID(1), origin: .hand)
  #expect(await shows(["Before 4", "After 5"], notes: ["one"], model))
  try writeRecord(note: "two", after: "other.png", in: scratch)
  let second =
    sameItem
    ? row(2, action: "undo", item: album)
    : row(2, action: "undo", item: scratch.path(""), record: "Album/record.json")
  try writeStatus([second, first], in: scratch)
  await model.readStatus()
  #expect(model.selection == jobID(1))
  #expect(await shows(["Before 4", "After 6"], notes: ["two"], model))
}

// A running row's record is read again on a progress line, and not without one.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aRunningRecordIsReadOncePerProgressLine() async throws {
  let scratch = try LiveScratch()
  let album = try makeAlbum(in: scratch)
  func running(_ progress: String) -> String {
    #"""
    {"job_id": "\#(jobID(3))", "item": "\#(album)", "action": "run", "pid": 1,
     "started": "2026-12-08T09:00:00Z", "progress": "\#(progress)", "grace_s": 10,
     "record": "record.json"}
    """#
  }
  try writeStatus([row(1, item: album)], running: running("1 of 2"), in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(model.statusProblem == nil && model.selectionIsRunning)
  #expect(await eventually { model.runNotes == ["one"] })
  try writeRecord(note: "two", in: scratch)
  await model.readStatus()
  #expect(!(await eventually(within: 0.5) { model.runNotes != ["one"] }))
  try writeStatus([row(1, item: album)], running: running("2 of 2"), in: scratch)
  await model.readStatus()
  #expect(await eventually { model.runNotes == ["two"] })
  // The pane follows it as it goes, and through its finish.
  #expect(model.shown?.notes == ["two"] && model.shown?.detail.record == nil)
  try writeStatus([row(3, item: album), row(1, item: album)], in: scratch)
  await model.readStatus()
  #expect(model.selection == jobID(3) && model.shown?.detail.record != nil)
  #expect(model.shown?.progress == nil)
  #expect(await eventually { model.shown?.strip?.tiles.count == 2 })
}

/// An album whose only cover is the picture its second track carries, 7 pixels wide, and
/// the record that names that track; returns its path.
private func makeEmbeddedAlbum(in scratch: borrowing LiveScratch) throws -> String {
  let album = try makeFolder("Album", in: scratch)
  try mp3Data(picture: pngData(side: 7)).write(to: URL(filePath: album + "/02.mp3"))
  try writeRecord(note: "one", track: "02.mp3", in: scratch)
  return album
}

// The newest run made no record, or left one that cannot be read: the cover is found
// through an older run's tracks, as the row's thumbnail is.
@MainActor
@Test(.timeLimit(.minutes(1)), arguments: [nil, "missing.json"])
func aRunWithNoTracksShowsTheEmbeddedCover(record: String?) async throws {
  let scratch = try LiveScratch()
  let album = try makeEmbeddedAlbum(in: scratch)
  try writeStatus([row(2, item: album, record: record), row(1, item: album)], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(model.selection == jobID(2))
  #expect(await shows(["Current 7"], notes: [], model))
  #expect(model.shown?.strip?.tiles.count == 1)
  let thumbnail = try #require(await model.rowThumbnail(item: album))
  #expect(widestPixels(thumbnail) == 7)
}

// An app with neither cover key keeps what it showed: its own run's tracks and no other's.
@MainActor
@Test(.timeLimit(.minutes(1)))
func anAppWithNoCoverKeysLooksInItsOwnTracksOnly() async throws {
  let scratch = try LiveScratch()
  let album = try makeEmbeddedAlbum(in: scratch)
  try pngData(side: 3).write(to: URL(filePath: album + "/proposed.png"))
  let pictured = #"""
    [{"name": "run", "label": "Fix", "confirm": null, "offer_when": null, "offered_on": ["run"],
      "pictures": [{"label": "Proposed", "files": ["proposed.png"], "action": "use"}]},
     {"name": "use", "label": "Use", "confirm": null, "offer_when": null, "offered_on": ["run"]}]
    """#
  try writeStatus(
    [row(2, item: album, record: "missing.json"), row(1, item: album)],
    keys: #""cover": {"files": ["cover.png"], "embedded": true}"#, actions: pictured, in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(await shows(["Current No cover", "Proposed 3"], notes: [], model))
}
