import Foundation
import Testing

@testable import DockCore

// The Dock badge: finished runs that need a look and have not been opened, never waiting
// or running jobs. And the seen file that remembers which runs were opened.

/// The history fixture's job ids, newest first: 9 needs a look (`look` 2), 8 is an undo
/// with no values, 7 needs none (`look` 0), and 6 has no values at all.
private let job9 = "00000001765180000009-00000009"
private let job8 = "00000001765180000008-00000008"
private let job7 = "00000001765180000007-00000007"
private let job6 = "00000001765180000006-00000006"

/// A job id no fixture lists.
private let gone = "00000001765170000000-0000dead"

/// A since earlier than every run in the fixtures, so none counts as seen by its time.
private let longAgo = "2026-01-01T00:00:00Z"

/// A seen file holding *jobs*, since *since*.
private func seen(_ jobs: [String] = [], since: String = longAgo) -> Seen {
  Seen(since: since, jobs: Set(jobs))
}

/// The history fixture with *old* replaced by *new* before decoding.
private func historyStatus(replacing old: String, with new: String) throws -> StatusDocument {
  let text = try fixtureText("status-history.json")
  #expect(text.contains(old))
  return try StatusDecode.decode(json(text.replacingOccurrences(of: old, with: new))).get()
}

/// The history fixture with job 6, which has no `look` value, ended as *exitCode*.
private func historyStatus(job6Exit exitCode: Int = 0) throws -> StatusDocument {
  try historyStatus(
    replacing: #"Lantern Street", "exit_code": 0"#,
    with: #"Lantern Street", "exit_code": \#(exitCode)"#)
}

@Test func waitingAndRunningJobsAloneShowNoBadge() throws {
  // status-running.json has a running job, a waiting job, and one clean finished run;
  // status-waiting.json has two waiting jobs and no finished runs. Neither badges.
  #expect(Badge.label(try statusFixture("status-running.json"), seen: seen()) == nil)
  #expect(Badge.label(try statusFixture("status-waiting.json"), seen: seen()) == nil)
}

@Test func finishedUnseenRunsCountEvenWhileJobsWaitOrRun() throws {
  let text = try fixtureText("status-running.json")
  #expect(text.contains(#""look": "0""#))
  let status = try StatusDecode.decode(
    json(text.replacingOccurrences(of: #""look": "0""#, with: #""look": "2""#))
  ).get()
  #expect(Badge.label(status, seen: seen()) == "1")
  #expect(Badge.label(status, seen: seen(["00000001765180000000-3fa2c91e"])) == nil)
}

@Test func withTheQueueEmptyTheBadgeCountsUnseenRunsThatNeedALook() throws {
  // Job 9's look is 2; job 7's is 0; jobs 8 and 6 have none and exited 0.
  #expect(Badge.label(try historyStatus(), seen: seen()) == "1")
}

@Test func aFailedRunNeedsALookEvenWithNoLookValue() throws {
  #expect(Badge.label(try historyStatus(job6Exit: 1), seen: seen()) == "2")
}

@Test func aStoppedRunNeedsALook() throws {
  // A stopped run's exit is the kit's -4: it did not finish, and a stranded one may have
  // been stopped with a drainer nobody saw end.
  #expect(Badge.label(try historyStatus(job6Exit: KitExit.stopped), seen: seen()) == "2")
}

@Test func aFailedRunWithALookOfZeroStillNeedsALook() throws {
  let status = try historyStatus(
    replacing: #""exit_code": 0, "summary": "4 written"#,
    with: #""exit_code": 2, "summary": "4 written"#)
  #expect(Badge.label(status, seen: seen()) == "2")
}

@Test func aLookValueThatIsNoNumberDoesNotCount() throws {
  let status = try historyStatus(replacing: #""look": "2""#, with: #""look": "some""#)
  #expect(Badge.label(status, seen: seen()) == nil)
}

@Test func aRunMarkedSeenNoLongerCounts() throws {
  #expect(Badge.label(try historyStatus(job6Exit: 1), seen: seen([job9])) == "1")
  #expect(Badge.label(try historyStatus(job6Exit: 1), seen: seen([job9, job6])) == nil)
}

@Test func aRunThatEndedBeforeSinceCountsAsSeen() throws {
  // Job 9 ended at 11:05:00, job 6 a day earlier. Ending at since is not ending before it.
  let status = try historyStatus(job6Exit: 1)
  #expect(Badge.label(status, seen: seen(since: "2026-12-08T11:05:00Z")) == "1")
  #expect(Badge.label(status, seen: seen(since: "2026-12-08T11:05:01Z")) == nil)
}

@Test func theBadgeIsEmptyWithNoStatus() {
  #expect(Badge.label(nil, seen: seen()) == nil)
}

@Test func aRunWhoseEndCannotBeReadIsNotSeenByTime() throws {
  let status = try historyStatus(
    replacing: #""ended": "2026-12-08T11:05:00Z""#, with: #""ended": "later""#)
  #expect(Badge.label(status, seen: seen(since: "2026-12-31T00:00:00Z")) == "1")
}

@Test func aFreshSeenFileStartsNowWithNoJobs() {
  let now = Date(timeIntervalSince1970: 1_765_180_800)
  #expect(Seen.fresh(now: now) == Seen(since: "2025-12-08T08:00:00Z", jobs: []))
}

@Test func aMissingSeenFileStartsFresh() {
  let now = Date(timeIntervalSince1970: 1_765_180_800)
  #expect(Seen.read(nil, now: now) == Seen.fresh(now: now))
}

@Test func anUnreadableSeenFileOpensNothingRatherThanEverything() {
  // A file that is there but cannot be read must not mark every run opened: that would
  // drop every mark, and Clear Checked and the age-out would then remove unread runs.
  let now = Date(timeIntervalSince1970: 1_765_180_800)
  let cases = [
    "not json", #"{"jobs": []}"#, #"{"since": "whenever", "jobs": []}"#,
    #"{"since": "2026-12-08T11:05:00Z", "jobs": [1]}"#, "",
  ]
  for text in cases {
    #expect(Seen.read(json(text), now: now) == Seen.unreadable, "\(text)")
  }
  let oversized = Data(repeating: UInt8(ascii: " "), count: Seen.maxBytes + 1)
  #expect(Seen.read(oversized, now: now) == Seen.unreadable)
  #expect(Seen.read(Seen.unreadable.data, now: now) == Seen.unreadable)
}

@Test func aSeenFileWhoseSinceIsLaterThanNowKeepsItsJobsSinceTheEpoch() throws {
  // A `since` past now would cover every run by its time: each failed run would lose its
  // mark and, as checked, be removed by Clear Checked and the age-out. A clock
  // stepped back makes one too, so the file's opened runs are kept and only its `since`
  // is replaced by the epoch's.
  let now = Date(timeIntervalSince1970: 1_765_180_800)  // 2025-12-08T08:00:00Z
  let later = seen([job9], since: "2025-12-08T08:00:01Z")
  #expect(Seen.read(later.data, now: now) == Seen(since: Seen.unreadable.since, jobs: [job9]))
  let far = seen([job9, gone], since: "2999-01-01T00:00:00Z")
  let read = Seen.read(far.data, now: now)
  #expect(read == Seen(since: Seen.unreadable.since, jobs: [job9, gone]))
  // A since of exactly now, or earlier, is read as written.
  let atNow = seen([job9], since: "2025-12-08T08:00:00Z")
  #expect(Seen.read(atNow.data, now: now) == atNow)
  // The opened run stays opened; a run not listed is not seen by its time.
  let status = try historyStatus(job6Exit: 1)
  let rows = Rows.done(status, seen: read)
  #expect(rows.first { $0.id == job9 }?.needsCheck == false)
  #expect(rows.first { $0.id == job6 }?.needsCheck == true)
  #expect(!Prune.checked(status, seen: read, holding: .none).contains(job6))
}

/// *seen*'s file padded with trailing spaces to *count* bytes.
private func padded(_ seen: Seen, to count: Int) -> Data {
  let body = seen.data
  return body + Data(repeating: UInt8(ascii: " "), count: count - body.count)
}

@Test func aSeenFileAtTheCapIsRead() {
  let written = seen([job9], since: "2026-12-08T11:05:00Z")
  #expect(Seen.read(padded(written, to: Seen.maxBytes), now: Date()) == written)
}

@Test func aSeenFileOverTheCapLeavesEveryRunThatNeedsALookMarked() throws {
  // Job 9 needs a look; the file read whole would cover it twice over, by id and by time.
  let status = try historyStatus()
  let whole = seen([job9], since: "2026-12-31T00:00:00Z")
  let read = Seen.read(padded(whole, to: Seen.maxBytes + 1), now: Date())
  #expect(Badge.label(status, seen: read) == "1")
  #expect(Rows.done(status, seen: read).first { $0.id == job9 }?.needsCheck == true)
  #expect(!Prune.checked(status, seen: read, holding: .none).contains(job9))
}

/// *count* invented job ids no fixture lists, numbered 1 up, so oldest first.
private func unlistedIDs(_ count: Int) -> [String] {
  (1...count).map { String(format: "%020d-0000beef", $0) }
}

@Test func markingBoundsTheUnlistedRunsKeptAndDropsTheOldestFirst() throws {
  let status = try historyStatus(
    replacing: #""skipped_history_lines": 1"#,
    with: #""skipped_history_lines": 1, "history_total": 5000"#)
  let unlisted = unlistedIDs(Seen.maxUnlistedJobs + 50)
  let marked = seen([job9] + unlisted).marking(job7, in: status)
  let newest = unlisted.suffix(Seen.maxUnlistedJobs)
  #expect(marked == seen([job9, job7] + newest))
}

@Test func theBoundedSeenFileStaysWellUnderTheCap() throws {
  // The window lists at most 200 runs; with the most unlisted runs kept beside them, the
  // file must stay far enough under the cap that it is always read whole.
  let listed = unlistedIDs(200).map { $0.replacingOccurrences(of: "beef", with: "f00d") }
  let full = seen(listed + unlistedIDs(Seen.maxUnlistedJobs), since: "2026-12-08T11:05:00Z")
  #expect(full.data.count * 2 < Seen.maxBytes)
}

@Test func aSeenFileRoundTrips() throws {
  let written = seen([job9, job7], since: "2026-12-08T11:05:00Z")
  let text = try #require(String(bytes: written.data, encoding: .utf8))
  // The jobs are sorted, so an unchanged set writes the same bytes.
  #expect(text == #"{"jobs":["\#(job7)","\#(job9)"],"since":"2026-12-08T11:05:00Z"}"# + "\n")
  #expect(Seen.read(written.data, now: Date()) == written)
}

@Test func theSeenFileLivesInTheStateFolder() {
  #expect(
    Seen.path(stateDir: "/state/example-tool-dock") == "/state/example-tool-dock/app-seen.json")
}

@Test func markingAFinishedRunAddsItAndPrunesJobsNoLongerInTheHistory() throws {
  let marked = seen([job9, gone]).marking(job7, in: try historyStatus())
  #expect(marked == seen([job9, job7]))
}

@Test func markingKeepsOpenedRunsTheFileStillHoldsPastTheRowsShown() throws {
  // The window lists the newest rows of a longer file: an opened run past them may come
  // back into view once newer runs are cleared, so its mark is kept until the file drops it.
  let status = try historyStatus(
    replacing: #""skipped_history_lines": 1"#,
    with: #""skipped_history_lines": 1, "history_total": 250"#)
  #expect(seen([job9, gone]).marking(job7, in: status) == seen([job9, gone, job7]))
}

@Test func markingPrunesOnceTheRowsShownAreTheWholeFile() throws {
  let status = try historyStatus(
    replacing: #""skipped_history_lines": 1"#,
    with: #""skipped_history_lines": 1, "history_total": 4"#)
  #expect(seen([job9, gone]).marking(job7, in: status) == seen([job9, job7]))
}

@Test func markingNothingNewChangesNothing() throws {
  let status = try historyStatus()
  let stale = seen([job9, gone])
  // Nothing selected, a job not listed, one already seen, and one seen by its time: no
  // write, so no prune either.
  #expect(stale.marking(nil, in: status) == stale)
  #expect(stale.marking("00000001765180000099-00000099", in: status) == stale)
  #expect(stale.marking(job9, in: status) == stale)
  let late = seen(since: "2026-12-31T00:00:00Z")
  #expect(late.marking(job8, in: status) == late)
  #expect(late.marking(job6, in: status) == late)
}

@Test func aRunningJobIsNotMarkedUntilItFinishes() throws {
  let running = try statusFixture("status-running.json")
  let runningID = try #require(running.running?.jobID)
  #expect(seen().marking(runningID, in: running) == seen())
}

@Test func theLookKeyIsTheDocumentedSummaryValue() {
  // dock_kit.md tells a tool to write its summary's `look` under this key: renaming it
  // here would silently stop the badge counting every tool's runs.
  #expect(Seen.lookKey == "look")
}

// A Done row that needs a check carries a mark until it is seen, and the badge counts
// exactly the marked rows.

@Test func aDoneRowNeedsACheckUntilSeen() throws {
  let status = try historyStatus()
  let rows = Rows.done(status, seen: seen())
  #expect(rows.first { $0.id == job9 }?.needsCheck == true)  // look 2
  #expect(rows.first { $0.id == job7 }?.needsCheck == false)  // look 0
  #expect(Rows.done(status, seen: seen([job9])).first { $0.id == job9 }?.needsCheck == false)
}

@Test func aFailedRunNeedsACheckAndARunBeforeSinceDoesNot() throws {
  let failed = try historyStatus(job6Exit: 1)
  #expect(Rows.done(failed, seen: seen()).first { $0.id == job6 }?.needsCheck == true)
  let late = "2999-01-01T00:00:00Z"
  #expect(Rows.done(failed, seen: seen(since: late)).allSatisfy { !$0.needsCheck })
}

@Test func theBadgeAndTheRowsCountTheSameRuns() throws {
  let status = try historyStatus(job6Exit: 1)
  let marked = Rows.done(status, seen: seen()).count(where: \.needsCheck)
  #expect(Badge.label(status, seen: seen()) == String(marked))
}

@Test func aRecordNeedsACheckWhenItNeedsALookAndIsNotSeen() throws {
  let status = try historyStatus()
  let record9 = try #require(status.history.first { $0.jobID == job9 })
  let record7 = try #require(status.history.first { $0.jobID == job7 })
  #expect(seen().needsCheck(record9))
  #expect(!seen([job9]).needsCheck(record9))
  #expect(!seen().needsCheck(record7))
}
