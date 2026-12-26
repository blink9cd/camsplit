import Foundation

/// Which finished runs leave the Done list. The app alone
/// knows which runs are checked (``Seen``), so it decides; the kit's `forget` mode removes
/// them from the history (``Commands/forget(_:settings:)``). An unchecked run never goes.
public enum Prune {
  /// Seconds in the day the age-out counts in.
  public static let secondsPerDay: Double = 86_400

  /// What the Clear Checked confirmation says.
  public struct ClearPrompt: Equatable, Sendable {
    /// The question: `Clear N checked runs?`.
    public let title: String
    /// What an item loses with its newest run, or nil when no item loses anything.
    public let message: String?
  }

  /// Every checked run, newest first: each whose Done row shows no mark
  /// (``Seen/needsCheck(_:)``, the predicate the row's dot and the badge use), so a clean
  /// run the pane only passed over counts, and a row still marked stays. Each item's newest
  /// run is included, so a fully checked list clears to a blank slate.
  ///
  /// The run *pane* followed while it ran is left out while ``QueueFollow/holdsMark(_:in:)``
  /// holds it: the drainer may still start the next job, and the pane then
  /// leaves the run unchecked, so it is not yet checked either way.
  ///
  /// A run whose id breaks the job id rule (``JobID/isValid(_:)``) is never listed: the
  /// kit's `forget` refuses the whole batch when one id is malformed, so such an id would
  /// make Clear Checked and the age-out fail every time.
  public static func checked(_ status: StatusDocument, seen: Seen, holding pane: PaneSelection)
    -> [String]
  {
    let held = QueueFollow.holdsMark(pane, in: status) ? pane.followedRun : nil
    return status.history.filter {
      JobID.isValid($0.jobID) && !seen.needsCheck($0) && $0.jobID != held
    }.map(\.jobID)
  }

  /// The checked jobs (``checked(_:seen:holding:)``) that ended more than the preferences'
  /// days before *now*, newest first; none while the automatic removal is off. A run whose
  /// end cannot be read is never aged.
  public static func aged(
    _ status: StatusDocument, seen: Seen, holding pane: PaneSelection,
    preferences: AppPreferences, now: Date
  ) -> [String] {
    guard preferences.autoRemove else { return [] }
    let cutoff = now.addingTimeInterval(-Double(preferences.days) * secondsPerDay)
    let taken = Set(checked(status, seen: seen, holding: pane))
    return status.history.filter { record in
      guard taken.contains(record.jobID), let ended = Seen.date(record.ended) else {
        return false
      }
      return ended < cutoff
    }.map(\.jobID)
  }

  /// The confirmation before clearing *jobIDs*: their count, and, when an item's newest run
  /// is among them and offers actions, which items lose which actions until dropped again.
  /// The window offers an item's actions on its newest row alone, and once that run is
  /// gone the kit lists the item as cleared, so no older row offers them.
  public static func clearPrompt(_ status: StatusDocument, clearing jobIDs: [String])
    -> ClearPrompt
  {
    let count = jobIDs.count
    let title = "Clear \(count) checked \(count == 1 ? "run" : "runs")?"
    return ClearPrompt(title: title, message: lossMessage(status, clearing: Set(jobIDs)))
  }

  /// The confirmation before clearing one Done row, or nil when the id is invalid or unlisted.
  public static func forgetPrompt(_ status: StatusDocument, jobID: String) -> ClearPrompt? {
    guard JobID.isValid(jobID), let record = status.history.first(where: { $0.jobID == jobID })
    else { return nil }
    let label = Rows.title(ofItem: record.item, action: record.action, in: status.actions)
    let title = "Clear \(label) from Done?"
    return ClearPrompt(title: title, message: lossMessage(status, clearing: [jobID]))
  }

  /// Sentence naming items and actions lost when *jobIDs* are cleared, or nil when none.
  private static func lossMessage(_ status: StatusDocument, clearing jobIDs: Set<String>)
    -> String?
  {
    let losses = lostActions(status, clearing: jobIDs)
    guard !losses.items.isEmpty else { return nil }
    let several = losses.items.count > 1
    return "\(DropRun.list(losses.items)) \(several ? "lose" : "loses") "
      + "\(DropRun.list(losses.labels)) until \(several ? "they are" : "it is") dropped again."
  }

  /// The items whose newest run is among *jobIDs* and offers actions, newest first, and the
  /// labels of those actions, in button order.
  static func lostActions(_ status: StatusDocument, clearing jobIDs: Set<String>)
    -> (items: [String], labels: [String])
  {
    let newest = Rows.newestJobs(status)
    var items: [String] = []
    var lost: Set<String> = []
    for record in status.history where jobIDs.contains(record.jobID) {
      let offered = Offer.actions(
        for: record, isNewestForItem: newest.contains(record.jobID), in: status.actions)
      guard !offered.isEmpty else { continue }
      items.append(Rows.title(ofItem: record.item))
      lost.formUnion(offered.map(\.name))
    }
    let labels = status.actions.filter { lost.contains($0.name) }.map(\.label)
    return (items, labels)
  }
}
