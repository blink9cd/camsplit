import Foundation

/// What a menu section shows when it has no rows. Every section must answer it, so no tray
/// can draw a heading over nothing.
public enum WhenEmpty: Sendable, Equatable {
  /// The whole section, divider included, is left out.
  case hide
  /// The heading, then a message line with this text, such as `None`.
  case message(String)
}

/// What a menu section draws: its rows, a message under its heading, or nothing at all.
public enum SectionFill: Sendable, Equatable {
  /// The section's own rows.
  case content
  /// The heading, then a message line with this text in place of the rows.
  case message(String)
  /// Nothing: no divider, no heading, no rows.
  case hidden

  /// The fill for a section that is `isEmpty` and answers `whenEmpty`: its rows when it
  /// has any, else what `whenEmpty` says.
  public static func decide(isEmpty: Bool, whenEmpty: WhenEmpty) -> SectionFill {
    guard isEmpty else { return .content }
    switch whenEmpty {
    case .hide: return .hidden
    case .message(let text): return .message(text)
    }
  }
}
