import Foundation

/// One row of the window's left column: a running, waiting, or finished job.
public struct RunRow: Identifiable, Sendable {
  /// Where the row is listed.
  public enum Section: Sendable {
    /// Running or waiting.
    case now
    /// In the history.
    case done
  }

  /// The job id.
  public let id: String
  public let section: Section
  /// The item's folder name, never its full path.
  public let title: String
  /// The progress or "waiting", named by a non-default action as the strip names it; or a
  /// finished job's summary.
  public let subtitle: String
  /// The action's name.
  public let action: String
  /// Whether no newer job, running, waiting, or finished, names the same item. The tool
  /// acts on an item's newest run, so the window offers actions on this row alone.
  public let isNewestForItem: Bool
  /// Only the running row can be stopped.
  public let canStop: Bool
  /// Only a waiting row can be removed.
  public let canRemove: Bool
  /// Whether a finished run needs a check: it needs a look and has not been
  /// seen (``Seen/needsCheck(_:)``). Always false for a running or waiting row.
  public let needsCheck: Bool
}

/// Builds the left column from a status document.
public enum Rows {
  /// The subtitle of a running job before its first progress line.
  public static let runningText = "running"
  /// The subtitle of a waiting job.
  public static let waitingText = "waiting"

  /// Running, then waiting in queue order, then history newest first. A history row needs a
  /// check by *seen*; with no seen file read yet, none does, as the badge then counts none.
  public static func rows(_ status: StatusDocument, seen: Seen? = nil) -> [RunRow] {
    let newest = newestJobs(status)
    var rows: [RunRow] = []
    if let running = status.running {
      rows.append(
        RunRow(
          id: running.jobID, section: .now,
          title: title(ofItem: running.item, action: running.action, in: status.actions),
          subtitle: Strip.line(of: running, in: status.actions), action: running.action,
          isNewestForItem: newest.contains(running.jobID), canStop: true, canRemove: false,
          needsCheck: false))
    }
    for job in status.waiting {
      rows.append(
        RunRow(
          id: job.jobID, section: .now,
          title: title(ofItem: job.item, action: job.action, in: status.actions),
          subtitle: named(waitingText, action: job.action, in: status.actions),
          action: job.action, isNewestForItem: newest.contains(job.jobID), canStop: false,
          canRemove: true, needsCheck: false))
    }
    for record in status.history {
      rows.append(
        RunRow(
          id: record.jobID, section: .done,
          title: title(ofItem: record.item, action: record.action, in: status.actions),
          subtitle: record.summary, action: record.action,
          isNewestForItem: newest.contains(record.jobID), canStop: false, canRemove: false,
          needsCheck: seen?.needsCheck(record) ?? false))
    }
    return rows
  }

  /// The Done list: the finished runs alone, newest first. Running and waiting jobs show
  /// in the strip above it (``Strip``), so starting or removing one never shifts this list.
  /// Each row needs a check by *seen* (``RunRow/needsCheck``).
  public static func done(_ status: StatusDocument, seen: Seen?) -> [RunRow] {
    rows(status, seen: seen).filter { $0.section == .done }
  }

  /// The id of each item's newest job. Newest first is the waiting jobs latest first, then
  /// the running one (claimed before any still waiting), then the history as listed. An
  /// item whose newest run was cleared (``StatusDocument/clearedItems``) has no newest
  /// finished run: the tool acts on the run it now holds as newest, which no row shows,
  /// so its rows offer nothing until it is dropped again.
  ///
  /// With *honoringClears* false, a cleared item's newest listed run counts as its newest,
  /// so the pane can tell a run some newer job replaced from one a clear left behind,
  /// which a grayed button gives two different reasons for.
  static func newestJobs(_ status: StatusDocument, honoringClears: Bool = true) -> Set<String> {
    var jobs = status.waiting.reversed().map { ($0.item, $0.jobID) }
    if let running = status.running { jobs.append((running.item, running.jobID)) }
    let cleared = honoringClears ? Set(status.clearedItems) : []
    jobs += status.history.filter { !cleared.contains($0.item) }.map { ($0.item, $0.jobID) }
    var seen: Set<String> = []
    var newest: Set<String> = []
    for (item, jobID) in jobs where !item.isEmpty && seen.insert(item).inserted {
      newest.insert(jobID)
    }
    return newest
  }

  /// *text* led by the action's label (`Sync timing: running`) unless the action is the
  /// default run, which a drop starts and which so needs no name. The strip and the pane
  /// both name a job this way.
  static func named(_ text: String, action: String, in actions: [ActionInfo]) -> String {
    guard action != ActionInfo.run else { return text }
    return "\(RunDetails.label(ofAction: action, in: actions)): \(text)"
  }

  /// An item's last path part, a trailing slash ignored; the root reads as itself.
  public static func title(ofItem item: String) -> String {
    (item as NSString).lastPathComponent
  }

  /// A job's display title: the item's name, or the action's label for a global job.
  public static func title(
    ofItem item: String, action: String, in actions: [ActionInfo]
  ) -> String {
    item.isEmpty ? RunDetails.label(ofAction: action, in: actions) : title(ofItem: item)
  }
}

/// Which run the window shows once the status changes.
public enum Selection {
  /// *current* when the status lists it; else the running job, else the newest finished
  /// job, else the first waiting job, else nil. A removed or vanished job so moves the
  /// window to the run that matters now instead of leaving it showing nothing.
  public static func settle(current: String?, in status: StatusDocument) -> String? {
    if let current, isListed(current, in: status) { return current }
    return status.running?.jobID ?? status.history.first?.jobID ?? status.waiting.first?.jobID
  }

  /// Whether the status lists *jobID* as running, waiting, or finished.
  static func isListed(_ jobID: String, in status: StatusDocument) -> Bool {
    status.running?.jobID == jobID || status.waiting.contains { $0.jobID == jobID }
      || status.history.contains { $0.jobID == jobID }
  }
}

/// The Dock icon's badge.
public enum Badge {
  /// The count of finished runs that need a check (``Seen/needsCheck(_:)``), the Done rows
  /// marked; nil at zero or with no status. Never counts waiting or running jobs.
  public static func label(_ status: StatusDocument?, seen: Seen) -> String? {
    guard let status else { return nil }
    let count = status.history.count(where: seen.needsCheck)
    return count == 0 ? nil : String(count)
  }
}
