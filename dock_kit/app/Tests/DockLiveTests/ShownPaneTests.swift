import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// What the pane draws as the selection moves: the run on show, whole, until the next one's
// record and pictures are read, then the next one, whole.

/// Two finished runs of two albums, each naming an image *side* pixels wide.
private func twoRuns(side: Int, in scratch: borrowing LiveScratch) throws {
  var rows: [String] = []
  for (number, album) in [(2, "Second"), (1, "First")] {
    let row = try finishedRun(
      number, album: album,
      record: #", "b": "b.png", "a": "b.png", "how": "\#(number)%", "notes": ["\#(album)"]"#,
      in: scratch)
    try blackPNGData(side: side).write(
      to: URL(filePath: scratch.path("\(album)/.runs/\(number)/b.png")))
    rows.append(row)
  }
  try writeFinishedStatus(rows, in: scratch)
}

/// The run *model* draws, by number, or nil for an empty pane.
@MainActor
private func shownJob(_ model: StatusModel) -> String? { model.shown?.detail.row.id }

/// Whether everything *model* draws is on show, and all of it *album*'s.
@MainActor
private func isWhole(_ model: StatusModel, album: String) -> Bool {
  guard let shown = model.shown, case .rows = shown.tracks else { return false }
  return shown.detail.row.title == album && shown.notes == [album]
    && shown.callouts.count == 1 && shown.strip != nil
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theLastRunStaysWholeUntilTheNextIsReady() async throws {
  let scratch = try LiveScratch()
  try twoRuns(side: 3_000, in: scratch)
  let model = try liveModel(scratch, swapLimit: .seconds(30))
  await model.readStatus()
  #expect(await eventually { isWhole(model, album: "Second") })
  #expect(model.paneIsCurrent)

  model.select(jobID(1), origin: .hand)
  #expect(isWhole(model, album: "Second"))
  #expect(!model.paneIsCurrent)
  // Nothing in between is ever drawn: each look finds one run or the other, whole.
  var halves = 0
  let arrived = await eventually {
    if !isWhole(model, album: "Second") && !isWhole(model, album: "First") { halves += 1 }
    return shownJob(model) == jobID(1)
  }
  #expect(arrived && halves == 0)
  #expect(isWhole(model, album: "First") && model.paneIsCurrent)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRunTooSlowToWaitForIsShownWithWhatItHas() async throws {
  let scratch = try LiveScratch()
  try twoRuns(side: 9_000, in: scratch)
  let model = try liveModel(scratch, swapLimit: .milliseconds(1))
  await model.readStatus()
  model.select(jobID(1), origin: .hand)
  // It arrives before its pictures, which only the limit allows.
  for _ in 0..<2_500 where shownJob(model) != jobID(1) {
    try await Task.sleep(for: .milliseconds(2))
  }
  #expect(shownJob(model) == jobID(1) && model.shown?.strip == nil)
  #expect(await eventually(within: 20) { isWhole(model, album: "First") })
}

// Nothing here waits, so no read can end meanwhile: only the waits decide.
@MainActor
@Test(.timeLimit(.minutes(1)))
func anEarlierSelectionsWaitNeverCutsALaterOneShort() async throws {
  let scratch = try LiveScratch()
  try twoRuns(side: 4, in: scratch)
  let model = try liveModel(scratch, swapLimit: .seconds(30))
  await model.readStatus()
  #expect(await eventually { isWhole(model, album: "Second") })
  let second = try #require(model.shown?.detail)
  model.select(jobID(1), origin: .hand)
  let earlier = model.swapWait
  #expect(!model.takesPress(on: second))
  model.select(jobID(2), origin: .hand)
  #expect(isWhole(model, album: "Second") && model.takesPress(on: second))
  model.select(jobID(1), origin: .hand)
  model.endSwapWait(earlier)
  #expect(isWhole(model, album: "Second"))
  model.endSwapWait(model.swapWait)
  #expect(shownJob(model) == jobID(1) && model.shown?.strip == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRunNoLongerListedLeavesThePane() async throws {
  let scratch = try LiveScratch()
  try twoRuns(side: 4, in: scratch)
  let model = try liveModel(scratch, swapLimit: .seconds(30))
  await model.readStatus()
  #expect(await eventually { isWhole(model, album: "Second") })
  try writeFinishedStatus([], in: scratch)
  await model.readStatus()
  #expect(model.shown == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theLastSelectionWinsAndClearingItEmptiesThePane() async throws {
  let scratch = try LiveScratch()
  try twoRuns(side: 3_000, in: scratch)
  let model = try liveModel(scratch, swapLimit: .seconds(30))
  await model.readStatus()
  #expect(await eventually { isWhole(model, album: "Second") })
  model.select(jobID(1), origin: .hand)
  model.select(jobID(2), origin: .hand)
  #expect(!(await eventually(within: 1) { !isWhole(model, album: "Second") }))
  model.select(nil, origin: .hand)
  #expect(model.shown == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRecordsImageIsKeptUntilItsFileChanges() async throws {
  let scratch = try LiveScratch()
  let folder = try makeFolder("Album/.runs/7", in: scratch)
  let path = folder + "/before.png"
  try pngData(side: 4).write(to: URL(filePath: path))
  let loader = PictureLoader()
  let first = try #require(await loader.recordPicture(path: path, recordDir: folder))
  let again = try #require(await loader.recordPicture(path: path, recordDir: folder))
  #expect(first.image === again.image)
  try pngData(side: 5).write(to: URL(filePath: path))
  #expect(await loader.recordPicture(path: path, recordDir: folder)?.width == 5)
  try FileManager.default.removeItem(atPath: path)
  #expect(await loader.recordPicture(path: path, recordDir: folder) == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func shownPaneShowsRunErrorsAsReviewCalloutsAheadOfActionCallouts() async throws {
  let scratch = try LiveScratch()
  let run = try finishedRun(
    1, album: "Album",
    record: #"""
      , "b": "b.png", "a": "b.png", "how": "3%", "notes": ["wrote tags"],
       "step_errors": ["art: cover fetch timed out", "tags: read-only file"]
      """#,
    in: scratch)
  try pngData(side: 4).write(to: URL(filePath: scratch.path("Album/.runs/1/b.png")))
  let state = scratch.path("state")
  let status = #"""
    {"format": 1, "name": "example-tool", "display_name": "Example Tool", "help_line": null,
     "state_dir": "\#(state)", "history_file": "\#(state)/history.jsonl",
     "notifications_file": "\#(state)/app-notifications.json", "draining": false,
     "waiting": [], "running": null, "history": [\#(run)],
     "skipped_history_lines": 0,
     "media": {"before": "b", "after": "a", "before_label": "Before", "after_label": "After"},
     "cover": {"files": ["cover.png"], "embedded": false, "row_thumbnail": true,
       "show_on_finished": true, "show_squareness": true},
     "actions": [{"name": "run", "label": "Fix", "confirm": null, "offer_when": null,
       "symbol": null, "tracks": null, "offered_on": ["run"], "pictures": null,
       "callouts": [{"field": "off", "tone": "review", "text": "Cover is {how} off",
         "fallback_text": "Cover is off"}]}],
     "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "name",
       "outcome": "outcome", "unreached": "ended", "details": [], "look_if_nonempty": [],
       "outcomes": {"fixed": "done"}, "changes": "changes", "run_notes": "notes",
       "run_errors": "step_errors"}}
    """#
  try scratch.write(status, to: "status.json")
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(
    await eventually {
      model.shown != nil && model.paneIsCurrent && model.shown?.strip != nil
    })
  let callouts = try #require(model.shown?.callouts)
  #expect(callouts.map(\.tone) == [.review, .review, .review])
  #expect(
    callouts.map(\.text) == [
      "art: cover fetch timed out",
      "tags: read-only file",
      "Cover is 3% off",
    ])
  #expect(callouts.map(\.action) == [nil, nil, nil])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func shownPaneOmitsRunErrorsWhenManifestDoesNotDeclareField() async throws {
  let scratch = try LiveScratch()
  let run = try finishedRun(
    1, album: "Album",
    record: #", "b": "b.png", "a": "b.png", "how": "3%", "step_errors": ["ignored"]"#,
    in: scratch)
  try pngData(side: 4).write(to: URL(filePath: scratch.path("Album/.runs/1/b.png")))
  try writeFinishedStatus([run], in: scratch)
  let model = try liveModel(scratch)
  await model.readStatus()
  #expect(
    await eventually {
      model.shown != nil && model.paneIsCurrent && model.shown?.strip != nil
    })
  let callouts = try #require(model.shown?.callouts)
  #expect(callouts.map(\.tone) == [.review])
  #expect(callouts.map(\.text) == ["Cover is 3% off"])
  #expect(callouts.map(\.action) == [nil])
}
