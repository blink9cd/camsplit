// The handle to one cancelable command run, and the flag it shares with the run's thread.
//
// Excluded from coverage with the rest of this target as a real-host seam; its behavior at
// the process boundary is proven by the MenubarKitViewsSmokeTests target.
import Foundation
import MenubarKitCore
import os

/// The handle `ProcessCommandRunner.start` returns: `cancel()` kills the run's whole process
/// group, and `isCanceled` says whether it did.
///
/// A canceled run still reports, once, as `.exited(code: 128 + SIGKILL, ...)` with what
/// output it had; `CommandOutcome` carries no cancel flag, so a caller reads cancellation
/// from this handle. The flag is set before the kill, so it already holds when `done` runs.
@MainActor
public final class CommandHandle: Cancellable {
  /// The state shared with the thread running the command.
  let flag = CancelFlag()

  /// A handle for a run not yet started.
  init() {}

  /// Whether `cancel()` ended the run. False when the run ended on its own first, even if
  /// `cancel()` came later.
  public var isCanceled: Bool { flag.isCanceled }

  /// Kill the run's process group (SIGKILL) and report it as canceled. Idempotent, and a
  /// no-op once the run has ended on its own.
  public func cancel() {
    flag.cancel()
  }
}

/// One run's cancel state, shared between the main actor and the run's thread under a lock.
///
/// It moves once out of `running`: to `canceled` when the handle cancels first, or to
/// `finished` when the run's wait ends first. Whichever lands first decides the report.
final class CancelFlag: Sendable {
  /// Where the run stands.
  private enum Stage {
    case running
    case canceled
    case finished
  }

  private let stage = OSAllocatedUnfairLock(initialState: Stage.running)

  /// Whether the run was canceled.
  var isCanceled: Bool { stage.withLock { $0 == .canceled } }

  /// Mark the run canceled, unless it already finished.
  func cancel() {
    stage.withLock { if $0 == .running { $0 = .canceled } }
  }

  /// Close the window for a cancel, and say whether one landed before it closed.
  func finish() -> Bool {
    stage.withLock { stage in
      if stage == .running { stage = .finished }
      return stage == .canceled
    }
  }
}
