import Foundation
import Testing

@testable import DockCore

// The sheets' texts, and which actions a finished run offers.

/// The names offered after *record* as its item's newest row, so a test reads the offer
/// rules alone; the newness check has its own tests below.
private func namesOffered(after record: HistoryRecord, in actions: [ActionInfo]) -> [String] {
  Offer.actions(for: record, isNewestForItem: true, in: actions).map(\.name)
}

/// The history fixture's actions, by name.
private func action(_ name: String) throws -> ActionInfo {
  try #require(try statusFixture("status-history.json").actions.first { $0.name == name })
}

@Test func anActionsConfirmIsFilledWithTheItemsNameAndDoubledBracesUndone() throws {
  let text = Confirmations.action(try action("undo"), itemName: "Paper Lanterns")
  #expect(text == "Undo the newest run on Paper Lanterns? Its {backup} goes back.")
}

@Test func anActionWithNoConfirmHasNoSheet() throws {
  #expect(Confirmations.action(try action("sync"), itemName: "Paper Lanterns") == nil)
}

@Test func braceLookalikesInTheItemsNameAreNeverReadAsFields() {
  let info = ActionInfo(name: "x", label: "X", confirm: "{item_name} and }}{{", offerWhen: nil)
  #expect(Confirmations.action(info, itemName: "{item_name}") == "{item_name} and }{")
}

@Test func aBraceThatIsNotAFieldPassesThroughAsWritten() {
  let info = ActionInfo(name: "x", label: "X", confirm: "a { b } {other}", offerWhen: nil)
  #expect(Confirmations.action(info, itemName: "n") == "a { b } {other}")
}

@Test func actionConfirmFillsFileNameAndKeepsLiteralWhenAbsent() {
  let info = ActionInfo(
    name: "choose", label: "Choose", confirm: "Use {file_name} for {item_name}?", offerWhen: nil)
  #expect(
    Confirmations.action(info, itemName: "Paper Lanterns", fileName: "cover.jpg")
      == "Use cover.jpg for Paper Lanterns?")
  #expect(
    Confirmations.action(info, itemName: "Paper Lanterns", fileName: nil)
      == "Use {file_name} for Paper Lanterns?")
  #expect(
    Confirmations.action(info, itemName: "Paper Lanterns", fileName: "{item_name}.jpg")
      == "Use {item_name}.jpg for Paper Lanterns?")
}

@Test func stopAndRemoveNameTheItemAndTheAction() {
  let stop = Confirmations.stop(itemName: "Paper Lanterns", label: "Process")
  #expect(stop.contains("Paper Lanterns"))
  #expect(stop.contains("Process"))
  let remove = Confirmations.remove(itemName: "Quiet Harbor", label: "Sync timing")
  #expect(remove.contains("Quiet Harbor"))
  #expect(remove.contains("Sync timing"))
}

@Test func aRunOffersEveryOtherActionWhoseRuleHolds() throws {
  let status = try statusFixture("status-history.json")
  // The newest run's unsynced is 3, above 0: Undo (no rule) and Sync timing.
  #expect(namesOffered(after: status.history[0], in: status.actions) == ["undo", "sync"])
}

@Test func anOfferRuleThatDoesNotHoldHidesTheAction() throws {
  let status = try statusFixture("status-history.json")
  // unsynced is 0 here, so Sync timing is not offered.
  #expect(namesOffered(after: status.history[2], in: status.actions) == ["undo"])
}

@Test func aValueThatIsMissingOrNotANumberHidesTheAction() throws {
  let status = try statusFixture("status-history.json")
  let recorded = ".example/run-1/manifest.json"
  let missing = HistoryRecord(
    jobID: "j", item: "/i", action: "run", exitCode: 0, summary: "", started: "", ended: "",
    values: [:], record: recorded)
  #expect(namesOffered(after: missing, in: status.actions) == ["undo"])
  let sync = try action("sync")
  let record = HistoryRecord(
    jobID: "j", item: "/i", action: "run", exitCode: 0, summary: "", started: "", ended: "",
    values: ["unsynced": "many"], record: recorded)
  #expect(namesOffered(after: record, in: [sync]).isEmpty)
}

@Test func aRunWithoutARecordOffersNothing() throws {
  let status = try statusFixture("status-history.json")
  let failed = HistoryRecord(
    jobID: "j", item: "/i", action: "run", exitCode: 2, summary: "", started: "", ended: "",
    values: ["unsynced": "3"], record: nil)
  #expect(namesOffered(after: failed, in: status.actions).isEmpty)
  // The Phase 1 row has no record either.
  #expect(namesOffered(after: status.history[3], in: status.actions).isEmpty)
}

@Test func aStoppedRunWithARecordKeepsUndo() throws {
  let status = try statusFixture("status-history.json")
  let stopped = HistoryRecord(
    jobID: "j", item: "/i", action: "run", exitCode: KitExit.stopped, summary: "",
    started: "", ended: "", values: [:], record: ".example/run-1/manifest.json")
  #expect(namesOffered(after: stopped, in: status.actions) == ["undo"])
}

@Test func aRowOfAnotherActionOffersNothing() throws {
  let status = try statusFixture("status-history.json")
  #expect(namesOffered(after: status.history[1], in: status.actions).isEmpty)
}

@Test func undoIsOfferedOnlyOnTheNewestRowForItsItem() throws {
  let status = try statusFixture("status-history.json")
  let rows = Rows.rows(status)
  // Paper Lanterns' older run (row 2) offers nothing: undo would reverse the newer one.
  let older = Offer.actions(
    for: status.history[2], isNewestForItem: rows[2].isNewestForItem, in: status.actions)
  #expect(older.isEmpty)
  let newest = Offer.actions(
    for: status.history[0], isNewestForItem: rows[0].isNewestForItem, in: status.actions)
  #expect(newest.map(\.name) == ["undo", "sync"])
}

