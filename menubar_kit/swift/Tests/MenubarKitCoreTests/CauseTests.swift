import Testing

@testable import MenubarKitCore

// The lines below are the shapes the trays' own message builders write, each with the age it
// carries at two different moments. A cause that kept the age would bring an acknowledged row
// back by itself.
@Test(arguments: [
  ("last nightly run was 36 hours ago", "last nightly run was 60 hours ago"),
  ("ran 4 hours ago", "ran 1 hour ago"),
  ("heartbeat 69 minutes ago", "heartbeat 3 h 5 min ago"),
  ("stale: 30 hours old", "stale: 31 hours old"),
  ("not rebuilt for 40 min", "not rebuilt for 2 d"),
  ("not rebuilt for 59 s", "not rebuilt for 3 h"),
  ("stale (3 h since last run)", "stale (1 h 5 min since last run)"),
  (
    "no run has completed for 2 d; the last failed: exit 1",
    "no run has completed for 3 d; the last failed: exit 1"
  ),
  (
    "the run begun 5 h ago never finished: building",
    "the run begun 12 min ago never finished: building"
  ),
  ("no answer for 1 h 10 min (launchctl timed out)", "no answer for 8 h (launchctl timed out)"),
  ("the newest complete snapshot is 36 h old", "the newest complete snapshot is 2,400 h old"),
  (
    "the newest snapshot is still not uploaded 5 h after it was taken",
    "the newest snapshot is still not uploaded 29 h after it was taken"
  ),
  ("no successful refresh run in 2 days", "no successful refresh run in 13 days"),
  (
    "sweep is stale: last run 2026-12-01 04:00 (>= 8d ago)",
    "sweep is stale: last run 2026-12-01 04:00 (>= 15d ago)"
  ),
  ("Last read <1m ago", "Last read 59m ago"),
  ("queue stuck, last fed less than a minute ago", "queue stuck, last fed about an hour ago"),
  ("failing for 3 days", "failing for more than 2 weeks, 1 day"),
  ("idle 1.5 h, never freed", "idle 26.0 h, never freed"),
  ("a 36-hour-old lock", "a 48-hour-old lock"),
  ("last sent just now", "last sent moments ago"),
  ("No Answer For 2 Hours", "No Answer For 3 Hours"),
])
func anElapsedTimeNeverChangesACause(early: String, late: String) {
  #expect(Cause.steady(early) == Cause.steady(late))
  #expect(Cause.steady(early) != "")
}

@Test(arguments: [
  "As of 3:30 PM: disk missing",
  "As of yesterday 2:15 PM: disk missing",
  "As of Nov 22 2:15 PM: disk missing",
  "As of 14:05: disk missing",
  "As of 2026-12-22T14:05:00+00:00: disk missing",
  "As of 2026-12-22 14:05 UTC: disk missing",
  "As of an earlier check: disk missing",
  "disk missing, as of 2:15 PM",
  "disk missing, as of yesterday 2:15 PM",
])
func whenAnAnswerWasReadNeverChangesACause(text: String) {
  #expect(Cause.steady(text) == "disk missing")
}

@Test(arguments: [
  ("last run 20261201-040000 failed 3 hours ago", "last run 20261208-040000 failed 3 hours ago"),
  (
    "no run has recorded since 2026-12-01T04:00:00",
    "no run has recorded since 2026-12-02T04:00:00"
  ),
  ("failed · ended Nov 2", "failed · ended Dec 2"),
  ("exit 1", "exit 2"),
  ("exit 1 for 3 days", "exit 2 for 3 days"),
  ("run 7 has been running for over 26 hours", "run 8 has been running for over 26 hours"),
  ("signature 5d3f0a2b", "signature 6d3f0a2b"),
  ("bucket 3d: heap overflow", "bucket 4d: heap overflow"),
  ("built 12:00", "built 13:00"),
  ("mismatch as of build 12", "mismatch as of build 13"),
  ("no answer for 2 h (launchctl timed out)", "no answer for 2 h (codesign timed out)"),
  ("4 runs failed", "5 runs failed"),
])
func whatTellsTwoFailuresApartIsKept(one: String, other: String) {
  #expect(Cause.steady(one) != Cause.steady(other))
}

@Test(arguments: [
  "2 refused plays for 3 sessions", "past the 30-hour threshold", "every 4h (00:30..20:30)",
  "the last run (2026-12-22T06:30:00) failed to keep 3 reports", "$41.20 / $180.00",
  "Paused (signed out)", "",
])
func aTextWithNoElapsedTimeIsItsOwnCause(text: String) {
  #expect(Cause.steady(text) == text)
}

@Test func whatIsLeftReadsAsOneLine() {
  #expect(Cause.steady("  started 12:00 (2 h ago) \n late ") == "started 12:00 late")
  #expect(Cause.steady("snapshot 2026-12-13 (0d old, max 7d)") == "snapshot 2026-12-13 (, max 7d)")
}
