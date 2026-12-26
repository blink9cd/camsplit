import Foundation
import Testing

@testable import DockCore

// The pane's fixed button row: every slot always present, in order, each with
// its symbol; a slot that does not apply is grayed with the reason its hover shows, and the
// enabled set is exactly the buttons the pane showed before the row was fixed.

private let job9 = "00000001765180000009-00000009"
private let job8 = "00000001765180000008-00000008"
private let job7 = "00000001765180000007-00000007"
private let job6 = "00000001765180000006-00000006"

/// The slot titles every history-fixture row shows: its manifest has undo and sync.
private let historyTitles = ["Show in Finder", "Undo", "Sync timing", "Stop", "Remove"]

/// *status*'s detail of *jobID*; a missing one fails the test.
private func detail(_ jobID: String, in status: StatusDocument) throws -> RunDetail {
  try #require(RunDetails.detail(jobID: jobID, in: status))
}

/// The history fixture with *edit* applied to its text before decoding.
private func history(_ edit: (String) -> String = { $0 }) throws -> StatusDocument {
  try StatusDecode.decode(json(edit(try fixtureText("status-history.json")))).get()
}

/// The history fixture naming *items* as cleared, with job 9 gone first when
/// *droppingJob9*, as Clear Checked leaves it.
private func cleared(_ items: [String], droppingJob9: Bool = false) throws -> StatusDocument {
  var text = try fixtureText("status-history.json")
  if droppingJob9 {
    let start = try #require(text.range(of: #"{"job_id": "\#(job9)""#))
    let end = try #require(text.range(of: #"{"job_id": "\#(job8)""#))
    text = text.replacingCharacters(in: start.lowerBound..<end.lowerBound, with: "")
  }
  let list = items.map { #""\#($0)""# }.joined(separator: ", ")
  text = text.replacingOccurrences(
    of: #""skipped_history_lines": 1,"#,
    with: #""skipped_history_lines": 1, "cleared_items": [\#(list)],"#)
  return try StatusDecode.decode(json(text)).get()
}

/// Each slot's reason, nil for an enabled one.
private func reasons(_ detail: RunDetail) -> [String?] {
  detail.buttons.map(\.disabledReason)
}

/// The intents of the enabled slots that run one, which must be ``RunDetail/intents`` less
/// the actions drawn under pictures (none in the history fixture).
private func enabledIntents(_ detail: RunDetail) -> [Intent] {
  detail.buttons.compactMap {
    guard $0.isEnabled, case .perform(let intent) = $0.intent else { return nil }
    return intent
  }
}

@Test func theNewestRunShowsEverySlotInOrderWithItsSymbol() throws {
  let done = try detail(job9, in: try history())
  #expect(done.buttons.map(\.title) == historyTitles)
  #expect(
    done.buttons.map(\.symbol) == [
      "folder", "arrow.uturn.backward", "circle", "stop.fill", "xmark",
    ])
  #expect(
    reasons(done) == [
      nil, nil, nil, "Nothing running to stop", "Only a waiting job can be removed",
    ])
  #expect(done.buttons[0].intent == .reveal)
  #expect(enabledIntents(done) == done.intents)
}

@Test func theDisabledSlotsStillNameWhatTheyWouldDo() throws {
  let done = try detail(job9, in: try history())
  #expect(done.buttons[3].intent == .perform(.stop(jobID: job9, graceSeconds: nil)))
  #expect(done.buttons[4].intent == .perform(.remove(jobID: job9)))
  #expect(!done.buttons[3].isEnabled)
}

@Test func anOlderRunSaysOnlyOnTheNewestFirst() throws {
  // Job 7's sync rule fails too (unsynced 0): an older run's reason comes first.
  let older = try detail(job7, in: try history())
  #expect(older.buttons.map(\.title) == historyTitles)
  let newest = "Only on the newest run of Paper Lanterns"
  #expect(Array(reasons(older)[1...2]) == [newest, newest])
  #expect(enabledIntents(older) == older.intents)
}

