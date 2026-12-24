import Foundation
import Testing

@testable import DockCore

// Old runs leave the Done list: Clear Checked takes every
// checked run, each item's newest included, and checked runs older than the set number of
// days age out by themselves; an unchecked run stays until it is checked.

/// The history fixture's job ids, newest first: 9 ended 2026-12-08 11:05, 8 10:31, 7 10:04,
/// and 6 on 2026-12-07. Job 9 is Paper Lanterns' newest and offers Undo and Sync timing;
/// job 8 is Quiet Harbor's newest, an undo that offers nothing; job 6 is Lantern Street's,
/// with no record, so it offers nothing either.
private let job9 = "00000001765180000009-00000009"
private let job8 = "00000001765180000008-00000008"
private let job7 = "00000001765180000007-00000007"
private let job6 = "00000001765180000006-00000006"

/// A since earlier than every run in the fixture, so none is checked by its time.
private let longAgo = "2026-01-01T00:00:00Z"

/// A seen file holding *jobs*, since *since*.
private func seen(_ jobs: [String] = [], since: String = longAgo) -> Seen {
  Seen(since: since, jobs: Set(jobs))
}

/// The history fixture.
private func historyStatus() throws -> StatusDocument {
  try statusFixture("status-history.json")
}

/// No run held: nothing is selected yet.
private let unheld = PaneSelection.none

/// The history fixture with *old* replaced by *new* before decoding.
private func historyStatus(replacing old: String, with new: String) throws -> StatusDocument {
  let text = try fixtureText("status-history.json")
  #expect(text.contains(old))
  return try StatusDecode.decode(json(text.replacingOccurrences(of: old, with: new))).get()
}

// A run is checked when its Done row shows no mark (`!seen.needsCheck`), so a clean
// run the pane only passed over counts as checked, and a row still marked stays.

@Test func clearCheckedTakesEveryRunWithNoMarkAndNoMarkedOne() throws {
  let status = try historyStatus()
  // Job 9 needs a look: once opened it is checked. Jobs 8, 7, and 6 need none, so they are
  // checked whether or not the pane ever showed them.
  #expect(
    Prune.checked(status, seen: seen([job9]), holding: unheld) == [job9, job8, job7, job6])
  #expect(Prune.checked(status, seen: seen(), holding: unheld) == [job8, job7, job6])
}

@Test func clearCheckedTakesARunCheckedByItsTime() throws {
  // Job 9 ended before the seen file began, so its mark never showed.
  let since = seen(since: "2026-12-08T12:00:00Z")
  #expect(
    Prune.checked(try historyStatus(), seen: since, holding: unheld) == [job9, job8, job7, job6])
}

@Test func aRunTheQueueStillHoldsIsNeverChecked() throws {
  // The queue's hold: the pane followed job 8 while it ran, and the drainer still holds its
  // lock, so the run is kept unmarked; it is no more checked than a marked row.
  let followed = PaneSelection(id: job8, origin: .followed, followedRun: job8)
  let draining = try historyStatus(replacing: #""draining": false"#, with: #""draining": true"#)
  #expect(QueueFollow.holdsMark(followed, in: draining))
  #expect(Prune.checked(draining, seen: seen(), holding: followed) == [job7, job6])
  let far = try #require(Seen.date("2030-01-01T00:00:00Z"))
  let prefs = AppPreferences(autoRemove: true, days: 1)
  #expect(
    Prune.aged(draining, seen: seen(), holding: followed, preferences: prefs, now: far)
      == [job7, job6])
  // Once the queue is idle the hold lifts, and the clean run counts as checked.
  let idle = try historyStatus()
  #expect(!QueueFollow.holdsMark(followed, in: idle))
  #expect(Prune.checked(idle, seen: seen(), holding: followed) == [job8, job7, job6])
}

@Test func ageOutTakesCheckedRunsOlderThanTheDays() throws {
  let status = try historyStatus()
  // Thirty days before this is 2026-12-08T10:30:00Z: job 6 (ended 12-07) and job 7
  // (12-08 10:04) are older, jobs 8 (10:31) and 9 (11:05) are not.
  let now = try #require(Seen.date("2027-01-07T10:30:00Z"))
  let prefs = AppPreferences(autoRemove: true, days: 30)
  #expect(
    Prune.aged(status, seen: seen(), holding: unheld, preferences: prefs, now: now)
      == [job7, job6])
}

@Test func ageOutNeverTakesAMarkedRun() throws {
  // Job 9 needs a look and was never opened: its row is marked, so it stays however old.
  let now = try #require(Seen.date("2030-01-01T00:00:00Z"))
  let prefs = AppPreferences(autoRemove: true, days: 1)
  let aged = Prune.aged(
    try historyStatus(), seen: seen(), holding: unheld, preferences: prefs, now: now)
  #expect(aged == [job8, job7, job6])
}

@Test func ageOutDoesNothingWhenSwitchedOff() throws {
  let prefs = AppPreferences(autoRemove: false, days: 30)
  #expect(
    Prune.aged(
      try historyStatus(), seen: seen([job8]), holding: unheld, preferences: prefs, now: .now
    ).isEmpty)
}

@Test func ageOutNeverTakesARunWhoseEndCannotBeRead() throws {
  let status = try historyStatus(replacing: "2026-12-07T10:01:00Z", with: "yesterday")
  let now = try #require(Seen.date("2028-01-01T00:00:00Z"))
  let prefs = AppPreferences(autoRemove: true, days: 1)
  let aged = Prune.aged(status, seen: seen(), holding: unheld, preferences: prefs, now: now)
  #expect(aged == [job8, job7])
}

