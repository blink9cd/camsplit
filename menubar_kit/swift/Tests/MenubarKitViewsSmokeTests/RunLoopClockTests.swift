import Darwin
import MenubarKitViews
import Testing

// The run-loop clock's one judgment: how late each timer may fire. The timers themselves
// are the run loop's, and each tray's own run drives them.

/// A one-shot timer, such as a recheck 5 s after an answer that would light the dot, fires
/// with no slack, so a nap never stretches it.
@Test func aOneShotTimerHasNoSlack() {
  #expect(RunLoopClock.tolerance(forInterval: 5, repeats: false) == 0)
}

/// A repeating timer keeps its share of its period as slack, so wakeups can coalesce.
@Test func aRepeatingTimerKeepsItsShareOfSlack() {
  let expected = 60 * RunLoopClock.toleranceShare
  #expect(RunLoopClock.tolerance(forInterval: 60, repeats: true) == expected)
}

/// A repeating timer's share of its period is a tenth.
@Test func theShareIsATenth() {
  #expect(RunLoopClock.toleranceShare == 0.1)
}

/// The clock counts time awake only: it reads the same clock as `CLOCK_UPTIME_RAW`, which
/// stops while the Mac sleeps, and not `CLOCK_MONOTONIC_RAW`, which goes on. So a night
/// asleep ages no answer a tray holds.
@MainActor
@Test func theClockIsTheOneThatStopsInSleep() {
  let nanosecondsPerSecond = 1e9
  let before = Double(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / nanosecondsPerSecond
  let now = RunLoopClock().now
  let after = Double(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / nanosecondsPerSecond
  // Two readings bracket it, with a millisecond's room for rounding.
  #expect(now >= before - 0.001)
  #expect(now <= after + 0.001)
}
