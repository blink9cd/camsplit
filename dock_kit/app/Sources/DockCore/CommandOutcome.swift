import Foundation

/// How a command the live layer ran came out. The runner reports it; this layer words it.
public enum CommandOutcome: Equatable, Sendable {
  /// The command exited: its code, its standard output, and its standard error's last line.
  case exited(code: Int32, output: Data, errorTail: String)
  /// The command passed its bound and was stopped.
  case timedOut
  /// The command could not be started, with the reason.
  case couldNotStart(String)

  /// The exit code that means each item's failure is already recorded and notified, when
  /// the command reports its failures through the history.
  static let itemsFailedExit: Int32 = 1

  /// The window's status line after running *what* (a verb or a button's label), or nil
  /// for a clean exit, and nil for exit 1 when *failuresReported*: that exit means each
  /// item's failure is already in the history and its notification, so the line would only
  /// repeat it. The default keeps the line for every failure.
  public func statusLine(doing what: String, failuresReported: Bool = false) -> String? {
    switch self {
    case .exited(let code, _, let tail):
      guard code != 0, !(failuresReported && code == Self.itemsFailedExit) else { return nil }
      let head = "\(what) failed (exit \(code))"
      return tail.isEmpty ? head : "\(head): \(tail)"
    case .timedOut:
      return "\(what) did not finish in time"
    case .couldNotStart(let reason):
      return "\(what) could not start: \(reason)"
    }
  }

  /// Whether the command exited 0, which clears the status line: whatever it said before
  /// no longer holds.
  public var clearsStatusLine: Bool {
    if case .exited(code: 0, _, _) = self { return true }
    return false
  }

  /// The last line of *data* holding text, trimmed: a refusal's reason is its last line.
  /// A line that is not UTF-8 is passed over, so one garbled line cannot hide the reason.
  public static func errorTail(from data: Data) -> String {
    let lines = data.split(separator: UInt8(ascii: "\n")).compactMap {
      String(bytes: $0, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return lines.last { !$0.isEmpty } ?? ""
  }
}

/// What the window's status line holds once a command the window ran ends.
public enum StatusLineRule {
  /// The command's own line when it has one; else nil when it exited 0 and nothing else
  /// wrote the line while it ran (*lineNow* still equals *lineAtStart*); else *lineNow*.
  /// Another writer, the hand-off's announcement or the notifier, may report a problem
  /// while a drain runs, and a drain that ends quietly must not wipe that report.
  public static func after(
    _ outcome: CommandOutcome, doing what: String, failuresReported: Bool,
    lineAtStart: String?, lineNow: String?
  ) -> String? {
    if let own = outcome.statusLine(doing: what, failuresReported: failuresReported) {
      return own
    }
    if outcome.clearsStatusLine && lineNow == lineAtStart { return nil }
    return lineNow
  }

  /// The status line once a command the app ran by itself (the age-out) ends: its own
  /// failure when it has one, else *lineNow* untouched. A clean exit never clears it, since
  /// the owner did not start the command and may not have read the line yet.
  public static func afterBackground(
    _ outcome: CommandOutcome, doing what: String, lineNow: String?
  ) -> String? {
    outcome.statusLine(doing: what) ?? lineNow
  }
}

/// The app's own launch options, read from its argv.
public enum LaunchOptions {
  /// Names a settings file for a debug run from the build folder, which has no bundle and
  /// so no bundled settings. An installed app, and any release build, never reads it
  /// (``settingsSource(arguments:bundled:)``, which only a debug build asks).
  public static let settingsOption = "--settings"

  /// The value after `--settings`, or nil when the option, or its value, is absent.
  public static func settingsPath(_ arguments: [String]) -> String? {
    guard let index = arguments.firstIndex(of: settingsOption), index + 1 < arguments.count
    else { return nil }
    return arguments[index + 1]
  }

  /// The settings file a debug build reads: *bundled*, the bundle's own `dock-app.json`,
  /// whenever there is one, else the file `--settings` names in *arguments*, else nil. The
  /// settings name the interpreter and entry the app runs, so
  /// `open -a <app> --args --settings <file>` must never replace the bundled file. A
  /// release build never asks this: it reads only its bundled file, and only behind its
  /// own signature (``SettingsTrust/choose(isRelease:seal:bundled:arguments:)``).
  public static func settingsSource(arguments: [String], bundled: String?) -> String? {
    bundled ?? settingsPath(arguments)
  }
}

/// What the window watches so it follows the queue without polling.
public enum WatchPaths {
  /// The state folder (a queue folder made or a file replaced in it), its `pending` and
  /// `running` folders, and the history file, which the runner appends to in place.
  public static func paths(_ status: StatusDocument) -> [String] {
    let state = status.stateDir as NSString
    return [
      status.stateDir, state.appendingPathComponent("pending"),
      state.appendingPathComponent("running"), status.historyFile,
    ]
  }
}

/// The file through which the app tells the runner whether it may post notifications: the
/// runner hands a result to the app only when it reads `{"allowed": true}`.
public enum NotificationsFile {
  /// The file's whole content.
  public static func data(allowed: Bool) -> Data {
    Data("{\"allowed\": \(allowed)}\n".utf8)
  }
}