@Test func aFailedOfferRuleSaysItsDefaultBeforeChangedNothing() throws {
  // Job 6 is a run with no record and no unsynced value: the rule's reason comes first.
  let run = try detail(job6, in: try history())
  #expect(
    Array(reasons(run)[1...2])
      == ["This run changed nothing to act on", "Not offered for this run"])
}

@Test func aFailedOfferRuleSaysTheManifestsReason() throws {
  let status = try history {
    $0.replacingOccurrences(
      of: #""above": 0, "reason": null, "because": []}"#,
      with: #""above": 0, "reason": "No track got lyrics", "because": []}"#)
  }
  #expect(status.actions[2].offerWhen?.reason == "No track got lyrics")
  #expect(reasons(try detail(job6, in: status))[2] == "No track got lyrics")
}

@Test func aFinishedNonRunRowSaysOnlyOnARunOfTheRunLabel() throws {
  // Job 8 is an undo: no offer rule is read on it, since a rule reads a run's values, and
  // its actions name the run action's label rather than saying it changed nothing.
  let undo = try detail(job8, in: try history())
  let onlyOnARun = "Only on a Process run"
  #expect(Array(reasons(undo)[1...2]) == [onlyOnARun, onlyOnARun])
  #expect(enabledIntents(undo) == undo.intents)
}

@Test func aFinishedNonRunRowNamesTheRunLabelBeforeAClear() throws {
  let undo = try detail(job8, in: try cleared(["/music/Quiet Harbor"]))
  #expect(reasons(undo)[1] == "Only on a Process run")
}

@Test func anOlderNonRunRowSaysOnlyOnTheNewestFirst() throws {
  // Job 14 is an undo of Sample A that job 15, a sync of it, followed.
  let status = try statusFixture("status-sync.json")
  let undo = try detail("00000001765180000014-00000014", in: status)
  #expect(reasons(undo)[1] == "Only on the newest run of Sample A")
}

@Test func aRunRowWithNoRecordStillSaysItChangedNothing() throws {
  let run = try detail(job6, in: try history())
  #expect(reasons(run)[1] == "This run changed nothing to act on")
}

@Test func aClearedItemSaysDropItAgainAfterTheRule() throws {
  // Job 9 cleared: job 7 is Paper Lanterns' newest row, but the tool holds no run it shows.
  let status = try cleared(["/music/Paper Lanterns"], droppingJob9: true)
  let row = try detail(job7, in: status)
  #expect(
    Array(reasons(row)[1...2]) == ["Drop Paper Lanterns again first", "Not offered for this run"])
  #expect(enabledIntents(row) == row.intents)
}

@Test func aClearedItemWithNoRecordSaysChangedNothingFirst() throws {
  let row = try detail(job6, in: try cleared(["/music/Lantern Street"]))
  #expect(reasons(row)[1] == "This run changed nothing to act on")
}

@Test func theRunningAndWaitingRowsWaitForTheRunAndStopOrRemove() throws {
  let status = try statusFixture("status-sync.json")
  let running = try detail("00000001765180000020-00000020", in: status)
  let later = "Available once the run finishes"
  #expect(
    reasons(running) == [nil, later, later, nil, "Only a waiting job can be removed"])
  #expect(
    running.buttons.map(\.title) == ["Show in Finder", "Undo", "Sync timing", "Stop", "Remove"])
  let waiting = try detail("00000001765180000030-00000030", in: status)
  #expect(reasons(waiting) == [nil, later, later, "Nothing running to stop", nil])
}

