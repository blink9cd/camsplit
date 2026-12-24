import Foundation

/// How one health row reads: the light a tray draws beside an agent or check.
public enum Light: Sendable, Equatable {
  /// Healthy: green.
  case good
  /// Needs a look: orange.
  case attention
  /// Ran and failed: red.
  case failed
  /// Cannot be judged: gray.
  case unknown
  /// Something was found, such as a new fuzz finding or a believed lead: blue. Not an
  /// error and not a warning, so it ranks below both and below `unknown`.
  case finding
  /// Switched off: a hollow gray ring.
  case off
  /// Asked, slow, and never answered yet: a short gray dash. Nothing is known, so it is
  /// neither colored nor counted, and ranks with the quiet lights.
  case waiting

  /// What VoiceOver reads for the light's dot.
  public var spokenName: String {
    switch self {
    case .good: "healthy"
    case .attention: "needs a look"
    case .failed: "failed"
    case .unknown: "cannot judge"
    case .finding: "finding"
    case .off: "switched off"
    case .waiting: "waiting"
    }
  }

  /// How bad the light is, worst first: failed 0, attention 1, unknown 2, finding 3, and
  /// good, off, and waiting 4. A tray sorts and picks its worst light by this, so every tray
  /// ranks alike.
  public var rank: Int {
    switch self {
    case .failed: 0
    case .attention: 1
    case .unknown: 2
    case .finding: 3
    case .good, .off, .waiting: 4
    }
  }

  /// Whether the light is something wrong, which the bar counts and the user can
  /// acknowledge: every light but `good`, `off`, and `waiting`.
  public var isProblem: Bool { rank < Light.good.rank }

  /// The worst of `lights` by `rank`, nil when there are none.
  public static func worst(_ lights: [Light]) -> Light? {
    lights.min { $0.rank < $1.rank }
  }
}

// A light as a tray keeps it between launches: by a name of its own, never by its rank, which
// moves whenever a light is added.
extension Light {
  /// Every light, to find one by its stored name.
  private static let every: [Light] = [
    .good, .attention, .failed, .unknown, .finding, .off, .waiting,
  ]

  /// The name the light is kept under. Never change one: a kept name that no light has reads
  /// as malformed.
  public var storedName: String {
    switch self {
    case .good: "good"
    case .attention: "attention"
    case .failed: "failed"
    case .unknown: "unknown"
    case .finding: "finding"
    case .off: "off"
    case .waiting: "waiting"
    }
  }

  /// The light kept as `storedName`, nil when no light has that name.
  public init?(storedName: String) {
    guard let light = Self.every.first(where: { $0.storedName == storedName }) else { return nil }
    self = light
  }
}
