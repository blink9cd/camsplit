import Foundation

/// Something the window asks the tool to do, by a button, a notification, or a sheet.
public enum Intent: Equatable, Sendable {
  /// Run *action* on *item*, an absolute path, through the queue, with optional picked *file*.
  case action(ActionInfo, item: String, file: String? = nil)
  /// Run a global *action* (no item) through the queue.
  case globalAction(ActionInfo)
  /// Stop the running job, whose action waits *graceSeconds* after its signal before it
  /// kills; nil when the status does not say.
  case stop(jobID: String, graceSeconds: Double?)
  /// Remove a waiting job from the queue.
  case remove(jobID: String)

  /// The argv that does it, always through ``Commands``.
  public func argv(_ settings: AppSettings) -> [String] {
    switch self {
    case .action(let info, let item, let file):
      return Commands.enqueue(
        settings, action: info.name, items: [URL(filePath: item)], file: file)
    case .globalAction(let info):
      return Commands.enqueueGlobal(settings, action: info.name)
    case .stop(let jobID, _):
      return Commands.stop(settings, jobID: jobID)
    case .remove(let jobID):
      return Commands.remove(settings, jobID: jobID)
    }
  }

  /// Its button's title, which also names it in the status line.
  public var title: String {
    switch self {
    case .action(let info, _, _), .globalAction(let info): return info.label
    case .stop: return "Stop"
    case .remove: return "Remove"
    }
  }

  /// The item an action queues a job for (`""` for a global action), or nil for a stop or
  /// a remove, which queue nothing. The window selects that job once it shows up.
  public var queuedItem: String? {
    switch self {
    case .action(_, let item, _): return item
    case .globalAction: return ""
    case .stop, .remove: return nil
    }
  }

  /// Its bound in seconds: none for an action, whose drainer each action's own timeout
  /// bounds; the action's grace plus 30 s for a stop, which waits that grace before it
  /// kills; 30 s for a remove.
  public var timeoutSeconds: Double? {
    switch self {
    case .action, .globalAction: return nil
    case .stop(_, let grace): return Commands.stopBound(graceSeconds: grace)
    case .remove: return Commands.boundSeconds
    }
  }
}

/// Everything the right pane and its buttons need about one job.
public struct RunDetail: Sendable {
  /// The job's row in the left column.
  public let row: RunRow
  /// The item, an absolute path.
  public let item: String
  /// The action's button label, or its name when the manifest no longer lists it.
  public let label: String
  /// The finished job's history record, or nil while it waits or runs.
  public let record: HistoryRecord?
  /// The actions this run offers, in button order.
  public let offered: [ActionInfo]
  /// The run record's absolute path, or nil when there is none or it would leave the
  /// folder it is read under.
  public let recordPath: String?
  /// The folder the record is read under, and must stay inside once every link is
  /// resolved: the row's record base when it has one, else the item; nil with no record.
  public let recordFolder: String?
  /// The running job's stop grace, or nil for any other job or when the status names none.
  public let graceSeconds: Double?
  /// The line under a waiting job's subtitle while another job runs (Q4), else nil.
  public let waitNote: String?
  /// How the job's record is read: its action's own guide, else the manifest's.
  public let tracks: TracksSpec?
  /// Where its record names its before and after: its action's own `media`, else the
  /// manifest's.
  public let media: MediaSpec?
  /// The manifest's actions, `run` first, in button order: the pane's fixed row.
  public let actions: [ActionInfo]
  /// Whether a newer running, waiting, or finished job names the same item, a clear aside.
  public let hasNewerJob: Bool
  /// Whether the item's newest run was cleared with no run of it since.
  public let itemCleared: Bool
  /// Whether this row's record is a structured schema-1 global-action record under
  /// `records/<job_id>.json` (which never inherits top-level `tracks` or `media`).
  public let usesGlobalRecord: Bool

  /// What a waiting job's pane says while another job runs.
  public static let startsAfterText = "Starts after the run in progress."

  /// The folder the record's file sits in, which its media paths are relative to and must
  /// stay inside; nil with no record.
  public var recordDir: String? {
    recordPath.map { ($0 as NSString).deletingLastPathComponent }
  }

