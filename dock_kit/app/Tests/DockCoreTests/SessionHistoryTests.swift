import Foundation
import Testing

@testable import DockCore

// Clean launch and on-demand history restoration (`SessionHistory`): seeding prior finished
// IDs once on first status read, keeping running/waiting/new-session jobs visible, counting
// hidden rows, computing the footer toggle label, and settling selection away from hidden
// prior rows.

private let prior1 = "00000001765180000001-00000001"
private let prior2 = "00000001765180000002-00000002"
private let fresh1 = "00000001765180000003-00000003"
private let run1 = "00000001765180000004-00000004"
private let wait1 = "00000001765180000005-00000005"

private func sessionStatus(
  running: String? = nil,
  waiting: [String] = [],
  history: [String] = []
) throws -> StatusDocument {
  let runningJSON =
    running.map {
      """
      {"job_id":"\($0)","item":"/music/Run","action":"run",
       "started":"2026-01-01T00:00:00Z","progress":null,"grace_seconds":30}
      """
    } ?? "null"
  let waitingJSON = waiting.map {
    #"{"job_id":"\#($0)","item":"/music/Wait","action":"run"}"#
  }.joined(separator: ",")
  let historyJSON = history.map {
    """
    {"job_id":"\($0)","item":"/music/\($0)","action":"run","exit_code":0,
     "summary":"ok","started":"2026-01-01T00:00:00Z","ended":"2026-01-01T00:00:01Z",
     "values":{},"record":null,"record_base":null}
    """
  }.joined(separator: ",")
  let raw = """
    {
      "format": 1, "name": "example-tool", "display_name": "Example Tool",
      "help_line": "Drop.", "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": \(running != nil ? "true" : "false"),
      "waiting": [\(waitingJSON)],
      "running": \(runningJSON),
      "history": [\(historyJSON)],
      "skipped_history_lines": 0, "history_total": \(history.count), "cleared_items": [],
      "actions": [
        {"name":"run","label":"Process","confirm":null,"offer_when":null,
         "symbol":null,"tracks":null,"offered_on":["run"],"pictures":null}
      ],
      "tracks": null, "cover": null
    }
    """
  return try StatusDecode.decode(json(raw)).get()
}

@Test func seedIfNeededCapturesPriorIDsOnceAndShowsNewSessionRows() throws {
  var session = SessionHistory()
  #expect(!session.initialized)
  #expect(session.priorIDs.isEmpty)
  #expect(!session.showingPrior)

  let initial = try sessionStatus(history: [prior2, prior1])
  session.seedIfNeeded(from: initial)
  #expect(session.initialized)
  #expect(session.priorIDs == [prior1, prior2])

  let initialRows = Rows.rows(initial)
  #expect(session.visibleRows(initialRows).isEmpty)
  #expect(session.hiddenCount(in: initialRows) == 2)
  #expect(session.restoreLabel(in: initialRows) == "Restore history (2)")

  // Subsequent status with running, waiting, and a newly finished job: seedIfNeeded is a no-op.
  let later = try sessionStatus(
    running: run1, waiting: [wait1], history: [fresh1, prior2, prior1])
  session.seedIfNeeded(from: later)
  #expect(session.priorIDs == [prior1, prior2])

  let laterRows = Rows.rows(later)
  #expect(session.visibleRows(laterRows).map(\.id) == [run1, wait1, fresh1])
  #expect(session.hiddenCount(in: laterRows) == 2)
  #expect(session.restoreLabel(in: laterRows) == "Restore history (2)")
}

@Test func showingPriorRevealsAllRowsAndUpdatesRestoreLabel() throws {
  var session = SessionHistory()
  let initial = try sessionStatus(history: [prior1])
  session.seedIfNeeded(from: initial)
  let rows = Rows.rows(initial)

  session.showingPrior = true
  #expect(session.visibleRows(rows).map(\.id) == [prior1])
  #expect(session.hiddenCount(in: rows) == 0)
  #expect(session.restoreLabel(in: rows) == "Hide old history")

  // Once all prior rows are cleared from history, the label disappears in both modes.
  let cleared = try sessionStatus(running: run1, history: [fresh1])
  let clearedRows = Rows.rows(cleared)
  #expect(session.restoreLabel(in: clearedRows) == nil)
  session.showingPrior = false
  #expect(session.restoreLabel(in: clearedRows) == nil)
}

@Test func visibleSelectionHidesPriorFinishedRowsUntilRestored() throws {
  var session = SessionHistory()
  let initial = try sessionStatus(history: [prior1])
  session.seedIfNeeded(from: initial)

  let settledOnPrior = PaneSelection.chosen(prior1, origin: .followed, in: initial)
  #expect(session.visibleSelection(settledOnPrior, in: initial) == .none)
  #expect(session.visibleSelection(.none, in: initial) == .none)

  // With a new finished row, falls back to the new finished row.
  let withFresh = try sessionStatus(history: [fresh1, prior1])
  #expect(
    session.visibleSelection(settledOnPrior, in: withFresh)
      == PaneSelection.chosen(fresh1, origin: .followed, in: withFresh))

  // With only a waiting job and hidden prior history, falls back to the waiting job.
  let withWaiting = try sessionStatus(waiting: [wait1], history: [prior1])
  #expect(
    session.visibleSelection(settledOnPrior, in: withWaiting)
      == PaneSelection.chosen(wait1, origin: .followed, in: withWaiting))

  // Running and waiting selections stay selected as-is.
  let withRunning = try sessionStatus(running: run1, waiting: [wait1], history: [prior1])
  let selectedRun = PaneSelection.chosen(run1, origin: .followed, in: withRunning)
  #expect(session.visibleSelection(selectedRun, in: withRunning) == selectedRun)
  let selectedWait = PaneSelection.chosen(wait1, origin: .followed, in: withRunning)
  #expect(session.visibleSelection(selectedWait, in: withRunning) == selectedWait)

  // When showingPrior is true, prior finished selections stay selected.
  session.showingPrior = true
  #expect(session.visibleSelection(settledOnPrior, in: initial) == settledOnPrior)
}
