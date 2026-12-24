import Foundation

/// One thing a tray says is wrong, as an acknowledgment remembers it.
public struct Problem: Sendable, Equatable, Identifiable {
  /// The row's own name: the same from one read to the next, never its position, and never
  /// shared with another row.
  public let id: String
  /// What failed, one entry for each reason the row fails now: a run's stamp, a bucket id, a
  /// report count, a signature. Each changes when its failure does and at no other time, so it
  /// holds no elapsed time and no moving number; a row with only its text to offer passes
  /// `Cause.steady(_:)` of it. Empty when the row can name no cause.
  public let causes: Set<String>
  /// How bad it is now.
  public let light: Light
  /// Whether an acknowledged cause missing from `causes` is only unseen, not gone: true for a
  /// row judged from random samples. Its causes are then remembered until its row is named
  /// healthy (`Acknowledgments.reconcile`).
  public let remembersCauses: Bool

  /// The problem named `id`, failing for every one of `causes`, lit `light`.
  public init(id: String, causes: Set<String>, light: Light, remembersCauses: Bool = false) {
    self.id = id
    self.causes = causes
    self.light = light
    self.remembersCauses = remembersCauses
  }

  /// The problem named `id`, failing for `cause` alone, lit `light`.
  public init(id: String, cause: String, light: Light, remembersCauses: Bool = false) {
    self.init(id: id, causes: [cause], light: light, remembersCauses: remembersCauses)
  }

  /// The causes in one line, sorted, for reading only: compare `causes`, never this.
  public var cause: String { causes.sorted().joined(separator: ", ") }
}

/// A tray's rows split by what the user has acknowledged, and the bar the rest make. Every
/// tray draws its rows and its bar from one, so a row cannot leave the list and stay counted.
public struct ProblemSplit<Row> {
  /// The rows whose problem still needs a look, in the order given.
  public let active: [Row]
  /// The rows whose problem is acknowledged, in the order given.
  public let acknowledged: [Row]
  /// The active rows' problems, which Acknowledge all acknowledges.
  public let activeProblems: [Problem]

  /// `rows` split by `acknowledgments`, `problem` giving each row's problem. A row with none,
  /// or with a light that is no problem, is in neither list.
  public init(_ rows: [Row], acknowledgments: Acknowledgments, problem: (Row) -> Problem?) {
    var active: [Row] = []
    var acknowledged: [Row] = []
    var activeProblems: [Problem] = []
    for row in rows {
      guard let found = problem(row), found.light.isProblem else { continue }
      if acknowledgments.suppresses(found) {
        acknowledged.append(row)
      } else {
        active.append(row)
        activeProblems.append(found)
      }
    }
    self.active = active
    self.acknowledged = acknowledged
    self.activeProblems = activeProblems
  }

  /// How many problems still need a look: the bar's count.
  public var count: Int { activeProblems.count }

  /// The worst light still needing a look, nil when nothing does: the bar's dot.
  public var worst: Light? { Light.worst(activeProblems.map(\.light)) }

  /// The menu bar's count and dot.
  public var bar: BarState { BarState(problems: count, worst: worst) }

  /// Whether to offer Acknowledge all: only where it saves a click.
  public var offersAcknowledgeAll: Bool { count > 1 }
}

extension ProblemSplit where Row == Problem {
  /// `problems` split by `acknowledgments`: the bar of a tray whose sections hold different
  /// kinds of row, over all their problems at once.
  public init(_ problems: [Problem], acknowledgments: Acknowledgments) {
    self.init(problems, acknowledgments: acknowledgments) { $0 }
  }
}

extension ProblemSplit: Sendable where Row: Sendable {}
extension ProblemSplit: Equatable where Row: Equatable {}