  /// What this finished run left to review: its action's callouts, filled from the row's
  /// values and *loaded*, its record as read (nil when it could not be). None once a newer
  /// job names the item or its newest run was cleared, since the item may have changed.
  public func callouts(loaded: JSONValue?) -> [ShownCallout] {
    guard row.isNewestForItem, let record,
      let declaring = actions.first(where: { $0.name == row.action })
    else { return [] }
    return Callouts.evaluate(specs: declaring.callouts, values: record.values, record: loaded)
  }

  /// What this run can do now: each offered action, then Stop or Remove where the row
  /// allows. The pane draws ``buttons``, whose enabled slots are exactly these.
  public var intents: [Intent] {
    var intents = offered.map { Intent.action($0, item: item) }
    if row.canStop { intents.append(.stop(jobID: row.id, graceSeconds: graceSeconds)) }
    if row.canRemove { intents.append(.remove(jobID: row.id)) }
    return intents
  }

  /// The sheet shown before *intent* runs, or nil when it runs at once.
  public func confirmation(for intent: Intent) -> String? {
    switch intent {
    case .action(let info, _, let file):
      let fileName = file.map { ($0 as NSString).lastPathComponent }
      return Confirmations.action(info, itemName: row.title, fileName: fileName)
    case .globalAction(let info):
      return Confirmations.action(info, itemName: "")
    case .stop:
      return Confirmations.stop(itemName: row.title, label: label)
    case .remove:
      return Confirmations.remove(itemName: row.title, label: label)
    }
  }
}

/// Finds a job's detail in a status document.
public enum RunDetails {
  /// The detail of *jobID*, or nil when the status does not list it.
  public static func detail(jobID: String, in status: StatusDocument) -> RunDetail? {
    let pairs = zip(Rows.rows(status), items(status))
    guard let (row, item) = pairs.first(where: { $0.0.id == jobID }) else { return nil }
    let record = status.history.first { $0.jobID == jobID }
    let offered =
      record.map {
        Offer.actions(for: $0, isNewestForItem: row.isNewestForItem, in: status.actions)
      } ?? []
    let running = status.running.flatMap { $0.jobID == jobID ? $0 : nil }
    // A finished job's record comes from its history line; the running job's, from the
    // status, once the tool has named it, so its table fills in while it runs. Its base
    // comes from the same row as its path, since the path means nothing under another.
    let (recordFile, base) =
      record.map { ($0.record, $0.recordBase) } ?? (running?.record, running?.recordBase)
    let recordPath = recordFile.flatMap {
      RecordPath.resolve(item: item, record: $0, base: base)
    }
    let action = status.actions.first { $0.name == row.action }
    let usesGlobalRecord =
      item.isEmpty && action?.tracks == nil && recordFile == "records/\(jobID).json"
    return RunDetail(
      row: row, item: item, label: label(ofAction: row.action, in: status.actions),
      record: record, offered: offered,
      recordPath: recordPath, recordFolder: recordPath.map { _ in base ?? item },
      graceSeconds: running?.graceSeconds,
      waitNote: waitNote(jobID: jobID, in: status),
      // Structured global records never inherit top-level item tracks or media; an action
      // keeping a record of its own reads it through its own guide.
      tracks: usesGlobalRecord ? nil : (action?.tracks ?? status.tracks),
      media: usesGlobalRecord ? nil : (action?.media ?? status.media),
      actions: status.actions,
      hasNewerJob: !item.isEmpty && !Rows.newestJobs(status, honoringClears: false).contains(jobID),
      itemCleared: status.clearedItems.contains(item),
      usesGlobalRecord: usesGlobalRecord)
  }

  /// ``RunDetail/startsAfterText`` when *jobID* is in the queue's waiting list while some
  /// other job runs, else nil (Q4).
  public static func waitNote(jobID: String, in status: StatusDocument) -> String? {
    guard let running = status.running, running.jobID != jobID,
      status.waiting.contains(where: { $0.jobID == jobID })
    else { return nil }
    return RunDetail.startsAfterText
  }

  /// An action's label, or its name when *actions* does not list it.
  public static func label(ofAction name: String, in actions: [ActionInfo]) -> String {
    actions.first { $0.name == name }?.label ?? name
  }

