import Foundation
import Testing

@testable import DockCore

// The pane for a job that is not a plain finished run: the line under a
// waiting job, the subtitle naming a non-default action, and an action that keeps its own
// record (Sync timing), read through its own tracks guide while it runs and once it ends.

private let waitingSyncA = "00000001765180000030-00000030"
private let runningSyncB = "00000001765180000020-00000020"
private let newestSyncA = "00000001765180000015-00000015"
private let undoA = "00000001765180000014-00000014"
private let newestRunA = "00000001765180000013-00000013"
private let olderSyncA = "00000001765180000012-00000012"

/// The sync fixture's detail for *jobID*; a missing one fails the test.
private func detail(_ jobID: String) throws -> RunDetail {
  try #require(RunDetails.detail(jobID: jobID, in: try statusFixture("status-sync.json")))
}

/// A sync record of three tracks: one timed, one failed with a reason, one not reached.
private let syncRecord = json(
  """
  {"schema": 1, "tracks": [
    {"path": "01 A.mp3", "outcome": "timed", "reason": []},
    {"path": "02 B.mp3", "outcome": "ERROR align", "reason": [{"line": "it did not align"}]},
    {"path": "03 C.mp3", "outcome": null, "reason": null}
  ]}
  """)

@Test func eachActionsOwnTracksAreDecodedAndAbsentReadsAsNone() throws {
  let actions = try statusFixture("status-sync.json").actions
  #expect(actions.map { $0.tracks == nil } == [true, true, false])
  #expect(actions.last?.tracks?.outcomeField == "outcome")
}

@Test func aFinishedSyncReadsItsOwnRecordThroughItsOwnGuide() throws {
  let finished = try detail(newestSyncA)
  #expect(finished.recordPath == "/music/Sample A/.example/sync/run-15/record.json")
  #expect(finished.tracks?.outcomeField == "outcome")
  #expect(finished.tracks?.unreachedField == "outcome")
}

@Test func aRunningSyncReadsItsOwnRecordThroughItsOwnGuide() throws {
  let running = try detail(runningSyncB)
  #expect(running.recordPath == "/music/Sample B/.example/sync/run-20/record.json")
  #expect(running.tracks?.outcomeField == "outcome")
}

@Test func aSyncWithNoRecordHasNoneAndBorrowsNothing() throws {
  // An older sync, from before sync kept a record, shows the empty pane's text.
  let older = try detail(olderSyncA)
  #expect(older.recordPath == nil)
  #expect(older.tracks?.outcomeField == "outcome")
}

@Test func otherActionsReadTheTopLevelGuide() throws {
  for jobID in [newestRunA, undoA] {
    #expect(try detail(jobID).tracks?.outcomeField == "after.status")
  }
  #expect(try detail(newestRunA).recordPath == "/music/Sample A/.example/run-13/manifest.json")
  // An action the manifest no longer lists has no guide of its own.
  let text = try fixtureText("status-sync.json").replacingOccurrences(
    of: #""action": "undo""#, with: #""action": "gone""#)
  let status = try StatusDecode.decode(json(text)).get()
  let gone = try #require(RunDetails.detail(jobID: undoA, in: status))
  #expect(gone.tracks?.outcomeField == "after.status")
}

@Test func aSyncRecordReadsAsRowsWhileItRunsAndOnceItEnds() throws {
  let spec = try #require(try detail(runningSyncB).tracks)
  let running = try TrackRecord.rows(syncRecord, spec: spec, running: true).get()
  #expect(running.map(\.outcome) == ["timed", "ERROR align", TrackRecord.pending])
  #expect(running.map(\.tone) == [.done, .look, .neutral])
  #expect(running[1].reasons == ["it did not align"])
  #expect(TrackProgress.of(running) == TrackProgress(done: 2, total: 3))
  let ended = try TrackRecord.rows(syncRecord, spec: spec, running: false).get()
  #expect(ended.map(\.outcome) == ["timed", "ERROR align", TrackRecord.notReached])
}

@Test func aWaitingJobBehindARunningOneSaysItStartsAfterIt() throws {
  #expect(try detail(waitingSyncA).waitNote == "Starts after the run in progress.")
  #expect(RunDetail.startsAfterText == "Starts after the run in progress.")
  for jobID in [runningSyncB, newestSyncA] {
    #expect(try detail(jobID).waitNote == nil)
  }
}

@Test func theWaitNoteIsForAJobInTheQueueBehindAnotherJob() throws {
  let sync = try statusFixture("status-sync.json")
  #expect(RunDetails.waitNote(jobID: waitingSyncA, in: sync) == RunDetail.startsAfterText)
  for jobID in [runningSyncB, newestSyncA, "00000001765180000099-00000099"] {
    #expect(RunDetails.waitNote(jobID: jobID, in: sync) == nil)
  }
  let idle = try statusFixture("status-waiting.json")
  #expect(RunDetails.waitNote(jobID: "00000001765180000000-3fa2c91e", in: idle) == nil)
  // A job listed both waiting and running waits behind no other job.
  let text = try fixtureText("status-sync.json").replacingOccurrences(
    of: #""job_id": "00000001765180000030-00000030""#,
    with: #""job_id": "00000001765180000020-00000020""#)
  let doubled = try StatusDecode.decode(json(text)).get()
  #expect(RunDetails.waitNote(jobID: runningSyncB, in: doubled) == nil)
}

@Test func aWaitingJobWithNothingRunningHasNoLine() throws {
  let status = try statusFixture("status-waiting.json")
  let first = try #require(RunDetails.detail(jobID: "00000001765180000000-3fa2c91e", in: status))
  #expect(first.waitNote == nil)
}

@Test func thePaneSubtitleNamesANonDefaultActionAsTheStripDoes() throws {
  let status = try statusFixture("status-sync.json")
  #expect(try detail(runningSyncB).row.subtitle == "Sync timing: track 2 of 6")
  #expect(try detail(runningSyncB).row.subtitle == Strip.make(status).running?.line)
  #expect(try detail(waitingSyncA).row.subtitle == "Sync timing: waiting")
  // A finished run keeps its summary, which names what it did.
  #expect(try detail(newestSyncA).row.subtitle == "3 tracks timed")
}
