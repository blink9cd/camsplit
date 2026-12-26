import Foundation

/// Tracks finished history rows that already existed when the app launched so the window
/// starts clean and offers an on-demand "Restore history (N)" toggle without hiding
/// running, waiting, or newly finished jobs from the current session.
public struct SessionHistory: Equatable, Sendable {
  /// Job IDs of finished history records present on the first status read.
  public private(set) var priorIDs: Set<String> = []
  /// Whether ``seedIfNeeded(from:)`` has captured the initial history snapshot.
  public private(set) var initialized = false
  /// Whether pre-launch history rows are currently visible.
  public var showingPrior = false

  public init(
    priorIDs: Set<String> = [],
    initialized: Bool = false,
    showingPrior: Bool = false
  ) {
    self.priorIDs = priorIDs
    self.initialized = initialized
    self.showingPrior = showingPrior
  }

  /// Captures pre-existing finished job IDs on the first status read; subsequent calls
  /// are no-ops so jobs finishing during this session show immediately.
  public mutating func seedIfNeeded(from status: StatusDocument) {
    guard !initialized else { return }
    priorIDs = Set(status.history.map(\.jobID))
    initialized = true
  }

  /// Filters *rows* to those visible under the current session-history state:
  /// all rows when ``showingPrior`` is true; otherwise running, waiting, and
  /// new-this-session finished rows.
  public func visibleRows(_ rows: [RunRow]) -> [RunRow] {
    guard !showingPrior else { return rows }
    return rows.filter { $0.section != .done || !priorIDs.contains($0.id) }
  }

  /// Number of finished rows currently hidden because they predate this session.
  public func hiddenCount(in rows: [RunRow]) -> Int {
    guard !showingPrior else { return 0 }
    return rows.count { $0.section == .done && priorIDs.contains($0.id) }
  }

  /// Footer toggle label for *rows*, or nil when no prior history rows remain in *rows*.
  public func restoreLabel(in rows: [RunRow]) -> String? {
    if showingPrior {
      let hasPrior =
        !priorIDs.isEmpty && rows.contains { $0.section == .done && priorIDs.contains($0.id) }
      return hasPrior ? "Hide old history" : nil
    }
    let hidden = hiddenCount(in: rows)
    return hidden > 0 ? "Restore history (\(hidden))" : nil
  }

  /// Adjusts *settled* so a hidden pre-launch finished row is never selected while
  /// ``showingPrior`` is false, falling back to running, new finished, waiting, or none.
  public func visibleSelection(
    _ settled: PaneSelection, in status: StatusDocument
  ) -> PaneSelection {
    guard !showingPrior, let id = settled.id else { return settled }
    if status.running?.jobID == id || status.waiting.contains(where: { $0.jobID == id })
      || !priorIDs.contains(id)
    {
      return settled
    }
    let fallback =
      status.running?.jobID
      ?? status.history.first { !priorIDs.contains($0.jobID) }?.jobID
      ?? status.waiting.first?.jobID
    return fallback.map { .chosen($0, origin: .followed, in: status) } ?? .none
  }
}