  /// The job a drop of *item* made: its newest job, when that is not in *excluding* (the
  /// jobs listed before the drop). Nil until the job shows up.
  public static func newJob(
    forItem item: String, in status: StatusDocument, excluding: Set<String>
  ) -> String? {
    let pairs = zip(Rows.rows(status), items(status))
    if item.isEmpty {
      return pairs.first { $0.1.isEmpty && !excluding.contains($0.0.id) }?.0.id
    }
    let newest = Rows.newestJobs(status)
    return pairs.first {
      $0.1 == item && newest.contains($0.0.id) && !excluding.contains($0.0.id)
    }?.0.id
  }

  /// Each job's item, in the order ``Rows/rows(_:)`` lists the jobs.
  static func items(_ status: StatusDocument) -> [String] {
    (status.running.map { [$0.item] } ?? []) + status.waiting.map(\.item)
      + status.history.map(\.item)
  }
}

/// Where a run's record lives: the history keeps it relative to the item, or to the row's
/// record base when an action reads its record under a folder setting.
public enum RecordPath {
  /// The record's absolute path under *base*, an absolute non-root folder, when given, else
  /// under *item*; nil when *record* could reach outside that folder (an absolute path, a
  /// `..` part, a NUL, or an empty part: a doubled or trailing slash), when *folder* holds a
  /// NUL, or when *base* is not an absolute non-root path.
  public static func resolve(item: String, record: String, base: String? = nil) -> String? {
    guard !record.unicodeScalars.contains("\0") else { return nil }
    let parts = record.split(separator: "/", omittingEmptySubsequences: false)
    guard !parts.contains(where: { $0.isEmpty || $0 == ".." }) else { return nil }
    let folder = base ?? item
    guard !folder.isEmpty, !folder.unicodeScalars.contains("\0") else { return nil }
    // The kit writes only an absolute, non-root base; any other would be read against the
    // app's own working folder or treat the whole filesystem as the containment base.
    if let base {
      guard base.hasPrefix("/"), base.contains(where: { $0 != "/" }) else { return nil }
    }
    let trimmed = folder.hasSuffix("/") ? String(folder.dropLast()) : folder
    return "\(trimmed)/\(record)"
  }

  /// Whether *path* lies strictly inside *folder*, compared part by part, so `/music/AB`
  /// is not inside `/music/A`. Both must already have every link resolved: the history's
  /// own check on the record is only lexical, and a link inside the item could point out.
  public static func isInside(_ path: String, folder: String) -> Bool {
    let inner = path.split(separator: "/")
    let outer = folder.split(separator: "/")
    return inner.count > outer.count && inner.starts(with: outer)
  }
}

/// What a drop does: the manifest's `run` on every item dropped, asking first when `run`
/// has a confirmation, as every action with one does.
public struct DropRun: Equatable, Sendable {
  /// The items, as the drop handed them over.
  public let items: [URL]
  /// The `run` action's label, or its name before a status lists it.
  public let title: String
  /// The sheet shown before the drop is queued, or nil when it is queued at once.
  public let confirmation: String?

  /// The drop of *items*, read against the manifest's *actions* from the latest status.
  public init(items: [URL], actions: [ActionInfo]) {
    self.items = items
    title = RunDetails.label(ofAction: ActionInfo.run, in: actions)
    let run = actions.first { $0.name == ActionInfo.run }
    let names = items.map { Rows.title(ofItem: Commands.itemPath($0)) }
    confirmation =
      names.isEmpty ? nil : run.flatMap { Confirmations.action($0, itemName: Self.list(names)) }
  }

  /// The argv that queues the items and drains, through ``Commands``.
  public func argv(_ settings: AppSettings) -> [String] {
    Commands.enqueue(settings, action: ActionInfo.run, items: items)
  }

  /// *names* as one phrase: `A`, `A and B`, or `A, B, and C`.
  static func list(_ names: [String]) -> String {
    guard names.count > 2 else { return names.joined(separator: " and ") }
    return names.dropLast().joined(separator: ", ") + ", and " + names[names.count - 1]
  }
}
