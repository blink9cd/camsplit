import Foundation

// The seams between a tray's tested core and the real host. The live layer implements each
// over a process or the run loop; the tests implement each with a fake.

/// A handle to scheduled or running work; canceling it stops the work.
@MainActor
public protocol Cancellable: AnyObject {
  /// Stop the work. Canceling twice is harmless.
  func cancel()
}

/// The time, and timers on it. Named apart from the standard library's `Clock` protocol so
/// a file importing both reads unambiguously.
@MainActor
public protocol MenubarClock: AnyObject {
  /// Seconds on a monotonic clock that stops while the Mac sleeps: only differences between
  /// readings mean anything, and each difference is time awake.
  var now: Double { get }
  /// Run `body` every `seconds` until canceled, first after one period.
  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  /// Run `body` once, `seconds` from now, unless canceled first.
  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable
}

/// One program to run: its path, its arguments, and how long it may take.
public struct Command: Sendable, Equatable {
  /// Default wait after `SIGTERM` before escalating to `SIGKILL`, in seconds.
  public static let defaultTermGraceSeconds: Double = 2.0

  /// The program's absolute path.
  public let executable: String
  /// Its arguments, without the program itself.
  public let arguments: [String]
  /// How long it may run before it is stopped and counted as timed out.
  public let timeoutSeconds: Double
  /// How long to wait after `SIGTERM` before escalating to `SIGKILL`.
  public let termGraceSeconds: Double

  /// A command running `executable` with `arguments`, stopped after `timeoutSeconds`.
  public init(
    executable: String,
    arguments: [String],
    timeoutSeconds: Double,
    termGraceSeconds: Double = Self.defaultTermGraceSeconds
  ) {
    self.executable = executable
    self.arguments = arguments
    self.timeoutSeconds = timeoutSeconds
    self.termGraceSeconds = termGraceSeconds
  }
}

/// How a command ended.
public enum CommandOutcome: Sendable, Equatable {
  /// It exited with `code`, having written `output` to standard output and, as its last
  /// non-empty line on standard error, `errorTail` (empty when it wrote none).
  case exited(code: Int32, output: Data, errorTail: String)
  /// It ran past its timeout and was stopped.
  case timedOut
  /// It never started, for the reason given.
  case couldNotStart(String)
}

extension CommandOutcome {
  /// The most characters of standard error's last line an outcome keeps.
  public static let errorTailLimit = 200

  /// The last non-empty line of `error` (a command's standard error), trimmed and cut to
  /// `errorTailLimit` characters; empty when there is none. Bytes that are not UTF-8 are
  /// replaced, so a binary tail still gives a line.
  public static func errorTail(from error: Data) -> String {
    // A lossy decode is wanted here: the failable one would drop a tail with one bad byte.
    // swiftlint:disable:next optional_data_string_conversion
    let text = String(decoding: error, as: UTF8.self)
    let lines = text.split(whereSeparator: \.isNewline)
      .map { $0.trimmingCharacters(in: .whitespaces) }
    guard let last = lines.last(where: { !$0.isEmpty }) else { return "" }
    return String(last.prefix(errorTailLimit))
  }
}

/// Runs commands off the main thread and reports each outcome on it.
@MainActor
public protocol CommandRunner: AnyObject {
  /// Run `command`, then call `done` once on the main actor with how it ended.
  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void)
}
