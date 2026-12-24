import Foundation
import Testing

@testable import DockCore

// What the window follows: the job a drop or an action is waiting to select, dropped once
// its command ends without queuing it, and the Done list's selection, which only a click on
// a Done row writes.

private let paperLanternsWaiting = "00000001765180000002-aaaa0001"
private let quietHarborRunning = "00000001765180000001-0b1c2d3e"
private let finished = "00000001765180000000-3fa2c91e"

@Test func aPendingJobFindsTheNewJobForItsItem() throws {
  let status = try statusFixture("status-running.json")
  let pending = PendingJob(item: "/music/Paper Lanterns", listed: [])
  #expect(pending.job(in: status) == paperLanternsWaiting)
  // A job listed before the command ran is not the one it queued.
  let seen = PendingJob(item: "/music/Paper Lanterns", listed: Rows.rows(status))
  #expect(seen.seen.contains(paperLanternsWaiting))
  #expect(seen.job(in: status) == nil)
}

@Test func aCommandThatQueuedNothingDropsItsOwnPendingJob() {
  // Its status read after the command has been applied and found no job: the command was
  // refused before it queued, so a later, unrelated job for the item must not take the
  // selection.
  let own = PendingJob(item: "/music/Paper Lanterns", listed: [])
  #expect(PendingJob.afterCommand(own, own: own) == nil)
}

@Test func aCommandLeavesAnotherCommandsPendingJob() {
  let own = PendingJob(item: "/music/Paper Lanterns", listed: [])
  // A second command for the same item, started before the first ended, waits on its own.
  let later = PendingJob(item: "/music/Paper Lanterns", listed: [])
  #expect(later != own)
  #expect(PendingJob.afterCommand(later, own: own) == later)
  // A command that queues nothing (a stop, a remove) leaves whatever waits.
  #expect(PendingJob.afterCommand(later, own: nil) == later)
  #expect(PendingJob.afterCommand(nil, own: own) == nil)
}

@Test func theDoneListShowsOnlyADoneRowSelected() {
  #expect(DoneSelection.shown(finished, doneIDs: [finished]) == finished)
  // The running or a waiting job is selected through the strip: no Done row is.
  #expect(DoneSelection.shown(quietHarborRunning, doneIDs: [finished]) == nil)
  #expect(DoneSelection.shown(nil, doneIDs: [finished]) == nil)
}

@Test func aClickOnADoneRowSelectsIt() {
  // A click is what pins the pane, so only a Done row's own id counts as one.
  #expect(DoneSelection.clicked(finished, doneIDs: [finished]) == finished)
}

@Test func theDoneListNeverClearsOrMovesASelectionItDoesNotHold() {
  // A nil the list writes as its rows change, or as it drops a highlight it cannot show,
  // is no click, so the running or waiting job stays selected.
  #expect(DoneSelection.clicked(nil, doneIDs: [finished]) == nil)
  // An id that is no Done row is no click on one.
  #expect(DoneSelection.clicked(paperLanternsWaiting, doneIDs: [finished]) == nil)
}

// Q3: a drop whose job only queues behind a running job leaves the selection where it is;
// a drop onto an idle queue selects its job; an action started from the window, or from a
// notification, selects its job wherever it lands.

@Test func aDropQueuedBehindARunningJobLeavesTheSelection() throws {
  let status = try statusFixture("status-running.json")
  let drop = PendingJob(item: "/music/Paper Lanterns", listed: [], followsQueued: false)
  #expect(drop.resolve(in: status) == .leave)
}

@Test func anActionQueuedBehindARunningJobIsStillSelected() throws {
  let status = try statusFixture("status-running.json")
  let action = PendingJob(item: "/music/Paper Lanterns", listed: [], followsQueued: true)
  #expect(action.resolve(in: status) == .select(paperLanternsWaiting))
  // The default is the window's: an action follows its job.
  #expect(
    PendingJob(item: "/music/Paper Lanterns", listed: []).resolve(in: status)
      == .select(paperLanternsWaiting))
}

@Test func aDropOntoAnIdleQueueIsSelectedWhileItWaitsForTheDrainer() throws {
  // Nothing runs: the drainer has not claimed it yet, and it starts next.
  let status = try statusFixture("status-waiting.json")
  let drop = PendingJob(item: "/music/Paper Lanterns", listed: [], followsQueued: false)
  #expect(drop.resolve(in: status) == .select("00000001765180000000-3fa2c91e"))
}

@Test func aDropWhoseJobAlreadyRunsIsSelected() throws {
  let status = try statusFixture("status-running.json")
  let drop = PendingJob(item: "/music/Quiet Harbor", listed: [], followsQueued: false)
  #expect(drop.resolve(in: status) == .select(quietHarborRunning))
}

