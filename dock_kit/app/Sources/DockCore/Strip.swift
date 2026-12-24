import Foundation

/// The strip above the Done list, under its `Now` heading: the running job, then the
/// waiting line. The window gives it one fixed height whatever it holds, so the Done list
/// under it never shifts as jobs start, finish, or are removed.
public struct Strip: Equatable, Sendable {
  /// The running job's line.
  public struct Running: Equatable, Sendable {
    /// The job id, selected when the line is clicked.
    public let id: String
    /// The item's folder name.
    public let title: String
    /// The progress, after the action's label when the action is not the default run.
    public let line: String
    /// How far it has come, for the bar under its line; nil when its progress values give
    /// no count (``Progress/read(_:)``).
    public let progress: Progress?
  }

  /// One waiting job, as the waiting line's list shows it.
  public struct Waiting: Equatable, Sendable, Identifiable {
    /// The job id.
    public let id: String
    /// The item's folder name.
    public let title: String
    /// The action's label, or its name when the manifest no longer lists it.
    public let label: String
  }

  /// A count of work done out of a total, read from the progress pattern's groups.
  public struct Progress: Equatable, Sendable {
    /// The most digits a count may have: well past any track count, and short enough that
    /// no count overflows an `Int`.
    static let maxDigits = 9

    public let done: Int
    public let total: Int

    /// The share done, 0 through 1, for a progress bar.
    public var fraction: Double { Double(done) / Double(total) }

    /// The group holding the count done.
    public static let doneGroup = "done"
    /// The group holding the total.
    public static let totalGroup = "total"

    /// The progress pattern's groups named ``doneGroup`` and ``totalGroup`` in *values*,
    /// each plain ASCII digits, with the total above zero and the done no more than it;
    /// else nil. The kit names no tool, so these two group names are the one convention a
    /// progress pattern follows to draw the strip's bar; the rendered text is never read.
    public static func read(_ values: [String: String]?) -> Progress? {
      guard let done = values?[doneGroup].flatMap(count),
        let total = values?[totalGroup].flatMap(count), total > 0, done <= total
      else { return nil }
      return Progress(done: done, total: total)
    }

    /// *text* as a count: one to ``maxDigits`` ASCII digits, checked byte by byte, since
    /// `Int(_:)` would also take a sign and Unicode's other digits are no count here.
    static func count(_ text: String) -> Int? {
      guard (1...maxDigits).contains(text.utf8.count),
        text.utf8.allSatisfy({ (UInt8(ascii: "0")...UInt8(ascii: "9")).contains($0) })
      else { return nil }
      return Int(text)
    }
  }

  /// The strip's heading, styled as the Done list's.
  public static let heading = "Now"
  /// What the strip says with nothing running.
  public static let idleText = "Nothing running"

  /// The running job, or nil.
  public let running: Running?
  /// The waiting jobs, in queue order.
  public let waiting: [Waiting]

  /// The running job's line, or ``idleText``.
  public var runningText: String { running?.line ?? Self.idleText }

  /// `1 waiting: <first>`, `3 waiting: <first> and 2 more`, naming the first waiting job's
  /// item; nil when nothing waits.
  public var waitingText: String? {
    guard let first = waiting.first else { return nil }
    let rest = waiting.count - 1
    let more = rest == 0 ? "" : " and \(rest) more"
    return "\(waiting.count) waiting: \(first.title)\(more)"
  }

  /// The strip for *status*; with no status read yet, an idle one.
  public static func make(_ status: StatusDocument?) -> Strip {
    guard let status else { return Strip(running: nil, waiting: []) }
    let running = status.running.map {
      Running(
        id: $0.jobID,
        title: Rows.title(ofItem: $0.item, action: $0.action, in: status.actions),
        line: line(of: $0, in: status.actions),
        progress: Progress.read($0.progressValues))
    }
    let waiting = status.waiting.map {
      Waiting(
        id: $0.jobID,
        title: Rows.title(ofItem: $0.item, action: $0.action, in: status.actions),
        label: RunDetails.label(ofAction: $0.action, in: status.actions))
    }
    return Strip(running: running, waiting: waiting)
  }

  /// The running job's progress, or `running` before its first progress line, named by
  /// its action (``Rows/named(_:action:in:)``): `Sync timing: track 2 of 6`.
  static func line(of job: RunningJob, in actions: [ActionInfo]) -> String {
    Rows.named(job.progress ?? Rows.runningText, action: job.action, in: actions)
  }
}
