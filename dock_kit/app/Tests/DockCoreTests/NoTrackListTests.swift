import Foundation
import Testing

@testable import DockCore

// What the track pane says for a run that recorded no track list, by how the run went.

/// A finished run on an invented item that exited with *code*, with *record* as its record.
private func finished(exit code: Int, record: String? = nil) -> HistoryRecord {
  HistoryRecord(
    jobID: "00000001765180000000-3fa2c91e", item: "/music/Paper Lanterns", action: "run",
    exitCode: code, summary: "", started: "", ended: "", values: [:], record: record)
}

@Test func aRunningRunWithNoRecordSaysNoneIsRecordedYet() {
  #expect(
    NoTrackList.text(record: nil, isRunning: true)
      == "No track list has been recorded for this run.")
}

@Test func aCleanRunWithNoRecordKeepsNone() {
  #expect(
    NoTrackList.text(record: finished(exit: 0), isRunning: false)
      == "This action keeps no track list.")
}

@Test func aStoppedRunSaysItWasStopped() {
  #expect(
    NoTrackList.text(record: finished(exit: KitExit.stopped), isRunning: false)
      == "No track list: the run was stopped before it recorded any track.")
}

@Test func aRefusedItemSaysNothingRan() {
  #expect(
    NoTrackList.text(record: finished(exit: KitExit.refused), isRunning: false)
      == "No track list: the item was refused, so nothing ran.")
}

@Test func aTimedOutRunSaysItTimedOut() {
  #expect(
    NoTrackList.text(record: finished(exit: KitExit.timedOut), isRunning: false)
      == "No track list: the run timed out before it recorded any track.")
}

@Test(arguments: [1, 2, KitExit.couldNotRun])
func anyOtherFailurePointsAtTheSummary(code: Int) {
  #expect(
    NoTrackList.text(record: finished(exit: code), isRunning: false)
      == "No track list: the run ended before it recorded any track; its summary says why.")
}

@Test func aRunWithARecordHasNoText() {
  let record = finished(exit: KitExit.stopped, record: ".example/run-9/manifest.json")
  #expect(NoTrackList.text(record: record, isRunning: false) == nil)
}

@Test func aWaitingJobHasNoText() {
  #expect(NoTrackList.text(record: nil, isRunning: false) == nil)
}

@Test func theKitsExitCodesMatchTheDrainersConstants() {
  // The drainer's recorded codes for a timeout, a failed start, a refusal, and a stop.
  let codes = [KitExit.timedOut, KitExit.couldNotRun, KitExit.refused, KitExit.stopped]
  #expect(codes == [-1, -2, -3, -4])
}
