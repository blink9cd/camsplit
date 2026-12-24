import Foundation

/// The exit codes the drainer records for a job that did not exit on its own, as its own
/// constants name them: every one is below zero, so none is a real process's exit status.
public enum KitExit {
  /// The action passed its timeout and was stopped.
  public static let timedOut = -1
  /// The action could not be started.
  public static let couldNotRun = -2
  /// The item was refused before anything ran.
  public static let refused = -3
  /// The job was stopped from the window or the command line.
  public static let stopped = -4
}

/// What the track pane says for a run that has no track list, so an empty pane always
/// says why it is empty.
public enum NoTrackList {
  /// A running job whose record is not written yet, or an action that keeps none.
  public static let running = "No track list has been recorded for this run."
  /// A clean exit with no record: the action keeps no track list.
  public static let keepsNone = "This action keeps no track list."
  /// A stopped job.
  public static let stopped = "No track list: the run was stopped before it recorded any track."
  /// A refused item.
  public static let refused = "No track list: the item was refused, so nothing ran."
  /// A job past its timeout.
  public static let timedOut = "No track list: the run timed out before it recorded any track."
  /// Any other failure.
  public static let failed =
    "No track list: the run ended before it recorded any track; its summary says why."

  /// The pane's text for a run with no record, or nil when it has one (or is waiting).
  /// *record* is the finished job's history row, nil for a job still running or waiting.
  public static func text(record: HistoryRecord?, isRunning: Bool) -> String? {
    guard let record else { return isRunning ? running : nil }
    guard record.record == nil else { return nil }
    return finishedText(exitCode: record.exitCode)
  }

  /// The text for a finished job that recorded no track list, by how it exited.
  static func finishedText(exitCode: Int) -> String {
    switch exitCode {
    case 0: return keepsNone
    case KitExit.stopped: return stopped
    case KitExit.refused: return refused
    case KitExit.timedOut: return timedOut
    default: return failed
    }
  }
}
