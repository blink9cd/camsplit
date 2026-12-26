import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// Clean launch hides pre-existing finished rows until the user toggles Restore history,
// while new finished runs during the current session appear immediately.

@MainActor
@Test(.timeLimit(.minutes(1)))
func cleanLaunchHidesPriorHistoryUntilRestoredAndShowsNewRuns() async throws {
  let scratch = try LiveScratch()
  let oldRun = try finishedRun(1, album: "OldAlbum", record: "", in: scratch)
  try writeFinishedStatus([oldRun], in: scratch)
  let model = try liveModel(scratch, showPriorHistory: false)
  await model.readStatus()

  #expect(model.rows.isEmpty)
  #expect(model.doneRows.isEmpty)
  #expect(model.selection == nil)
  #expect(model.restoreHistoryLabel == "Restore history (1)")

  // A new finished run during this session appears immediately while prior stays hidden.
  let newRun = try finishedRun(2, album: "NewAlbum", record: "", in: scratch)
  try writeFinishedStatus([newRun, oldRun], in: scratch)
  await model.readStatus()
  #expect(model.doneRows.map(\.id) == [jobID(2)])
  #expect(model.selection == jobID(2))
  #expect(model.restoreHistoryLabel == "Restore history (1)")

  // Restoring reveals both rows and switches label to "Hide old history".
  model.togglePriorHistory()
  #expect(model.doneRows.map(\.id) == [jobID(2), jobID(1)])
  #expect(model.restoreHistoryLabel == "Hide old history")

  // Selecting an old row then hiding old history moves selection back to the visible new row.
  model.select(jobID(1), origin: .hand)
  #expect(model.selection == jobID(1))
  model.togglePriorHistory()
  #expect(model.doneRows.map(\.id) == [jobID(2)])
  #expect(model.selection == jobID(2))
  #expect(model.restoreHistoryLabel == "Restore history (1)")
}
