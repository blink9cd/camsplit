import Foundation
import Testing

@testable import DockCore

// The window's selection after each status read: the job that started, unless a
// hand selection pins the pane; then the job a drop or an action waits for; then a settle
// when the selected job is gone. And when a followed run may be marked opened: not while
// the drainer may still start the next job, since a finished run the pane leaves by
// following the queue stays unchecked.

/// The running fixture's running job (F), the job waiting behind it (G), and its newest
/// finished run.
private let runningF = "00000001765180000001-0b1c2d3e"
private let waitingG = "00000001765180000002-aaaa0001"
private let finishedE = "00000001765180000000-3fa2c91e"
/// The history fixture's newest run, the run that just finished in the gap read.
private let newest = "00000001765180000009-00000009"

/// The history fixture with the drainer still holding its lock: the read that lands after
/// the drainer recorded the run that ended and before it wrote the next job's running
/// file. Nothing waits (the next job was claimed) and nothing runs yet.
private func gapRead() throws -> StatusDocument {
  let text = try fixtureText("status-history.json")
  #expect(text.contains(#""draining": false"#))
  return try StatusDecode.decode(
    json(text.replacingOccurrences(of: #""draining": false"#, with: #""draining": true"#))
  ).get()
}

@Test func theGapReadIsDrainingWithNothingWaitingOrRunning() throws {
  let gap = try gapRead()
  #expect(gap.draining)
  #expect(gap.waiting.isEmpty)
  #expect(gap.running == nil)
  #expect(gap.history.first?.jobID == newest)
}

// Which run a selection follows.

@Test func aFollowedSelectionOfARunningOrWaitingJobFollowsIt() throws {
  let status = try statusFixture("status-running.json")
  #expect(PaneSelection.chosen(runningF, origin: .followed, in: status).followedRun == runningF)
  #expect(PaneSelection.chosen(waitingG, origin: .followed, in: status).followedRun == waitingG)
}

@Test func aFollowedSelectionOfAFinishedRunFollowsNothing() throws {
  // A show request or a notification opening a finished run, or a settle onto the history.
  let status = try statusFixture("status-running.json")
  let shown = PaneSelection.chosen(finishedE, origin: .followed, in: status)
  #expect(shown.followedRun == nil)
  #expect(shown.id == finishedE)
  #expect(shown.origin == .followed)
}

@Test func aHandSelectionFollowsNothing() throws {
  let status = try statusFixture("status-running.json")
  let clicked = PaneSelection.chosen(runningF, origin: .hand, in: status)
  #expect(clicked.followedRun == nil)
  #expect(clicked.origin == .hand)
}

@Test func aSelectionBeforeAnyReadFollowsNothing() {
  #expect(PaneSelection.chosen(runningF, origin: .followed, in: nil).followedRun == nil)
  #expect(PaneSelection.none.id == nil)
  #expect(PaneSelection.none.origin == .followed)
  #expect(PaneSelection.none.followedRun == nil)
}

@Test func noSelectionFollowsNothingWhenNothingRuns() throws {
  // A nil id matches the nil running job of an idle read; it is still no run to follow.
  let idle = try statusFixture("status-history.json")
  #expect(PaneSelection.chosen(nil, origin: .followed, in: idle).followedRun == nil)
}

// When a selected run may be marked opened.

@Test func theGapReadHoldsAFollowedRunsMark() throws {
  // F ran while followed, and the drainer has not yet started G: the next read may follow
  // on, and F must keep its mark.
  let followed = PaneSelection(id: newest, origin: .followed, followedRun: newest)
  #expect(QueueFollow.holdsMark(followed, in: try gapRead()))
}

@Test func aJobWaitingHoldsAFollowedRunsMark() throws {
  // The run the pane followed has finished, and the drainer is between jobs with one
  // still waiting: it may yet start, and the pane follow on to it.
  let status = try statusFixture("status-waiting.json")
  let followed = PaneSelection(id: newest, origin: .followed, followedRun: newest)
  #expect(!status.draining)
  #expect(QueueFollow.holdsMark(followed, in: status))
}

@Test func anIdleReadReleasesAFollowedRunsMark() throws {
  let idle = try statusFixture("status-history.json")
  let followed = PaneSelection(id: newest, origin: .followed, followedRun: newest)
  #expect(!QueueFollow.holdsMark(followed, in: idle))
}

@Test func aShownFinishedRunIsMarkedWhileJobsWait() throws {
  // Opening a run from its notification, or a show request, marks it opened
  // (`dock_kit_app.md`), whatever the queue is doing.
  let status = try statusFixture("status-running.json")
  let shown = PaneSelection.chosen(finishedE, origin: .followed, in: status)
  #expect(!QueueFollow.holdsMark(shown, in: status))
}

@Test func aHandSelectionIsMarkedWhileJobsWait() throws {
  let status = try statusFixture("status-running.json")
  let clicked = PaneSelection.chosen(finishedE, origin: .hand, in: status)
  #expect(!QueueFollow.holdsMark(clicked, in: status))
}

// The selection after a read.

@Test func theQueueAdvancingMovesAFollowedSelectionAndFollowsTheNewJob() throws {
  let idle = try statusFixture("status-history.json")
  let started = try statusFixture("status-running.json")
  let current = PaneSelection(id: newest, origin: .followed, followedRun: newest)
  let next = QueueFollow.settle(current, previous: idle, status: started, picked: nil)
  #expect(next == PaneSelection(id: runningF, origin: .followed, followedRun: runningF))
}

@Test func theActionsJobWinsAReadThatAlsoStartsAJob() throws {
  // One read both starts F and lists G, the job a window action asked for by name.
  let idle = try statusFixture("status-history.json")
  let started = try statusFixture("status-running.json")
  let current = PaneSelection(id: newest, origin: .followed, followedRun: nil)
  let next = QueueFollow.settle(current, previous: idle, status: started, picked: waitingG)
  #expect(next == PaneSelection(id: waitingG, origin: .followed, followedRun: waitingG))
}

@Test func anActionsJobReplacesAHandSelection() throws {
  let status = try statusFixture("status-running.json")
  let current = PaneSelection(id: finishedE, origin: .hand, followedRun: nil)
  let next = QueueFollow.settle(current, previous: status, status: status, picked: waitingG)
  #expect(next == PaneSelection(id: waitingG, origin: .followed, followedRun: waitingG))
}

@Test func aHandSelectionStaysPinnedAsAJobStarts() throws {
  // E, a run the running read still lists, was clicked before F started.
  let idle = try statusFixture("status-history.json")
  let started = try statusFixture("status-running.json")
  let pinned = PaneSelection(id: finishedE, origin: .hand, followedRun: nil)
  let next = QueueFollow.settle(pinned, previous: idle, status: started, picked: nil)
  #expect(next == pinned)
}

@Test func aRemovedPinnedJobDropsThePin() throws {
  // The hand-picked run is no longer listed: the settle moves to the running job, and the
  // pin is gone with the job it held.
  let status = try statusFixture("status-running.json")
  let pinned = PaneSelection(id: newest, origin: .hand, followedRun: nil)
  let next = QueueFollow.settle(pinned, previous: status, status: status, picked: nil)
  #expect(next == PaneSelection(id: runningF, origin: .followed, followedRun: runningF))
}

@Test func aSettleOntoTheHistoryFollowsNothing() throws {
  let idle = try statusFixture("status-history.json")
  let gone = PaneSelection(id: runningF, origin: .followed, followedRun: runningF)
  let next = QueueFollow.settle(gone, previous: idle, status: idle, picked: nil)
  #expect(next == PaneSelection(id: newest, origin: .followed, followedRun: nil))
}

@Test func anUnchangedSelectionKeepsItsOriginAndFollowedRun() throws {
  // F finished in the gap read: the selection stays on it, still the run the pane
  // followed, so its mark holds until the next read follows on or the drainer goes idle.
  let before = try statusFixture("status-history.json")
  let followed = PaneSelection(id: newest, origin: .followed, followedRun: newest)
  #expect(
    QueueFollow.settle(followed, previous: before, status: try gapRead(), picked: nil)
      == followed)
  let pinned = PaneSelection(id: finishedE, origin: .hand, followedRun: nil)
  let status = try statusFixture("status-running.json")
  #expect(QueueFollow.settle(pinned, previous: status, status: status, picked: nil) == pinned)
}
