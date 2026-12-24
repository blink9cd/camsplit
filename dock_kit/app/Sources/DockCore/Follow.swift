import Foundation

/// The job a drop or a window action waits to select: the first job for *item* that shows
/// up which was not listed when the command started. The window selects it once a status
/// read finds it, so the window follows the job rather than staying on the run the command
/// was started from; a drop's job that only waits behind a running job is not selected
/// (Q3), so the running job stays in the main pane.
public struct PendingJob: Equatable, Sendable {
  /// What a status read makes of the wait.
  public enum Resolution: Equatable, Sendable {
    /// The job is not listed yet: keep waiting.
    case notYet
    /// Select the job, and stop waiting.
    case select(String)
    /// The job is listed but is not to be selected: stop waiting, selection unchanged.
    case leave
  }

  /// The item the command queues a job for.
  public let item: String
  /// The jobs listed before the command ran: none of them is its job.
  public let seen: Set<String>
  /// Whether the job is selected even when it only waits behind a running job: true for
  /// an action started from the window or a notification, which the owner asked for by
  /// name; false for a drop (``DropSelection``).
  public let followsQueued: Bool
  /// Tells two waits apart that share an item and a listing: two clicks before a status
  /// read, whose commands each end on their own.
  private let token = UUID()

  /// A wait for the next job for *item*, past every row in *listed*.
  public init(item: String, listed: [RunRow], followsQueued: Bool = true) {
    self.item = item
    seen = Set(listed.map(\.id))
    self.followsQueued = followsQueued
  }

  /// The job the command queued, once *status* lists it as its item's newest; else nil.
  public func job(in status: StatusDocument) -> String? {
    RunDetails.newJob(forItem: item, in: status, excluding: seen)
  }

  /// What *status* makes of the wait: not yet while the job is unlisted; else select it,
  /// unless it is a drop's job waiting behind a running one.
  public func resolve(in status: StatusDocument) -> Resolution {
    guard let job = job(in: status) else { return .notYet }
    return followsQueued || DropSelection.selects(job, in: status) ? .select(job) : .leave
  }

  /// What waits once the command that set *own* has ended and a status read after it was
  /// applied. A wait still for *own* found no job in that read, so the command queued
  /// nothing (it was refused, or failed before queuing) and the wait is dropped: kept, it
  /// would take the selection for a later, unrelated job for the item. Another command's
  /// wait, *current* when it is not *own*, is kept.
  public static func afterCommand(_ current: PendingJob?, own: PendingJob?) -> PendingJob? {
    current == own ? nil : current
  }
}

/// Whether a drop's job, from the Dock, the drop area, the Choose button, or the Quick Action's
/// hand-off, takes the selection (Q3): not while it only waits behind a running job, so
/// the run in progress stays in the main pane; a drop onto an idle queue is selected.
public enum DropSelection {
  /// False when *jobID* waits and another job runs; true otherwise, a job no read lists
  /// yet included, since the read after it settles the selection.
  public static func selects(_ jobID: String, in status: StatusDocument) -> Bool {
    guard status.running != nil else { return true }
    return !status.waiting.contains { $0.jobID == jobID }
  }
}

/// How the window's selection was last set.
public enum SelectionOrigin: Equatable, Sendable {
  /// By the app: a drop, a window action, a notification, a show request, a follow, or a
  /// vanished job's replacement. The pane follows the queue from here.
  case followed
  /// By a click on a Done row or on the strip's running job. It pins the pane.
  case hand
}

/// Whether the pane follows the queue to the job that starts next.
public enum QueueFollow {
  /// The job now running when *origin* is ``SelectionOrigin/followed`` and the running job
  /// changed between *previous* and *status* (a new job started, from idle or after another
  /// ended); else *current*. A hand selection is kept, whatever starts, and the first read
  /// (no *previous*) follows nothing. ``Selection/settle(current:in:)`` runs after this, and
  /// still moves a selection the status no longer lists.
  public static func next(
    current: String?, origin: SelectionOrigin, previous: StatusDocument?,
    status: StatusDocument
  ) -> String? {
    guard origin == .followed, let previous, let started = status.running?.jobID,
      started != previous.running?.jobID
    else { return current }
    return started
  }