@Test func aDropWhoseJobIsNotListedYetKeepsWaiting() throws {
  let status = try statusFixture("status-running.json")
  let drop = PendingJob(item: "/music/Elsewhere", listed: [], followsQueued: false)
  #expect(drop.resolve(in: status) == .notYet)
}

@Test func theShowRuleSelectsAllButAJobWaitingBehindARunningOne() throws {
  let running = try statusFixture("status-running.json")
  #expect(!DropSelection.selects(paperLanternsWaiting, in: running))
  #expect(DropSelection.selects(quietHarborRunning, in: running))
  #expect(DropSelection.selects(finished, in: running))
  // A job no read lists yet is shown as asked: the read after it settles the selection.
  #expect(DropSelection.selects("00000001765180000099-00000099", in: running))
  let idle = try statusFixture("status-waiting.json")
  #expect(DropSelection.selects("00000001765180000001-0b1c2d3e", in: idle))
}

// When the queue advances, the pane follows the job now running, unless the user
// selected a row by hand, which pins the pane.

/// The running fixture's running job (F) and the job waiting behind it (G).
private let jobF = quietHarborRunning
private let jobG = paperLanternsWaiting
/// The history fixture's newest run.
private let job9 = "00000001765180000009-00000009"

/// *before*, the running fixture, one step on: its running job finished, now first in the
/// history, and its first waiting job running in its place.
private func startingNext(_ before: StatusDocument) throws -> StatusDocument {
  let finishedID = try #require(before.running?.jobID)
  let next = try #require(before.waiting.first)
  var text = try fixtureText("status-running.json")
  let finishedRecord =
    #"{"job_id": "\#(finishedID)", "item": "/music/Quiet Harbor", "action": "run", "#
    + #""exit_code": 0, "summary": "11 written", "started": "2026-12-08T10:00:00Z", "#
    + #""ended": "2026-12-08T10:20:00Z"},"#
  let edits = [
    (#"{"job_id": "\#(next.jobID)", "item": "\#(next.item)", "action": "run"}"#, ""),
    (
      #""job_id": "\#(finishedID)",\#n    "item": "/music/Quiet Harbor","#,
      #""job_id": "\#(next.jobID)",\#n    "item": "\#(next.item)","#
    ),
    (#""history": ["#, #""history": ["# + finishedRecord),
  ]
  for (old, new) in edits {
    #expect(text.contains(old))
    text = text.replacingOccurrences(of: old, with: new)
  }
  return try StatusDecode.decode(json(text)).get()
}

/// The job *status* lists as running, or nil.
private func runningJobID(_ status: StatusDocument) -> String? {
  status.running?.jobID
}

@Test func theNextFixtureStartsTheWaitingJob() throws {
  let after = try startingNext(try statusFixture("status-running.json"))
  #expect(after.running?.jobID == jobG)
  #expect(after.waiting.isEmpty)
  #expect(after.history.first?.jobID == jobF)
}

@Test func aFollowedSelectionMovesToTheJobThatStartsNext() throws {
  let before = try statusFixture("status-running.json")  // F runs, G waits
  let after = try startingNext(before)  // F in history, G runs
  #expect(
    QueueFollow.next(current: jobF, origin: .followed, previous: before, status: after)
      == jobG)
}

@Test func aHandSelectionPinsThePane() throws {
  let before = try statusFixture("status-running.json")
  let after = try startingNext(before)
  #expect(
    QueueFollow.next(current: jobF, origin: .hand, previous: before, status: after)
      == jobF)
}

@Test func nothingStartingLeavesTheSelection() throws {
  let status = try statusFixture("status-running.json")
  #expect(
    QueueFollow.next(current: jobF, origin: .followed, previous: status, status: status)
      == jobF)
}

@Test func aJobStartingOnAnIdleQueueIsFollowed() throws {
  let idle = try statusFixture("status-history.json")
  let started = try statusFixture("status-running.json")
  #expect(
    QueueFollow.next(current: job9, origin: .followed, previous: idle, status: started)
      == runningJobID(started))
}

@Test func theFirstReadFollowsNothing() throws {
  let status = try statusFixture("status-running.json")
  #expect(
    QueueFollow.next(current: nil, origin: .followed, previous: nil, status: status)
      == nil)
}

@Test func theQueueEmptyingFollowsNothing() throws {
  // The running job finished and nothing started: the finished run stays selected.
  let running = try statusFixture("status-running.json")
  let idle = try statusFixture("status-history.json")
  #expect(
    QueueFollow.next(current: jobF, origin: .followed, previous: running, status: idle)
      == jobF)
}
