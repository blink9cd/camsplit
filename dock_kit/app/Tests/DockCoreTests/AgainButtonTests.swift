import Foundation
import Testing

@testable import DockCore

// The button that runs a finished item again, as dropping it does, for a manifest whose run
// action names one.

private let job9 = "00000001765180000009-00000009"
private let job8 = "00000001765180000008-00000008"
private let job7 = "00000001765180000007-00000007"
private let job6 = "00000001765180000006-00000006"
private let label = "Process again"

/// The fixture *name* with *edit* applied, its run action naming ``label``.
private func again(
  _ name: String = "status-history.json", _ edit: (String) -> String = { $0 }
) throws -> StatusDocument {
  let text = edit(try fixtureText(name))
  let run = try #require(text.range(of: #""name": "run","#))
  let opted = text.replacingCharacters(
    in: run, with: #""name": "run", "again_label": "\#(label)","#)
  return try StatusDecode.decode(json(opted)).get()
}

/// The again button of *jobID* in *status*.
private func button(_ jobID: String, in status: StatusDocument) throws -> PaneButton {
  let detail = try #require(RunDetails.detail(jobID: jobID, in: status))
  return try #require(detail.buttons.first { $0.title == label })
}

@Test func theNewestFinishedRunCanRunAgainAsADropDoes() throws {
  let status = try again()
  let detail = try #require(RunDetails.detail(jobID: job9, in: status))
  #expect(detail.buttons.map(\.title).prefix(3) == ["Show in Finder", label, "Undo"])
  let shown = try button(job9, in: status)
  #expect(shown.isEnabled && shown.symbol == "arrow.clockwise")
  #expect(shown.intent == .perform(.action(status.actions[0], item: detail.item)))
}

@Test func anUndoAndARunThatChangedNothingCanRunAgain() throws {
  let status = try again()
  // Job 8 is an undo, and job 6 a run that left no record.
  for job in [job8, job6] { #expect(try button(job, in: status).isEnabled, "\(job)") }
}

@Test func anOlderRunCannotRunAgain() throws {
  #expect(
    try button(job7, in: try again()).disabledReason
      == "Only on the newest run of Paper Lanterns")
}

@Test func aWaitingOrRunningJobCannotRunAgainYet() throws {
  let status = try again("status-sync.json")
  for job in ["00000001765180000020-00000020", "00000001765180000030-00000030"] {
    #expect(try button(job, in: status).disabledReason == "Available once the run finishes")
  }
}

@Test func aGlobalActionsRowCannotRunAgain() throws {
  let status = try again {
    $0.replacingOccurrences(
      of: #""job_id": "\#(job9)", "item": "/music/Paper Lanterns""#,
      with: #""job_id": "\#(job9)", "item": """#)
  }
  #expect(try button(job9, in: status).disabledReason == PaneReason.noItemToRunAgain)
}

@Test func aClearedItemsButtonsNameTheAgainButton() throws {
  let status = try again {
    $0.replacingOccurrences(
      of: #""skipped_history_lines": 1,"#,
      with: #""skipped_history_lines": 1, "cleared_items": ["/music/Paper Lanterns"],"#)
  }
  let detail = try #require(RunDetails.detail(jobID: job9, in: status))
  #expect(detail.reason(for: status.actions[1]) == "Choose Process again first")
  #expect(try button(job9, in: status).isEnabled)
}

@Test func aManifestNamingNoneHasNoSuchButton() throws {
  let status = try statusFixture("status-history.json")
  #expect(status.actions[0].againLabel == nil)
  let detail = try #require(RunDetails.detail(jobID: job9, in: status))
  #expect(!detail.buttons.contains { $0.symbol == PaneButton.againSymbol })
}