  /// The selection after a status read *status*, *previous* the read before it, and
  /// *picked* the job a drop or a window action waits for, when this read lists it. In
  /// order: the job that started (``next(current:origin:previous:status:)``); then
  /// *picked*, which wins, since the owner asked for it by name; then
  /// ``Selection/settle(current:in:)``, when the job chosen so far is not listed. An
  /// unchanged id keeps *current* whole, its origin and followed run included; any change
  /// is a followed selection (``PaneSelection/chosen(_:origin:in:)``), so a hand-picked
  /// job that is removed takes its pin with it.
  public static func settle(
    _ current: PaneSelection, previous: StatusDocument?, status: StatusDocument,
    picked: String?
  ) -> PaneSelection {
    let followed = next(
      current: current.id, origin: current.origin, previous: previous, status: status)
    let settled = Selection.settle(current: picked ?? followed, in: status)
    return settled == current.id ? current : .chosen(settled, origin: .followed, in: status)
  }

  /// Whether *selection*'s run is kept from being marked opened by *status*: it is a run
  /// the pane followed while it ran or waited, and the drainer may still start the next
  /// job (it holds its lock, or a job waits). The drainer records a finished run before it
  /// starts the next, so a read can land between the two; marking there would open a run
  /// the next read leaves by following the queue, which stays unchecked. A hand
  /// selection, or a finished run chosen by a show request or a notification, holds
  /// nothing.
  public static func holdsMark(_ selection: PaneSelection, in status: StatusDocument) -> Bool {
    selection.followedRun != nil && (status.draining || !status.waiting.isEmpty)
  }
}

/// The window's selection: the job shown, how it was chosen, and the run the
/// pane followed while it ran or waited, whose mark ``QueueFollow/holdsMark(_:in:)`` holds
/// while the queue may still move on from it.
public struct PaneSelection: Equatable, Sendable {
  /// The selected job's id, or nil.
  public let id: String?
  /// How it was chosen: a hand selection pins the pane.
  public let origin: SelectionOrigin
  /// *id* when it was a followed selection of a running or waiting job (a queue follow, a
  /// drop's job, a window action's job); else nil. Each new selection sets it afresh, so
  /// it never outlives the selection it was made with.
  public let followedRun: String?
  // The synthesized memberwise initializer is internal, so every selection the app makes
  // comes through `chosen(_:origin:in:)`, which keeps `followedRun` either nil or `id`.

  /// Nothing selected yet: a followed selection, so the first job to start is followed.
  public static let none = PaneSelection(id: nil, origin: .followed, followedRun: nil)

  /// The selection of *id* by *origin*, made while *status* (nil before the first read) is
  /// the latest read: it follows *id* only when that is a followed selection of a job
  /// *status* lists as running or waiting. A hand selection, or a followed one of a
  /// finished run (a show request, a notification, a settle onto the history), follows
  /// nothing, so the run is marked opened as soon as the window shows it.
  public static func chosen(_ id: String?, origin: SelectionOrigin, in status: StatusDocument?)
    -> PaneSelection
  {
    let follows = origin == .followed && isQueued(id, in: status)
    return PaneSelection(id: id, origin: origin, followedRun: follows ? id : nil)
  }

  /// Whether *status* lists *id* as running or waiting; false for a nil id or no status.
  private static func isQueued(_ id: String?, in status: StatusDocument?) -> Bool {
    guard let id, let status else { return false }
    return status.running?.jobID == id || status.waiting.contains { $0.jobID == id }
  }
}

/// The Done list's selection, bound through these so the list can only ever select a Done
/// row. The model's selection may be the running or a waiting job, which the list does not
/// hold; SwiftUI's list may write nil back for a selection it cannot show, or as its rows
/// change, and that write must not clear the job the strip selected.
public enum DoneSelection {
  /// What the Done list shows selected: *selection* when it is one of *doneIDs*, else none.
  public static func shown(_ selection: String?, doneIDs: [String]) -> String? {
    guard let selection, doneIDs.contains(selection) else { return nil }
    return selection
  }

  /// The row a write of *written* clicked: a Done row's id; nil for anything else (a nil,
  /// an id no Done row has), which is no click. A click is a hand selection.
  public static func clicked(_ written: String?, doneIDs: [String]) -> String? {
    guard let written, doneIDs.contains(written) else { return nil }
    return written
  }
}
