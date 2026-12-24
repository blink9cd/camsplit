// A tray's clock and timers, over the main run loop.
//
// Excluded from coverage as a real-host seam: it only hands work to `Timer`. Its one
// judgment, each timer's tolerance, is a pure static function the
// MenubarKitViewsSmokeTests target checks.
import Foundation
import MenubarKitCore

/// `MenubarClock` over the system uptime and `Timer`s on the main run loop, in the common
/// modes so they keep firing while the menu is open.
@MainActor
public final class RunLoopClock: MenubarClock {
  /// The share of its period a repeating timer may fire late by, so wakeups can coalesce.
  nonisolated public static let toleranceShare = 0.1

  /// A clock on the main run loop.
  public init() {}

  /// Seconds the Mac has been awake since boot: monotonic, so a wall-clock change never
  /// moves it, and stopped while the Mac sleeps. Apple's reference for `systemUptime` reads
  /// "The amount of time the system has been awake since the last time it was restarted."
  public var now: Double { ProcessInfo.processInfo.systemUptime }

  /// Run `body` every `seconds` until canceled.
  public func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  {
    schedule(after: seconds, repeats: true, body)
  }

  /// Run `body` once, `seconds` from now.
  public func once(after seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  {
    schedule(after: seconds, repeats: false, body)
  }

  /// The slack a timer of `interval` seconds may fire late by. A repeating timer (a
  /// periodic check) takes `toleranceShare` of its period, letting the system batch the
  /// wakeups; a one-shot timer takes none, since it times something a person waits on (a
  /// recheck, a poll, a reconnect, the next line shown), which a late fire would delay.
  nonisolated public static func tolerance(forInterval interval: Double, repeats: Bool)
    -> Double
  {
    repeats ? interval * toleranceShare : 0
  }

  /// A timer on the main run loop's common modes.
  private func schedule(
    after interval: Double, repeats: Bool, _ body: @escaping @MainActor () -> Void
  ) -> any Cancellable {
    let timer = Timer(timeInterval: interval, repeats: repeats) { _ in
      MainActor.assumeIsolated { body() }
    }
    timer.tolerance = Self.tolerance(forInterval: interval, repeats: repeats)
    RunLoop.main.add(timer, forMode: .common)
    return TimerHandle(timer: timer)
  }
}

/// A scheduled timer's handle: canceling it invalidates the timer.
@MainActor
final class TimerHandle: Cancellable {
  private let timer: Timer

  /// A handle on `timer`.
  init(timer: Timer) {
    self.timer = timer
  }

  /// Stop the timer.
  func cancel() {
    timer.invalidate()
  }
}
