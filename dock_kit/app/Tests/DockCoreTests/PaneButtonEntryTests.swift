import Foundation
import Testing

@testable import DockCore

// Grouped item-action pane entries (`PaneButtonGroup`, `PaneButtonEntry`, and
// `RunDetail.buttonEntries`): first-seen group ordering, symbol fallback, pictured and
// global exclusion, group enabled state, and stable IDs.

private let job1 = "00000001765180000001-00000001"

private func groupedStatus(
  withAgain: Bool = true,
  historyValues: [String: String] = ["undo_tags": "2"]
) throws -> StatusDocument {
  let againJSON = withAgain ? #""Run again""# : "null"
  let valuesJSON = historyValues.map { #""\#($0.key)":"\#($0.value)""# }.joined(separator: ",")
  let raw = """
    {
      "format": 1, "name": "example-tool", "display_name": "Example Tool",
      "help_line": "Drop.", "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": false, "waiting": [], "running": null,
      "history": [
        {"job_id":"\(job1)","item":"/music/Paper Lanterns","action":"run",
         "exit_code":0,"summary":"ok","started":"2026-01-01T00:00:00Z",
         "ended":"2026-01-01T00:00:01Z","values":{\(valuesJSON)},
         "record":".example/run-1/manifest.json","record_base":null}
      ],
      "skipped_history_lines": 0, "history_total": 1, "cleared_items": [],
      "actions": [
        {"name":"run","label":"Process","confirm":null,"offer_when":null,
         "symbol":"play","tracks":null,"offered_on":["run"],
         "pictures":[{"label":"Pick cover","files":["cover.jpg"],"action":"pick-cover"}],
         "again_label":\(againJSON)},
        {"name":"pick-cover","label":"Pick cover","confirm":null,"offer_when":null,
         "symbol":"photo","tracks":null,"offered_on":["run"],"pictures":null,
         "group":"More","group_symbol":"sparkles"},
        {"name":"scan","label":"Scan album","confirm":null,"offer_when":null,
         "symbol":"magnifyingglass","tracks":null,"offered_on":["run"],"pictures":null,
         "group":"More"},
        {"name":"undo-tags","label":"Undo tags","confirm":null,"offer_when":null,
         "symbol":"arrow.uturn.backward","tracks":null,"offered_on":["run"],"pictures":null},
        {"name":"find-cover","label":"Search for cover","confirm":null,"offer_when":null,
         "symbol":"photo.badge.magnifyingglass","tracks":null,"offered_on":["run"],
         "pictures":null,"group":"More","group_symbol":"ellipsis.circle"},
        {"name":"undo-track","label":"Undo track tags","confirm":null,
         "offer_when":{"field":"undo_tags","above":0,"reason":"No tag backups","because":[]},
         "symbol":"music.note","tracks":null,"offered_on":["run"],"pictures":null,
         "group":"More","group_symbol":"folder"},
        {"name":"sweep","label":"Sweep","confirm":null,"offer_when":null,
         "symbol":"sparkles","tracks":null,"offered_on":[],"pictures":null,"scope":"global",
         "group":"Library","group_symbol":"books.vertical"}
      ],
      "tracks": null, "cover": null
    }
    """
  return try StatusDecode.decode(json(raw)).get()
}

@Test func buttonEntriesGroupItemActionsAtFirstSeenSlotAndKeepFlatButtonsUnchanged() throws {
  let status = try groupedStatus(withAgain: true)
  let detail = try #require(RunDetails.detail(jobID: job1, in: status))

  // Flat `buttons` stays unchanged: reveal, again, non-pictured non-global item actions, stop, remove.
  #expect(
    detail.buttons.map(\.title) == [
      "Show in Finder", "Run again", "Scan album", "Undo tags", "Search for cover",
      "Undo track tags", "Stop", "Remove",
    ])

  let entries = detail.buttonEntries
  #expect(
    entries.map(\.id) == [
      "button:reveal",
      "button:action:run",
      "menu:More",
      "button:action:undo-tags",
    ])

  guard case .menu(let more) = entries[2] else {
    Issue.record("Expected entries[2] to be the More menu")
    return
  }
  #expect(more.label == "More")
  // First non-nil groupSymbol among non-pictured actions in "More" ("pick-cover" is pictured).
  #expect(more.symbol == "ellipsis.circle")
  #expect(more.buttons.map(\.title) == ["Scan album", "Search for cover", "Undo track tags"])
  #expect(more.isEnabled)
}

@Test func paneButtonGroupIsDisabledOnlyWhenAllChildrenAreDisabled() throws {
  let status = try groupedStatus(withAgain: false, historyValues: ["undo_tags": "0"])
  let detail = try #require(RunDetails.detail(jobID: job1, in: status))
  guard case .menu(let partial) = detail.buttonEntries[1] else {
    Issue.record("Expected entries[1] to be the More menu when againButton is absent")
    return
  }
  // Scan album and Search for cover are enabled while Undo track tags is disabled.
  #expect(partial.buttons.map(\.isEnabled) == [true, true, false])
  #expect(partial.isEnabled)

  // A group where every button is disabled reports `isEnabled == false`.
  let disabledButton = PaneButton(
    intent: .reveal, title: "Disabled", symbol: "circle", disabledReason: "Not available")
  let allDisabled = PaneButtonGroup(label: "More", symbol: nil, buttons: [disabledButton])
  #expect(!allDisabled.isEnabled)
}

