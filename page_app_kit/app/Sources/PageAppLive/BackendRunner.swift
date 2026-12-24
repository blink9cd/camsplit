// The seam between the bridge and the process runner, and how a run's end becomes the facts
// the core shapes a reply from.
//
// Excluded from coverage as a real-host seam: it forwards to menubar_kit's
// ProcessCommandRunner. PageAppLiveTests runs real /bin/sh backends through it.
import Foundation
import MenubarKitCore
import MenubarKitViews
import PageAppCore

/// One started run: stop it, and read whether a stop ended it.
@MainActor
public protocol RunHandle: AnyObject {
  /// Whether `cancel()` ended the run; already true when its report arrives.
  var isCanceled: Bool { get }
  /// Kill the run's process group. Harmless twice, and after the run ended.
  func cancel()
}

/// Starts backend runs and reports each once, on the main actor.
@MainActor
public protocol BackendRunner: AnyObject {
  /// Start `command`; `done` gets how it ended.
  func start(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) -> any RunHandle
}

extension CommandHandle: RunHandle {}

/// The real runner: `posix_spawn` with no shell, each run in a process group of its own.
@MainActor
public final class LiveBackendRunner: BackendRunner {
  private let runner = ProcessCommandRunner()

  /// A runner over real processes.
  public init() {}

  public func start(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) -> any RunHandle {
    runner.start(command, done: done)
  }
}

/// The status a run that never started is reported with; no process exits with it.
let notStartedStatus: Int32 = -1

/// The facts ``shapeReply(id:outcome:)`` needs from a run's `outcome`, its handle's
/// `canceled` flag, and its action's time limit. A run that never started reports its reason
/// as the stderr tail, so the page sees it as a `backend` error.
func outcomeFacts(
  _ outcome: CommandOutcome, canceled: Bool, timeoutSeconds: Double
) -> OutcomeFacts {
  switch outcome {
  case .exited(let code, let output, let errorTail):
    OutcomeFacts(
      exit: code, stdout: output, stderrTail: errorTail, timedOut: false, canceled: canceled,
      timeoutSeconds: timeoutSeconds, outputCap: ProcessCommandRunner.maxOutputBytes)
  case .timedOut:
    OutcomeFacts(
      exit: notStartedStatus, stdout: Data(), stderrTail: "", timedOut: true,
      canceled: canceled, timeoutSeconds: timeoutSeconds)
  case .couldNotStart(let reason):
    OutcomeFacts(
      exit: notStartedStatus, stdout: Data(), stderrTail: reason, timedOut: false,
      canceled: canceled, timeoutSeconds: timeoutSeconds)
  }
}
