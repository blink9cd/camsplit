import Foundation

/// The dot on the menu-bar glyph.
public enum BarDot: Sendable, Equatable {
  /// Something needs a look: orange.
  case attention
  /// Something failed: red.
  case failed
  /// Something cannot be judged: gray.
  case unknown
  /// Something was found: blue, shown only when nothing else is wrong.
  case finding
  /// Something is waiting for review: green, shown only when nothing else is wrong or found.
  case waiting
}

/// What the menu-bar item shows: the problem count and the dot, each on its own, so
/// neither hides the other.
public struct BarState: Sendable, Equatable {
  /// The largest count shown as itself; anything above reads as `"99+"`, so the count is
  /// never wider than three characters.
  public static let largestCount = 99

  /// The count beside the glyph: nil at 0, "1" to "99", then "99+".
  public let count: String?
  /// The dot, nil when the worst light is healthy, switched off, waiting, or absent.
  public let dot: BarDot?

  /// A state from its parts, taken as given.
  public init(count: String?, dot: BarDot?) {
    self.count = count
    self.dot = dot
  }

  /// The state for `problems` open problems whose worst light is `worst`.
  public init(problems: Int, worst: Light?) {
    let count: String? =
      problems == 0
      ? nil : (problems > Self.largestCount ? "\(Self.largestCount)+" : String(problems))
    let dot: BarDot?
    switch worst {
    case .failed: dot = .failed
    case .attention: dot = .attention
    case .unknown: dot = .unknown
    case .finding: dot = .finding
    case .good, .off, .waiting, nil: dot = nil
    }
    self.init(count: count, dot: dot)
  }
}
