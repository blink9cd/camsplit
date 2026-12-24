import Foundation
import Testing

@testable import DockCore

// Global actions (`scope: "global"`): decoding, argv, row/strip/announcement titles,
// pane buttons, and pending-job follow.

private func statusWithGlobal(
  runningGlobal: Bool = false, waitingGlobal: Bool = false, historyGlobal: Bool = true
) throws -> StatusDocument {
  let runningJSON =
    runningGlobal
    ? """
    {"job_id":"00000001765180000002-00000002","item":"","action":"sweep",
     "started":"2026-01-01T00:00:02Z","progress":"item 1 of 3",
     "progress_values":{"done":"1","total":"3"},"grace_seconds":30}
    """ : "null"
  let waitingJSON =
    waitingGlobal
    ? #"[{"job_id":"00000001765180000003-00000003","item":"","action":"doctor"}]"# : "[]"
  let historyJSON =
    historyGlobal
    ? """
    [{"job_id":"00000001765180000001-00000001","item":"","action":"sweep",
      "exit_code":0,"summary":"4 swept","started":"2026-01-01T00:00:00Z",
      "ended":"2026-01-01T00:00:01Z","values":{"swept":"4"},
      "record":null,"record_base":null}]
    """ : "[]"
  let json = """
    {
      "format": 1,
      "name": "example-tool",
      "display_name": "Example Tool",
      "help_line": "Drop an album.",
      "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": \(runningGlobal ? "true" : "false"),
      "waiting": \(waitingJSON),
      "running": \(runningJSON),
      "history": \(historyJSON),
      "skipped_history_lines": 0,
      "history_total": \(historyGlobal ? 1 : 0),
      "cleared_items": [],
      "actions": [
        {"name":"run","label":"Process","confirm":null,"offer_when":null,
         "symbol":null,"tracks":null,"offered_on":["run"],"pictures":null},
        {"name":"undo","label":"Undo","confirm":"Undo {item_name}?","offer_when":null,
         "symbol":"arrow.uturn.backward","tracks":null,"offered_on":["run"],"pictures":null},
        {"name":"sweep","label":"Sweep library","confirm":"Sweep now?","offer_when":null,
         "symbol":"sparkles","tracks":null,"offered_on":[],"pictures":null,"scope":"global"},
        {"name":"doctor","label":"Doctor","confirm":null,"offer_when":null,
         "symbol":"stethoscope","tracks":null,"offered_on":[],"pictures":null,"scope":"global"}
      ],
      "tracks": null,
      "cover": null
    }
    """
  return try StatusDecode.decode(Data(json.utf8)).get()
}

@Test func globalActionsDecodeAndBuildGlobalArgv() throws {
  let status = try statusWithGlobal()
  #expect(status.globalActions.map(\.name) == ["sweep", "doctor"])
  #expect(!status.actions[0].isGlobal)
  #expect(status.actions[2].isGlobal)

  let settings = try settingsFixture()
  let argv = Commands.enqueueGlobal(settings, action: "sweep")
  #expect(
    argv == [
      "/opt/example/bin/python3", "/opt/example/tool/example_entry.py",
      "--mode", "enqueue-and-drain", "--action", "sweep",
    ])
  #expect(Commands.reportsFailuresElsewhere(argv))

  let intent = Intent.globalAction(status.globalActions[0])
  #expect(intent.argv(settings) == argv)
  #expect(intent.title == "Sweep library")
  #expect(intent.queuedItem == "")
  #expect(intent.timeoutSeconds == nil)
}

@Test func globalJobsUseActionLabelForRowStripAndAnnouncementTitles() throws {
  let status = try statusWithGlobal(runningGlobal: true, waitingGlobal: true, historyGlobal: true)
  let rows = Rows.rows(status)
  #expect(rows[0].title == "Sweep library")
  #expect(rows[1].title == "Doctor")
  #expect(rows[2].title == "Sweep library")

  let strip = Strip.make(status)
  #expect(strip.running?.title == "Sweep library")
  #expect(strip.waiting.first?.title == "Doctor")

  let note = try #require(
    Announcement.make(jobID: "00000001765180000001-00000001", status: status))
  #expect(note.title == "Sweep library")
  #expect(note.actions.isEmpty)
}

@Test func paneButtonsExcludeGlobalActionsAndDisableRevealOnGlobalRow() throws {
  let status = try statusWithGlobal()
  let detail = try #require(
    RunDetails.detail(jobID: "00000001765180000001-00000001", in: status))
  let titles = detail.buttons.map(\.title)
  #expect(titles == ["Show in Finder", "Undo", "Stop", "Remove"])
  #expect(detail.buttons[0].disabledReason == PaneReason.noItemToReveal)
  #expect(!detail.buttons[0].isEnabled)
  #expect(!detail.hasNewerJob)
  #expect(detail.buttons[1].disabledReason == "Only on a Process run")
  #expect(detail.confirmation(for: .globalAction(status.globalActions[0])) == "Sweep now?")
  #expect(RecordPath.resolve(item: "", record: "run/manifest.json", base: nil) == nil)
  #expect(
    RecordPath.resolve(item: "", record: "run/manifest.json", base: "/work")
      == "/work/run/manifest.json")
}

@Test func pendingJobFindsNewlyQueuedGlobalJob() throws {
  let before = try statusWithGlobal(runningGlobal: false, historyGlobal: true)
  let after = try statusWithGlobal(runningGlobal: true, historyGlobal: true)
  let pending = PendingJob(item: "", listed: Rows.rows(before), followsQueued: true)
  #expect(pending.resolve(in: after) == .select("00000001765180000002-00000002"))
}