@Test func anOlderRunningRowSaysOnlyOnTheNewestBeforeItWaits() throws {
  let text = try fixtureText("status-sync.json").replacingOccurrences(
    of: #""job_id": "00000001765180000030-00000030", "item": "/music/Sample A""#,
    with: #""job_id": "00000001765180000030-00000030", "item": "/music/Sample B""#)
  let status = try StatusDecode.decode(json(text)).get()
  #expect(status.waiting.first?.item == "/music/Sample B")
  let running = try detail("00000001765180000020-00000020", in: status)
  #expect(reasons(running)[1] == "Only on the newest run of Sample B")
}

@Test func aManifestWithOnlyRunShowsNoActionSlots() throws {
  let status = try statusFixture("status-running.json")
  let running = try detail("00000001765180000001-0b1c2d3e", in: status)
  #expect(running.buttons.map(\.title) == ["Show in Finder", "Stop", "Remove"])
}

@Test func theEnabledSlotsAreTodaysIntentsOnEveryFixture() throws {
  var statuses = try [
    "status-history.json", "status-running.json", "status-sync.json",
    "status-waiting.json", "status-empty.json",
  ].map(statusFixture)
  statuses.append(try cleared(["/music/Paper Lanterns"], droppingJob9: true))
  statuses.append(try cleared(["/music/Paper Lanterns", "/music/Lantern Street"]))
  var checked = 0
  for status in statuses {
    for row in Rows.rows(status) {
      let each = try detail(row.id, in: status)
      #expect(enabledIntents(each) == each.intents, "job \(row.id)")
      #expect(each.buttons.first?.isEnabled == true)
      checked += 1
    }
  }
  #expect(checked > 20)
}

@Test func anActionsSymbolAndReasonDecodeAndMayBeAbsent() throws {
  let actions = try statusFixture("status-history.json").actions
  #expect(actions[1].symbol == "arrow.uturn.backward")
  #expect(actions[2].symbol == nil)
  #expect(actions[2].offerWhen?.reason == nil)
}

// offered_on, because, and pictures in the fixed row.

@Test func onlyOnSaysAnBeforeAVowelAndAOtherwise() {
  #expect(PaneReason.onlyOn(["Undo"]) == "Only on an Undo run")
  #expect(PaneReason.onlyOn(["undo art", "Fix"]) == "Only on an undo art or Fix run")
  for vowel in ["A", "e", "I", "o", "U"] {
    #expect(PaneReason.onlyOn([vowel + "x"]) == "Only on an \(vowel)x run")
  }
  #expect(PaneReason.onlyOn(["Process"]) == "Only on a Process run")
  #expect(PaneReason.onlyOn(["Yank"]) == "Only on a Yank run")
  #expect(PaneReason.onlyOn(["1 pass"]) == "Only on a 1 pass run")
}

@Test func onlyOnNamesOneTwoOrMoreLabels() {
  #expect(PaneReason.onlyOn(["Fix album"]) == "Only on a Fix album run")
  #expect(PaneReason.onlyOn(["Fix album", "Undo art"]) == "Only on a Fix album or Undo art run")
  #expect(
    PaneReason.onlyOn(["Fix album", "Undo art", "Undo tags"])
      == "Only on a Fix album, Undo art, or Undo tags run")
}

@Test func aPicturedActionIsLeftOutOfTheFixedRow() throws {
  let status = try statusFixture("status-pictures.json")
  let undoRow = try detail("00000001765180000012-00000012", in: status)
  #expect(undoRow.buttons.map(\.title) == ["Show in Finder", "Undo", "Stop", "Remove"])
  // Undo lists only run: on an undo row it names the run's label.
  #expect(reasons(undoRow)[1] == "Only on a Process run")
}

@Test func theEnabledSlotsAreTheIntentsLessThePicturedActions() throws {
  let status = try statusFixture("status-pictures.json")
  let pictured = Pictures.pictured(status.actions)
  // Job 12 offers only sync, which sits under its picture; job 9 offers undo in the row.
  #expect(try detail("00000001765180000012-00000012", in: status).offered.map(\.name) == ["sync"])
  #expect(try detail("00000001765180000009-00000009", in: status).offered.map(\.name) == ["undo"])
  for row in Rows.rows(status) {
    let shown = try detail(row.id, in: status)
    let unpictured = shown.intents.filter {
      guard case .action(let info, _, _) = $0 else { return true }
      return !pictured.contains(info.name)
    }
    #expect(enabledIntents(shown) == unpictured, "job \(row.id)")
  }
}

