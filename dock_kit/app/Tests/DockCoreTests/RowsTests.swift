import Foundation
import Testing

@testable import DockCore

// The window's left column. The Dock badge's tests are in SeenTests.

@Test func runningComesFirstThenWaitingThenHistory() throws {
  let rows = Rows.rows(try statusFixture("status-running.json"))
  #expect(
    rows.map(\.id) == [
      "00000001765180000001-0b1c2d3e", "00000001765180000002-aaaa0001",
      "00000001765180000000-3fa2c91e",
    ])
  #expect(rows.map(\.section) == [.now, .now, .done])
}

@Test func theRunningRowShowsProgressAndCanStopOnly() throws {
  let row = Rows.rows(try statusFixture("status-running.json"))[0]
  #expect(row.title == "Quiet Harbor")
  #expect(row.subtitle == "track 4 of 11")
  #expect(row.action == "run")
  #expect(row.canStop)
  #expect(!row.canRemove)
}

@Test func aRunningRowBeforeItsFirstProgressSaysRunning() throws {
  var text = try fixtureText("status-running.json")
  text = text.replacingOccurrences(of: #""track 4 of 11""#, with: "null")
  let status = try StatusDecode.decode(json(text)).get()
  #expect(Rows.rows(status)[0].subtitle == Rows.runningText)
}

@Test func aWaitingRowSaysWaitingAndCanBeRemovedOnly() throws {
  let rows = Rows.rows(try statusFixture("status-waiting.json"))
  // The fixture's manifest lists no `sync`, so that job is named by its action.
  #expect(rows.map(\.subtitle) == [Rows.waitingText, "sync: waiting"])
  #expect(rows.map(\.action) == ["run", "sync"])
  #expect(rows.allSatisfy { $0.canRemove && !$0.canStop })
}

@Test func aHistoryRowShowsItsSummaryAndOffersNoStopOrRemove() throws {
  let row = Rows.rows(try statusFixture("status-history.json"))[0]
  #expect(row.title == "Paper Lanterns")
  #expect(row.subtitle == "9 written, 2 need a look")
  #expect(row.section == .done)
  #expect(!row.canStop)
  #expect(!row.canRemove)
}

@Test func onlyTheNewestHistoryRowForAnItemIsNewest() throws {
  let rows = Rows.rows(try statusFixture("status-history.json"))
  // Paper Lanterns twice: the newer (first) row only; the others are their items' only rows.
  #expect(rows.map(\.isNewestForItem) == [true, true, false, true])
}

@Test func aQueuedOrRunningJobMakesItsItemsHistoryOld() throws {
  let rows = Rows.rows(try statusFixture("status-running.json"))
  // The running job is older than the waiting one on another item, and both are newest for
  // their items; the history row's item is running again, so that row is not.
  #expect(rows.map(\.isNewestForItem) == [true, true, false])
}

@Test func ofTwoWaitingJobsForOneItemTheLaterIsNewest() throws {
  var text = try fixtureText("status-waiting.json")
  text = text.replacingOccurrences(of: "/music/Quiet Harbor", with: "/music/Paper Lanterns")
  let rows = Rows.rows(try StatusDecode.decode(json(text)).get())
  #expect(rows.map(\.isNewestForItem) == [false, true])
}

@Test func theDoneListHoldsOnlyFinishedRuns() throws {
  let done = Rows.done(try statusFixture("status-running.json"), seen: nil)
  #expect(done.map(\.id) == ["00000001765180000000-3fa2c91e"])
  #expect(done.allSatisfy { $0.section == .done })
  #expect(Rows.done(try statusFixture("status-waiting.json"), seen: nil).isEmpty)
}

@Test func theDoneListKeepsTheHistorysOrder() throws {
  let status = try statusFixture("status-history.json")
  #expect(Rows.done(status, seen: nil).map(\.id) == status.history.map(\.jobID))
}

@Test func aTitleIsTheItemsFolderNameEvenWithATrailingSlash() {
  #expect(Rows.title(ofItem: "/music/Paper Lanterns/") == "Paper Lanterns")
  #expect(Rows.title(ofItem: "/") == "/")
}

@Test func onlyAFinishedRowCanNeedACheck() throws {
  // The running fixture's finished run, given a look of 1: its row is marked, and the
  // running and waiting rows never are.
  var text = try fixtureText("status-running.json")
  text = text.replacingOccurrences(of: #""look": "0""#, with: #""look": "1""#)
  let status = try StatusDecode.decode(json(text)).get()
  let rows = Rows.rows(status, seen: Seen(since: "2026-01-01T00:00:00Z", jobs: []))
  #expect(rows.map(\.needsCheck) == [false, false, true])
}

@Test func withNoSeenFileNoRowNeedsACheck() throws {
  // Before the seen file is read nothing is marked, as the badge then counts nothing.
  let rows = Rows.rows(try statusFixture("status-history.json"))
  #expect(rows.allSatisfy { !$0.needsCheck })
}
