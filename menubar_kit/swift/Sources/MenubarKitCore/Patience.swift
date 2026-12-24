/// How long a check may go without any answer before its row asks for a look: one hour.
/// A development machine under load can answer late for many minutes, and nothing a tray
/// shows is urgent enough to turn orange for that.
public let defaultPatienceSeconds: Double = 3600

/// What to show for a check that may be slow.
public enum Standing<Value: Equatable & Sendable>: Equatable, Sendable {
  /// The check answered this time.
  case current(Value)
  /// The check was slow; its last answer, `ageSeconds` old, still stands. That answer may be
  /// a failure: it is carried as it was given, and the tray colors the row by it.
  case held(Value, ageSeconds: Double)
  /// The check was slow and has never answered.
  case waiting
  /// No answer for the limit or longer. It carries the last answer, or nil when there never
  /// was one, and the age is counted from that answer, or from the first slow check.
  case overdue(Value?, ageSeconds: Double)
}

/// Keeps a check's last answer, good or bad, while the check is slow, and says when to stop
/// trusting it.
///
/// Feed it each result: `answered` with any answer the check itself gave, a failure among
/// them, and `slow` when the check ran past its bound. It never judges a value, so a slow
/// check neither clears a failure nor makes one.
///
/// Pass `MenubarClock.now`. That clock stops while the Mac sleeps, so sleep is not slowness:
/// a night asleep adds nothing to the age, while awake stretches add up, however many sleeps
/// come between, and a hung check still turns overdue. Every age is therefore time awake; a
/// tray that shows when an answer came keeps that answer's own date. On any other clock
/// only differences count. A reading earlier than the last one is a clock that was set back:
/// the age stays where it was and goes on from there, so a change of the clock neither hides
/// an overdue check nor makes one.
public struct Patience<Value: Equatable & Sendable>: Equatable, Sendable {
  /// The count since the last answer or, before there is one, since the first slow check.
  private struct Count: Equatable, Sendable {
    /// Where the count starts, moved back with the clock when the clock moves back.
    var start: Double
    /// The latest reading, which the next one is compared with.
    var latest: Double

    /// The seconds from the start to `now`, never fewer than at the last reading.
    mutating func age(at now: Double) -> Double {
      if now < latest { start -= latest - now }
      latest = now
      return now - start
    }
  }

  /// The age, in seconds awake, from which a check is overdue.
  private let limitSeconds: Double
  /// The last answer, good or bad, if there has been one.
  private var lastAnswer: Value?
  /// The running count, or nil before the first result.
  private var count: Count?

  /// A check with no result yet, overdue once `limitSeconds` pass without an answer.
  public init(limitSeconds: Double = defaultPatienceSeconds) {
    self.limitSeconds = limitSeconds
  }

  /// The check answered `value` at `now`; the count starts again from here.
  public mutating func answered(_ value: Value, at now: Double) -> Standing<Value> {
    lastAnswer = value
    count = Count(start: now, latest: now)
    return .current(value)
  }

  /// The check was slow at `now`: its last answer stands until the limit is reached.
  public mutating func slow(at now: Double) -> Standing<Value> {
    var counted = count ?? Count(start: now, latest: now)
    let age = counted.age(at: now)
    count = counted
    if age >= limitSeconds { return .overdue(lastAnswer, ageSeconds: age) }
    guard let lastAnswer else { return .waiting }
    return .held(lastAnswer, ageSeconds: age)
  }
}