@Test func paneButtonEntryIDCoversAllIntentShapes() {
  let globalAction = ActionInfo(
    name: "sweep", label: "Sweep", confirm: nil, offerWhen: nil, scope: .global)
  let globalButton = PaneButton(
    intent: .perform(.globalAction(globalAction)), title: "Sweep", symbol: "sparkles",
    disabledReason: nil)
  #expect(PaneButtonEntry.button(globalButton).id == "button:action:sweep")
}

@Test func buttonEntriesIncludeStopOnlyWhenRunningAndRemoveOnlyWhenWaiting() throws {
  let runningJob = "00000001765180000002-00000002"
  let waitingJob = "00000001765180000003-00000003"
  let raw = """
    {
      "format": 1, "name": "example-tool", "display_name": "Example Tool",
      "help_line": "Drop.", "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": true,
      "waiting": [{"job_id":"\(waitingJob)","item":"/music/Wait","action":"run"}],
      "running": {"job_id":"\(runningJob)","item":"/music/Run","action":"run",
        "started":"2026-01-01T00:00:00Z","progress":null,"grace_seconds":30},
      "history": [],
      "skipped_history_lines": 0, "history_total": 0, "cleared_items": [],
      "actions": [
        {"name":"run","label":"Process","confirm":null,"offer_when":null,
         "symbol":"play","tracks":null,"offered_on":["run"],"pictures":null},
        {"name":"undo","label":"Undo","confirm":null,"offer_when":null,
         "symbol":"arrow.uturn.backward","tracks":null,"offered_on":["run"],"pictures":null}
      ],
      "tracks": null, "cover": null
    }
    """
  let status = try StatusDecode.decode(json(raw)).get()
  let runningDetail = try #require(RunDetails.detail(jobID: runningJob, in: status))
  #expect(
    runningDetail.buttonEntries.map(\.id) == [
      "button:reveal", "button:action:undo", "button:stop",
    ])
  let waitingDetail = try #require(RunDetails.detail(jobID: waitingJob, in: status))
  #expect(
    waitingDetail.buttonEntries.map(\.id) == [
      "button:reveal", "button:action:undo", "button:remove",
    ])
}

@Test func paneButtonGroupSectionsGroupBySubgroupWithUnlabeledFirst() throws {
  let raw = """
    {"format":1,"name":"example-tool","display_name":"Example Tool","help_line":"Drop.",
     "state_dir":"/state","history_file":"/state/history.jsonl",
     "notifications_file":"/state/app-notifications.json",
     "draining":false,"waiting":[],"running":null,
     "history":[{"job_id":"\(job1)","item":"/music/Album","action":"run","exit_code":0,
       "summary":"ok","started":"2026-01-01T00:00:00Z","ended":"2026-01-01T00:00:01Z",
       "values":{},"record":".ex/r.json","record_base":null}],
     "skipped_history_lines":0,"history_total":1,"cleared_items":[],
     "actions":[
       {"name":"run","label":"Process","confirm":null,"offer_when":null,
        "symbol":"play","tracks":null,"offered_on":["run"],"pictures":null},
       {"name":"a1","label":"First tags","confirm":null,"offer_when":null,
        "symbol":"tag","tracks":null,"offered_on":["run"],"pictures":null,
        "group":"More","subgroup":"Tags"},
       {"name":"a2","label":"Plain","confirm":null,"offer_when":null,
        "symbol":"sparkles","tracks":null,"offered_on":["run"],"pictures":null,"group":"More"},
       {"name":"a3","label":"First cover","confirm":null,"offer_when":null,
        "symbol":"photo","tracks":null,"offered_on":["run"],"pictures":null,
        "group":"More","subgroup":"Cover"},
       {"name":"a4","label":"Second tags","confirm":null,"offer_when":null,
        "symbol":"tag","tracks":null,"offered_on":["run"],"pictures":null,
        "group":"More","subgroup":"Tags"}
     ],"tracks":null,"cover":null}
    """
  let status = try StatusDecode.decode(json(raw)).get()
  let detail = try #require(RunDetails.detail(jobID: job1, in: status))
  guard case .menu(let more) = detail.buttonEntries[1] else {
    Issue.record("Expected entries[1] to be the More menu")
    return
  }
  let sections = more.sections
  #expect(sections.map(\.title) == [nil, "Tags", "Cover"])
  #expect(sections.map(\.id) == ["section:", "section:Tags", "section:Cover"])
  #expect(sections[0].buttons.map(\.title) == ["Plain"])
  #expect(sections[1].buttons.map(\.title) == ["First tags", "Second tags"])
  #expect(sections[2].buttons.map(\.title) == ["First cover"])

  // All-labeled group omits the unlabeled section; non-action buttons stay unlabeled.
  let onlyLabeled = PaneButtonGroup(
    label: "Labeled", symbol: nil, buttons: sections[1].buttons)
  #expect(onlyLabeled.sections.map(\.title) == ["Tags"])

  let revealOnly = PaneButtonGroup(
    label: "Other", symbol: nil,
    buttons: [PaneButton(intent: .reveal, title: "Show", symbol: "folder", disabledReason: nil)])
  #expect(revealOnly.sections.map(\.title) == [nil])
}
