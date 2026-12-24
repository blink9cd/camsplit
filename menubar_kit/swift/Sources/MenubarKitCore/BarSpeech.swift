import Foundation

/// The words a tray's count stands for, in both numbers: "needs triage" and "need triage".
/// Each tray supplies its own.
public struct CountPhrase: Sendable, Equatable {
  /// The phrase after a count of one, as "needs a look".
  public let singular: String
  /// The phrase after any other count, as "need a look".
  public let plural: String

  /// A phrase reading `singular` after a count of one and `plural` after any other.
  public init(singular: String, plural: String) {
    self.singular = singular
    self.plural = plural
  }

  /// The form for `count` as the bar shows it: only a bare "1" takes the singular, so
  /// "99+" reads as plural.
  public func form(for count: String) -> String {
    count == "1" ? singular : plural
  }
}

/// What VoiceOver reads for a tray's bar label: the count and the tray's phrase when there
/// is a count, otherwise what the dot means.
public enum BarSpeech {
  /// Read with no count and no dot.
  public static let allClear = "all clear"
  /// Read with no count and the attention dot.
  public static let attention = "something needs a look"
  /// Read with no count and the unknown dot.
  public static let unknown = "something cannot be judged"
  /// Read with no count and the failed dot.
  public static let failed = "something failed"
  /// Read with no count and the finding dot.
  public static let finding = "something was found"
  /// Read with no count and the waiting dot.
  public static let waiting = "something is waiting"

  /// The bar's spoken label for `app` showing `state`: `<app>: <count> <phrase>` with a
  /// count, the dot never changing it; with none, `<app>: ` and the dot's words.
  public static func describe(app: String, state: BarState, phrase: CountPhrase) -> String {
    guard let count = state.count else { return "\(app): \(words(for: state.dot))" }
    return "\(app): \(count) \(phrase.form(for: count))"
  }

  /// The words for `dot` with no count beside it, without the `<app>:` prefix, for a tray
  /// that speaks something of its own first.
  public static func words(for dot: BarDot?) -> String {
    switch dot {
    case nil: allClear
    case .attention: attention
    case .unknown: unknown
    case .failed: failed
    case .finding: finding
    case .waiting: waiting
    }
  }
}
