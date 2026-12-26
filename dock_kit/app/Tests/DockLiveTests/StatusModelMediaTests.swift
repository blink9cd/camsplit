import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// What the pane shows of a finished run, end to end: a status printed by a script in a
// temporary folder of the test's own, the run records it names, and the images they name.
// No tool's real entry runs, and an executable outside a bundle posts no notification.

/// The manifest's opt-in keys, or none of them, as an app that declares none has it.
private enum Manifest {
  static let coverFlags =
    #", "row_thumbnail": true, "show_on_finished": true, "show_squareness": true"#
  static let media =
    #""media": {"before": "b", "after": "a", "before_label": "Before", "after_label": "After"},"#
  static let callouts =
    #", "callouts": [{"field": "off", "tone": "review", "text": "Cover is {how} off", "#
    + #""fallback_text": "Cover is off"}]"#
}

/// One finished run of *album* in *scratch*, its record holding *record* beside a schema and
/// one done track; returns its history row.
func finishedRun(
  _ number: Int, album: String, record: String, in scratch: borrowing LiveScratch
) throws -> String {
  let folder = try makeFolder("\(album)/.runs/\(number)", in: scratch)
  let track =
    #"{"name": "01 Song.mp3", "outcome": "fixed", "ended": 1, "changes": ["Title: A to B"]}"#
  let text = #"{"schema": 1, "tracks": [\#(track)]\#(record)}"#
  try Data(text.utf8).write(to: URL(filePath: folder + "/record.json"))
  return #"""
    {"job_id": "\#(jobID(number))", "item": "\#(scratch.path(album))", "action": "run",
     "exit_code": 0, "summary": "1 fixed", "started": "2026-12-08T09:00:00Z",
     "ended": "2026-12-08T09:01:00Z", "values": {"off": "1"},
     "record": ".runs/\#(number)/record.json"}
    """#
}

/// The job id of run *number*, of the shape the app takes.
func jobID(_ number: Int) -> String {
  String(format: "%020d-%08x", number, number)
}

/// Make the script print a status whose history is *history*, newest first; *opted* is
/// whether the manifest declares the keys these tests are about.
func writeFinishedStatus(
  _ history: [String], opted: Bool = true, in scratch: borrowing LiveScratch
) throws {
  let state = scratch.path("state")
  let tracks =
    #"{"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "name", "#
    + #""outcome": "outcome", "unreached": "ended", "details": [], "look_if_nonempty": [], "#
    + #""outcomes": {"fixed": "done"}\#(opted ? #", "changes": "changes", "run_notes": "notes""# : "")}"#
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null, "history": [\#(history.joined(separator: ","))],
     "skipped_history_lines": 0, \#(opted ? Manifest.media : "")
     "cover": {"files": ["cover.png"], "embedded": false\#(opted ? Manifest.coverFlags : "")},
     "actions": [{"name": "run", "label": "Fix", "confirm": null, "offer_when": null,
       "symbol": null, "tracks": null, "offered_on": ["run"], "pictures": null
       \#(opted ? Manifest.callouts : "")}],
     "tracks": \#(tracks)}
    """#
  try scratch.write(status, to: "status.json")
}

