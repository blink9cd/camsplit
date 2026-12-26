import Foundation

/// The argv of each command the app runs, built and never run here. Every command is the
/// baked interpreter and entry, then named options; the live layer runs it directly, never
/// through a shell, so an item's name reaches the tool as one argv part, whatever it holds.
public enum Commands {
  /// The bound, in seconds, on `status`, `stop`, `remove`, and `forget`. `enqueue-and-drain` has
  /// none: its drainer is bounded by each action's own timeout.
  public static let boundSeconds: Double = 30
  /// The kit's default stop grace, in seconds, assumed when the status names none.
  public static let defaultGraceSeconds: Double = 30

  /// The bound on `stop`: the tool's stop waits the action's whole grace before it kills,
  /// so the bound is that grace plus ``boundSeconds``. A grace that is missing, or not a
  /// positive finite number, counts as ``defaultGraceSeconds``.
  public static func stopBound(graceSeconds: Double?) -> Double {
    let usable = graceSeconds.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
    return (usable ?? defaultGraceSeconds) + boundSeconds
  }

  /// Queues *items* for *action* and drains the queue: what a drop runs. A URL that is not
  /// a file URL is never passed. When *file* is given (for a `pick_file` action), appends
  /// `--file <file>` after `--items`.
  public static func enqueue(
    _ settings: AppSettings, action: String, items: [URL], file: String? = nil
  ) -> [String] {
    let paths = items.filter(\.isFileURL).map(itemPath)
    let fileArgs = file.map { ["--file", $0] } ?? []
    return base(settings) + [modeOption, enqueueMode, "--action", action, "--items"] + paths
      + fileArgs
  }

  /// Queues a global *action* (no items) and drains the queue.
  public static func enqueueGlobal(_ settings: AppSettings, action: String) -> [String] {
    base(settings) + [modeOption, enqueueMode, "--action", action]
  }

  /// The status document, with *rows* history rows.
  public static func status(_ settings: AppSettings, rows: Int) -> [String] {
    base(settings) + ["--mode", "status", "--format", "json", "--rows", String(rows)]
  }

  /// Stops the running job *jobID*.
  public static func stop(_ settings: AppSettings, jobID: String) -> [String] {
    base(settings) + ["--mode", "stop", "--job", jobID]
  }

  /// Removes the waiting job *jobID*.
  public static func remove(_ settings: AppSettings, jobID: String) -> [String] {
    base(settings) + ["--mode", "remove", "--job", jobID]
  }

  /// Removes the finished runs *jobIDs* from the history, one `--job` each: what Clear
  /// Checked and the age-out run. The kit ignores an id its history does not hold.
  public static func forget(_ jobIDs: [String], settings: AppSettings) -> [String] {
    base(settings) + ["--mode", "forget"] + jobIDs.flatMap { ["--job", $0] }
  }

  /// Whether *argv* is an enqueue-and-drain, whose exit 1 is reported through the history
  /// and each item's notification rather than the status line.
  public static func reportsFailuresElsewhere(_ argv: [String]) -> Bool {
    guard let index = argv.firstIndex(of: modeOption), index + 1 < argv.count else {
      return false
    }
    return argv[index + 1] == enqueueMode
  }

  /// The option naming the mode, which comes before any item.
  static let modeOption = "--mode"
  /// The mode a drop runs.
  static let enqueueMode = "enqueue-and-drain"

  /// The interpreter and the entry: the start of every command.
  static func base(_ settings: AppSettings, runtime: ResolvedRuntime? = nil) -> [String] {
    guard
      let interpreter = runtime?.interpreter ?? settings.interpreter,
      let entry = runtime?.entry ?? settings.entry
    else { return [] }
    return [interpreter, entry]
  }

  /// A file URL's path, decoded, without the trailing slash a folder's URL carries.
  static func itemPath(_ url: URL) -> String {
    let path = url.path(percentEncoded: false)
    return path.count > 1 && path.hasSuffix("/") ? String(path.dropLast()) : path
  }
}
