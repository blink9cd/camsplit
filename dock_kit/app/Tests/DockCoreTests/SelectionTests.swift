import Foundation
import Testing

@testable import DockCore

// Which run the window shows after the status changes: the one shown, while the status
// still lists it; else the running job, the newest finished one, or the first waiting one.

@Test func selectionKeepsAListedJob() throws {
  let status = try statusFixture("status-running.json")
  for listed in Rows.rows(status).map(\.id) {
    #expect(Selection.settle(current: listed, in: status) == listed)
  }
}

@Test func removingAWaitingJobSelectsTheRunningOne() throws {
  // The removed waiting job is no longer listed; a finished job is, but the running one wins.
  let status = try statusFixture("status-running.json")
  let removed = "00000001765180000009-00000009"
  #expect(Selection.settle(current: removed, in: status) == "00000001765180000001-0b1c2d3e")
}

@Test func withNothingRunningTheNewestFinishedJobIsSelected() throws {
  let status = try statusFixture("status-history.json")
  #expect(Selection.settle(current: nil, in: status) == "00000001765180000009-00000009")
}

@Test func onlyWaitingJobsSelectTheFirst() throws {
  let status = try statusFixture("status-waiting.json")
  let gone = "00000001765180000005-00000005"
  #expect(Selection.settle(current: gone, in: status) == "00000001765180000000-3fa2c91e")
}

@Test func anEmptyStatusSelectsNothing() throws {
  let status = try statusFixture("status-empty.json")
  #expect(Selection.settle(current: nil, in: status) == nil)
  #expect(Selection.settle(current: "00000001765180000000-3fa2c91e", in: status) == nil)
}