@Test func aRowItsActionIsNotOfferedOnNamesEveryListedLabelInButtonOrder() throws {
  let status = try statusFixture("status-pictures.json")
  let runRow = try detail("00000001765180000009-00000009", in: status)
  let both = ActionInfo(
    name: "x", label: "X", confirm: nil, offerWhen: nil, offeredOn: ["sync", "undo"])
  #expect(runRow.reason(for: both) == "Only on an Undo or Sync timing run")
  let unknown = ActionInfo(
    name: "x", label: "X", confirm: nil, offerWhen: nil, offeredOn: ["gone", "undo"])
  #expect(runRow.reason(for: unknown) == "Only on an Undo or gone run")
}

@Test func aFailedRuleOnAListedRowSaysItsFirstHoldingCause() throws {
  let status = try statusFixture("status-pictures.json")
  let sync = status.actions[2]
  let errors = try detail("00000001765180000011-00000011", in: status)
  #expect(errors.reason(for: sync) == "Fix the errors first")
  let skipped = try detail("00000001765180000010-00000010", in: status)
  #expect(skipped.reason(for: sync) == "Some tracks were skipped")
  let quiet = try detail("00000001765180000008-00000008", in: status)
  #expect(quiet.reason(for: sync) == "Nothing was undone")
  let offered = try detail("00000001765180000012-00000012", in: status)
  #expect(offered.reason(for: sync) == nil)
}

/// The history fixture as a kit before `offered_on`, `pictures`, and `because` printed it.
private func historyBeforeTheOfferKeys() throws -> StatusDocument {
  try history {
    $0.replacingOccurrences(of: #", "offered_on": ["run"], "pictures": null"#, with: "")
      .replacingOccurrences(of: #", "because": []"#, with: "")
  }
}

@Test func theHistoryFixturesButtonsAreTheSameWithAndWithoutTheOfferKeys() throws {
  let before = try historyBeforeTheOfferKeys()
  let after = try history()
  #expect(before.actions.allSatisfy { $0.offeredOn == ["run"] && $0.pictures.isEmpty })
  #expect(before.actions == after.actions)
  for row in Rows.rows(after) {
    let old = try detail(row.id, in: before)
    let new = try detail(row.id, in: after)
    #expect(old.buttons.count == new.buttons.count, "job \(row.id)")
    for (was, now) in zip(old.buttons, new.buttons) {
      #expect(was.intent == now.intent, "job \(row.id)")
      #expect(was.title == now.title, "job \(row.id)")
      #expect(was.symbol == now.symbol, "job \(row.id)")
      #expect(was.disabledReason == now.disabledReason, "job \(row.id)")
    }
    #expect(old.offered == new.offered, "job \(row.id)")
  }
}

@Test func offerWithoutRecordEnablesButtonsAndPicturesOnARecordlessRow() throws {
  let text = try fixtureText("status-pictures.json")
    .replacingOccurrences(
      of: #""record": ".example/undo-12/manifest.json""#,
      with: #""record": null"#
    )
    .replacingOccurrences(
      of: #""name": "sync", "label": "Sync timing""#,
      with: #""name": "sync", "label": "Sync timing", "offer_without_record": true"#)
  let status = try StatusDecode.decode(json(text)).get()
  let undoRow = try detail("00000001765180000012-00000012", in: status)
  let sync = status.actions[2]
  #expect(sync.offerWithoutRecord)
  #expect(undoRow.reason(for: sync) == nil)
  #expect(undoRow.button(for: sync).isEnabled)
  #expect(Pictures.shown(for: undoRow).map(\.action) == ["sync"])

  // Without offer_without_record, a recordless row still grays out with changedNothing.
  let runRow = try detail(job6, in: try history())
  #expect(runRow.reason(for: runRow.actions[1]) == PaneReason.changedNothing)
}