@Test func theClearPromptCountsTheRuns() throws {
  let status = try historyStatus()
  #expect(Prune.clearPrompt(status, clearing: [job7]).title == "Clear 1 checked run?")
  #expect(Prune.clearPrompt(status, clearing: [job7, job6]).title == "Clear 2 checked runs?")
}

@Test func theClearPromptNamesTheActionsANewestRunTakesWithIt() throws {
  let prompt = Prune.clearPrompt(try historyStatus(), clearing: [job9, job7])
  #expect(
    prompt.message
      == "Paper Lanterns loses Undo and Sync timing until it is dropped again.")
}

@Test func theClearPromptSaysNothingWhenNoActionIsLost() throws {
  // Job 8 and job 6 are their items' newest, but neither offers an action; job 7 is not.
  #expect(Prune.clearPrompt(try historyStatus(), clearing: [job8, job7, job6]).message == nil)
}

@Test func theClearPromptNamesSeveralItemsTogether() throws {
  let text = try fixtureText("status-history.json")
  // Job 6 gains a record, so Lantern Street's newest run now offers Undo (its unsynced is
  // missing, so Sync timing is not offered).
  let edited = text.replacingOccurrences(
    of: #""ended": "2026-12-07T10:01:00Z"}"#,
    with: #""ended": "2026-12-07T10:01:00Z", "record": ".example/run-6/manifest.json"}"#)
  let status = try StatusDecode.decode(json(edited)).get()
  let prompt = Prune.clearPrompt(status, clearing: [job9, job6])
  #expect(
    prompt.message
      == "Paper Lanterns and Lantern Street lose Undo and Sync timing until they are dropped again."
  )
}

// The tool's undo acts on an item's newest saved run, not on a row, so once Clear
// Checked or the age-out removes that run, the item's older rows offer nothing until it is
// dropped again. The kit lists such an item under `cleared_items`.

/// The history fixture after job 9, Paper Lanterns' newest run, was cleared alone; with
/// *listed*, the kit names the item as cleared, as it does.
private func clearedJob9(listed: Bool = true) throws -> StatusDocument {
  let text = try fixtureText("status-history.json")
  let start = try #require(text.range(of: #"{"job_id": "\#(job9)""#))
  let end = try #require(text.range(of: #"{"job_id": "\#(job8)""#))
  var edited = text.replacingCharacters(in: start.lowerBound..<end.lowerBound, with: "")
  if listed {
    edited = edited.replacingOccurrences(
      of: #""skipped_history_lines": 1,"#,
      with: #""skipped_history_lines": 1, "cleared_items": ["/music/Paper Lanterns"],"#)
  }
  return try StatusDecode.decode(json(edited)).get()
}

@Test func clearingJob9AloneLeavesJob7OfferingNothing() throws {
  let status = try clearedJob9()
  #expect(status.history.map(\.jobID) == [job8, job7, job6])
  let detail = try #require(RunDetails.detail(jobID: job7, in: status))
  #expect(detail.offered.isEmpty)
  #expect(!detail.row.isNewestForItem)
  // A notification's Undo on job 7 only opens the run.
  let undo = Announcement.identifier(ofAction: "undo")
  #expect(
    NotificationReply.classify(identifier: undo, jobID: job7, status: status)
      == .open(jobID: job7))
  // Clearing job 7 then costs nothing more, so the confirmation says nothing.
  #expect(Prune.clearPrompt(status, clearing: [job7]).message == nil)
}

@Test func withoutTheKitsWordJob7WouldOfferUndoAgain() throws {
  // The defect the cleared list fixes: read as the item's newest, job 7 offered an undo
  // that acts on whichever run the tool now holds as newest.
  let detail = try #require(RunDetails.detail(jobID: job7, in: try clearedJob9(listed: false)))
  #expect(detail.offered.map(\.name) == ["undo"])
}

@Test func aRunWhoseIDBreaksTheJobIDRuleIsNeverChecked() throws {
  // `forget` refuses every id when one is malformed, so handing it such an id would make
  // Clear Checked and the age-out fail forever. The id is left out, not trusted.
  let status = try historyStatus(replacing: job6, with: "not-a-job-id")
  #expect(status.history.contains { $0.jobID == "not-a-job-id" })
  #expect(Prune.checked(status, seen: seen(), holding: unheld) == [job8, job7])
  let preferences = AppPreferences(autoRemove: true, days: 1)
  let aged = Prune.aged(
    status, seen: seen(), holding: unheld, preferences: preferences,
    now: Date(timeIntervalSince1970: 1_900_000_000))
  #expect(!aged.contains("not-a-job-id"))
}

@Test func aClearedItemDroppedAgainHasANewestJob() throws {
  let waiting = "00000001765180000010-0000000a"
  let job = #"{"job_id": "\#(waiting)", "item": "/music/Paper Lanterns", "action": "run"}"#
  let text = try fixtureText("status-history.json")
    .replacingOccurrences(of: #""waiting": [],"#, with: #""waiting": [\#(job)],"#)
    .replacingOccurrences(
      of: #""skipped_history_lines": 1,"#,
      with: #""skipped_history_lines": 1, "cleared_items": ["/music/Paper Lanterns"],"#)
  let status = try StatusDecode.decode(json(text)).get()
  #expect(status.waiting.map(\.jobID) == [waiting])
  #expect(Rows.rows(status).filter(\.isNewestForItem).map(\.id) == [waiting, job8, job6])
}