@Test func aNewerRowOfAnyActionEndsAnOlderRunsOffers() throws {
  var text = try fixtureText("status-history.json")
  // The newest run moves to another item, and the undo row moves onto Paper Lanterns: the
  // older run is then followed by an undo, not a run, and still offers nothing.
  text = text.replacingOccurrences(
    of: "\"00000001765180000009-00000009\", \"item\": \"/music/Paper Lanterns\"",
    with: "\"00000001765180000009-00000009\", \"item\": \"/music/Bright Fields\"")
  text = text.replacingOccurrences(of: "/music/Quiet Harbor", with: "/music/Paper Lanterns")
  let status = try StatusDecode.decode(json(text)).get()
  let rows = Rows.rows(status)
  #expect(rows.map(\.isNewestForItem) == [true, true, false, true])
  let older = Offer.actions(
    for: status.history[2], isNewestForItem: rows[2].isNewestForItem, in: status.actions)
  #expect(older.isEmpty)
}

// offered_on and offer_when.because: the pictures fixture's sync is offered on undo rows,
// when something was undone, and names the first cause that holds when it is not.

/// The pictures fixture's history row *index*, and its actions.
private func picturesRow(_ index: Int) throws -> (HistoryRecord, [ActionInfo]) {
  let status = try statusFixture("status-pictures.json")
  return (status.history[index], status.actions)
}

@Test func anActionIsOfferedOnARowOfAnyActionItListsAndNoOther() throws {
  // Job 12 is an undo with 3 undone: sync lists undo; undo itself lists only run.
  let (undoRow, actions) = try picturesRow(0)
  #expect(namesOffered(after: undoRow, in: actions) == ["sync"])
  // Job 9 is a run: undo is offered; sync is not offered on run rows.
  let (runRow, _) = try picturesRow(3)
  #expect(namesOffered(after: runRow, in: actions) == ["undo"])
  let onRunOnly = ActionInfo(
    name: "sync", label: "Sync timing", confirm: nil, offerWhen: nil)
  #expect(namesOffered(after: undoRow, in: [onRunOnly]).isEmpty)
}

@Test func theFirstCauseAboveItsBoundGivesTheGrayedReason() throws {
  let (record, actions) = try picturesRow(1)
  // Job 11: errors 2 and skipped 1 both hold, and the first listed wins.
  #expect(Offer.grayedReason(actions[2], after: record) == "Fix the errors first")
  let (skipped, _) = try picturesRow(2)
  #expect(Offer.grayedReason(actions[2], after: skipped) == "Some tracks were skipped")
}

@Test func withNoCauseHoldingTheRulesReasonThenTheDefaultIsGiven() throws {
  let (record, actions) = try picturesRow(3)
  // Job 9 has no errors or skipped value at all.
  #expect(Offer.grayedReason(actions[2], after: record) == "Nothing was undone")
  let causes = [OfferBecause(field: "errors", above: 5, reason: "Too many errors")]
  let quiet = ActionInfo(
    name: "sync", label: "Sync timing", confirm: nil,
    offerWhen: OfferWhen(field: "undone", above: 0, because: causes))
  #expect(Offer.grayedReason(quiet, after: record) == PaneReason.notOffered)
  let ruleless = ActionInfo(name: "undo", label: "Undo", confirm: nil, offerWhen: nil)
  #expect(Offer.grayedReason(ruleless, after: record) == PaneReason.notOffered)
}

@Test func aCauseWhoseValueIsNotAWholeNumberNeverHolds() {
  let record = HistoryRecord(
    jobID: "j", item: "/i", action: "run", exitCode: 0, summary: "", started: "", ended: "",
    values: ["errors": "many", "undone": "0"], record: "r.json")
  let causes = [OfferBecause(field: "errors", above: 0, reason: "Fix the errors first")]
  let sync = ActionInfo(
    name: "sync", label: "Sync timing", confirm: nil,
    offerWhen: OfferWhen(field: "undone", above: 0, reason: "Nothing undone", because: causes))
  #expect(Offer.grayedReason(sync, after: record) == "Nothing undone")
}

@Test func offerWithoutRecordOffersOnARowWithNoRecordWhenRuleAndScopeHold() {
  let row = HistoryRecord(
    jobID: "j", item: "/i", action: "find-cover", exitCode: 0, summary: "", started: "", ended: "",
    values: ["proposed": "1"], record: nil)
  let useCover = ActionInfo(
    name: "use-cover", label: "Use this cover", confirm: nil,
    offerWhen: OfferWhen(field: "proposed", above: 0), offeredOn: ["run", "find-cover"],
    offerWithoutRecord: true)
  let choose = ActionInfo(
    name: "choose-cover", label: "Choose cover", confirm: nil, offerWhen: nil,
    offeredOn: ["find-cover"], offerWithoutRecord: true)
  let needsRecord = ActionInfo(
    name: "shrink", label: "Shrink cover", confirm: nil, offerWhen: nil,
    offeredOn: ["find-cover"], offerWithoutRecord: false)
  let actions = [useCover, choose, needsRecord]

  #expect(namesOffered(after: row, in: actions) == ["use-cover", "choose-cover"])
  // An older row still offers nothing even when offerWithoutRecord is true.
  #expect(Offer.actions(for: row, isNewestForItem: false, in: actions).isEmpty)
}