/// A model whose every command prints *scratch*'s `status.json`.
@MainActor
func liveModel(
  _ scratch: borrowing LiveScratch,
  swapLimit: Duration = StatusModel.swapLimit,
  showPriorHistory: Bool = true
) throws -> StatusModel {
  _ = NSApplication.shared
  try scratch.write("exec /bin/cat \"$(dirname \"$0\")/status.json\"\n", to: "entry.sh")
  let settings = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
     "accepts": {"folders": true, "extensions": []}}
    """#
  return StatusModel(
    settings: try JSONDecoder().decode(AppSettings.self, from: Data(settings.utf8)),
    swapLimit: swapLimit,
    showPriorHistory: showPriorHistory)
}

/// The labels of the pictures *model* shows, none when it shows no panel.
@MainActor
func labels(_ model: StatusModel) -> [String] {
  model.pictureStrip?.tiles.map(\.label) ?? []
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aFinishedRunShowsItsImagesNotesAndCallouts() async throws {
  let scratch = try LiveScratch()
  let run = try finishedRun(
    1, album: "Album",
    record: #", "b": null, "a": "after.png", "how": "3%", "notes": ["wrote cover.png"]"#,
    in: scratch)
  try pngData(side: 4).write(to: URL(filePath: scratch.path("Album/.runs/1/after.png")))
  try writeFinishedStatus([run], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(model.statusProblem == nil)
  #expect(await eventually { model.pictureStrip != nil })
  #expect(labels(model) == ["Before", "After"])
  #expect(model.pictureStrip?.tiles.first?.standIn == "No cover")
  #expect(model.pictureStrip?.tiles.last?.caption == "4 × 4 · 0 KB · square")
  #expect(model.runNotes == ["wrote cover.png"])
  #expect(model.callouts.map(\.text) == ["Cover is 3% off"])
  guard case .rows(let rows) = model.tracks else {
    Issue.record("no rows")
    return
  }
  #expect(rows.map(\.changes) == [["Title: A to B"]])
}

// A run from before the record held images falls back to the item's cover now, and its
// callout to the text that needs no record.
@MainActor
@Test(.timeLimit(.minutes(1)))
func anOlderRunFallsBackToTheCurrentCover() async throws {
  let scratch = try LiveScratch()
  let run = try finishedRun(1, album: "Album", record: "", in: scratch)
  try pngData(side: 4).write(to: URL(filePath: scratch.path("Album/cover.png")))
  try writeFinishedStatus([run], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(await eventually { model.pictureStrip != nil })
  #expect(labels(model) == ["Current"])
  #expect(model.pictureStrip?.tiles.first?.caption == "4 × 4 · 0 KB · square")
  #expect(model.runNotes.isEmpty)
  #expect(model.callouts.map(\.text) == ["Cover is off"])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anAppDeclaringNoneOfTheKeysShowsNoneOfThem() async throws {
  let scratch = try LiveScratch()
  let run = try finishedRun(
    1, album: "Album", record: #", "b": null, "a": null, "how": "3%", "notes": ["n"]"#, in: scratch)
  try pngData().write(to: URL(filePath: scratch.path("Album/cover.png")))
  try writeFinishedStatus([run], opted: false, in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(await eventually { if case .rows = model.tracks { true } else { false } })
  // Any load the rows started has ended once no strip follows for a while.
  #expect(!(await eventually(within: 0.5) { model.pictureStrip != nil }))
  #expect(model.runNotes.isEmpty && model.callouts.isEmpty)
  #expect(await model.rowThumbnail(item: scratch.path("Album")) == nil)
  guard case .rows(let rows) = model.tracks else { return }
  #expect(rows.map(\.changes) == [[]])
}

// Moving through the list faster than the images load leaves the last row's own on show.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aLateResultNeverShowsOnAnotherRow() async throws {
  let scratch = try LiveScratch()
  let slow = try finishedRun(
    2, album: "Slow", record: #", "b": "b.png", "a": "b.png", "how": "2%", "notes": ["slow"]"#,
    in: scratch)
  try blackPNGData(side: 9_000).write(to: URL(filePath: scratch.path("Slow/.runs/2/b.png")))
  let quick = try finishedRun(
    1, album: "Quick", record: #", "b": null, "how": "1%", "notes": ["quick"]"#, in: scratch)
  try writeFinishedStatus([slow, quick], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(model.selection == jobID(2))
  #expect(await eventually { model.runNotes == ["slow"] })
  model.select(jobID(1), origin: .hand)
  // At once, before anything of the new row is read, nothing of the old one shows.
  #expect(model.pictureStrip == nil && model.runNotes.isEmpty && model.callouts.isEmpty)
  #expect(await eventually { model.pictureStrip != nil })
  let own = ["No cover", "Not recorded"]
  #expect(model.pictureStrip?.tiles.map(\.standIn) == own)
  #expect(!(await eventually(within: 1) { model.pictureStrip?.tiles.map(\.standIn) != own }))
  #expect(model.runNotes == ["quick"])
  #expect(model.callouts.map(\.text) == ["Cover is 1% off"])
}

// A newer run of the item takes the callouts off the older row, and has the cover and the
// Done list's thumbnail read again.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aNewerRunOfTheItemReadsItsCoverAgain() async throws {
  let scratch = try LiveScratch()
  let item = scratch.path("Album")
  let first = try finishedRun(1, album: "Album", record: "", in: scratch)
  try pngData(side: 4).write(to: URL(filePath: item + "/cover.png"))
  try writeFinishedStatus([first], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  model.select(jobID(1), origin: .hand)
  #expect(await eventually { model.pictureStrip != nil })
  let before = try #require(await model.rowThumbnail(item: item))
  #expect(widestPixels(before) == 4)
  let epoch = model.thumbnailEpochs.current(item)

  try pngData(side: 5).write(to: URL(filePath: item + "/cover.png"))
  let second = try finishedRun(2, album: "Album", record: "", in: scratch)
  try writeFinishedStatus([second, first], in: scratch)
  await model.readStatus()
  #expect(model.selection == jobID(1))
  #expect(model.callouts.isEmpty)
  #expect(
    await eventually {
      model.pictureStrip?.tiles.first?.caption == "5 × 5 · 0 KB · square"
    })
  #expect(model.thumbnailEpochs.current(item) != epoch)
  let after = try #require(await model.rowThumbnail(item: item))
  #expect(widestPixels(after) == 5)
}
