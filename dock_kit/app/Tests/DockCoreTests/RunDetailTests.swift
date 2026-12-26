import Foundation
import Testing

@testable import DockCore

// The right pane: one job's item, label, record, and buttons, and the sheet each button asks
// for first. The live layer only draws these and runs the argv they give.

private let newestPaperLanterns = "00000001765180000009-00000009"
private let olderPaperLanterns = "00000001765180000007-00000007"
private let quietHarborUndo = "00000001765180000008-00000008"
private let lanternStreet = "00000001765180000006-00000006"

/// The history fixture's detail for *jobID*; a missing one fails the test.
private func historyDetail(_ jobID: String) throws -> RunDetail {
  try #require(RunDetails.detail(jobID: jobID, in: try statusFixture("status-history.json")))
}

@Test func aDoneRowsDetailCarriesItsItemRecordAndLabel() throws {
  let detail = try historyDetail(newestPaperLanterns)
  #expect(detail.row.id == newestPaperLanterns)
  #expect(detail.item == "/music/Paper Lanterns")
  #expect(detail.label == "Process")
  #expect(detail.record?.summary == "9 written, 2 need a look")
  #expect(detail.recordPath == "/music/Paper Lanterns/.example/run-9/manifest.json")
}

@Test func theNewestRunOffersItsActionsAsButtons() throws {
  let detail = try historyDetail(newestPaperLanterns)
  #expect(detail.offered.map(\.name) == ["undo", "sync"])
  #expect(detail.intents.map(\.title) == ["Undo", "Sync timing"])
}

@Test func anOlderRunOffersNothing() throws {
  let detail = try historyDetail(olderPaperLanterns)
  #expect(detail.offered.isEmpty)
  #expect(detail.intents.isEmpty)
}

@Test func aRowWithNoRecordHasNoRecordPath() throws {
  #expect(try historyDetail(quietHarborUndo).recordPath == nil)
}

@Test func anActionTheManifestNoLongerListsIsLabeledByItsName() throws {
  #expect(try historyDetail(quietHarborUndo).label == "Undo")
  #expect(RunDetails.label(ofAction: "gone", in: []) == "gone")
}

@Test func anUnknownJobHasNoDetail() throws {
  let status = try statusFixture("status-history.json")
  #expect(RunDetails.detail(jobID: "00000000000000000000-00000000", in: status) == nil)
}

@Test func theRunningRowOffersStopAndWaitingRowsRemove() throws {
  let status = try statusFixture("status-running.json")
  let running = try #require(RunDetails.detail(jobID: "00000001765180000001-0b1c2d3e", in: status))
  #expect(running.item == "/music/Quiet Harbor")
  #expect(running.record == nil)
  #expect(
    running.intents == [.stop(jobID: "00000001765180000001-0b1c2d3e", graceSeconds: nil)])
  #expect(running.intents.map(\.title) == ["Stop"])
  let waiting = try #require(RunDetails.detail(jobID: "00000001765180000002-aaaa0001", in: status))
  #expect(waiting.item == "/music/Paper Lanterns")
  #expect(waiting.intents == [.remove(jobID: "00000001765180000002-aaaa0001")])
  #expect(waiting.intents.map(\.title) == ["Remove"])
}

@Test func theRunningJobHasARecordPath() throws {
  let status = try statusFixture("status-running.json")
  let running = try #require(RunDetails.detail(jobID: "00000001765180000001-0b1c2d3e", in: status))
  #expect(running.recordPath == "/music/Quiet Harbor/.example/run-12/manifest.json")
  // The waiting job has no record yet, though the running one does.
  let waiting = try #require(RunDetails.detail(jobID: "00000001765180000002-aaaa0001", in: status))
  #expect(waiting.recordPath == nil)
}

@Test func aRunningRecordLeavingTheItemHasNone() throws {
  let text = try fixtureText("status-running.json").replacingOccurrences(
    of: ".example/run-12/manifest.json", with: "../elsewhere/manifest.json")
  let status = try StatusDecode.decode(json(text)).get()
  let running = try #require(RunDetails.detail(jobID: "00000001765180000001-0b1c2d3e", in: status))
  #expect(running.recordPath == nil)
}

@Test func everySheetComesFromConfirmations() throws {
  let done = try historyDetail(newestPaperLanterns)
  let undo = try #require(done.offered.first { $0.name == "undo" })
  let sync = try #require(done.offered.first { $0.name == "sync" })
  #expect(
    done.confirmation(for: .action(undo, item: done.item))
      == Confirmations.action(undo, itemName: "Paper Lanterns"))
  #expect(done.confirmation(for: .action(sync, item: done.item)) == nil)
  #expect(
    done.confirmation(for: .stop(jobID: done.row.id, graceSeconds: nil))
      == Confirmations.stop(itemName: "Paper Lanterns", label: "Process"))
  #expect(
    done.confirmation(for: .remove(jobID: done.row.id))
      == Confirmations.remove(itemName: "Paper Lanterns", label: "Process"))
}

@Test func eachIntentsArgvComesFromCommandsAndOnlyEnqueueIsUnbounded() throws {
  let settings = try settingsFixture()
  let undo = try #require(try historyDetail(newestPaperLanterns).offered.first)
  let action = Intent.action(undo, item: "/music/Paper Lanterns")
  #expect(
    action.argv(settings)
      == Commands.enqueue(
        settings, action: "undo", items: [URL(filePath: "/music/Paper Lanterns")]))
  #expect(action.timeoutSeconds == nil)
  let stop = Intent.stop(jobID: newestPaperLanterns, graceSeconds: 360)
  #expect(stop.argv(settings) == Commands.stop(settings, jobID: newestPaperLanterns))
  #expect(stop.timeoutSeconds == 390)
  let remove = Intent.remove(jobID: newestPaperLanterns)
  #expect(remove.argv(settings) == Commands.remove(settings, jobID: newestPaperLanterns))
  #expect(remove.timeoutSeconds == Commands.boundSeconds)
  #expect(Commands.boundSeconds == 30)
}

@Test(
  arguments: [
    ("", nil),
    ("/abs/manifest.json", nil),
    ("../outside/manifest.json", nil),
    (".tool/../../manifest.json", nil),
    (".tool//manifest.json", nil),
    (".tool/run/", nil),
    (".tool/./run/manifest.json", "/music/A/.tool/./run/manifest.json"),
    (".tool/run-1/manifest.json", "/music/A/.tool/run-1/manifest.json"),
  ] as [(String, String?)])
func aRecordPathStaysInsideItsItem(record: String, expected: String?) {
  #expect(RecordPath.resolve(item: "/music/A/", record: record) == expected)
}

@Test func theRootItemJoinsWithOneSlash() {
  #expect(RecordPath.resolve(item: "/", record: "r.json") == "/r.json")
}

@Test func aDroppedItemsNewJobIsTheNewestOneNotSeenBefore() throws {
  let status = try statusFixture("status-history.json")
  let seen: Set<String> = [newestPaperLanterns, olderPaperLanterns, quietHarborUndo]
  // Every Paper Lanterns job was there before the drop: nothing new yet.
  #expect(RunDetails.newJob(forItem: "/music/Paper Lanterns", in: status, excluding: seen) == nil)
  // Lantern Street's job is new and newest for its item.
  #expect(
    RunDetails.newJob(forItem: "/music/Lantern Street", in: status, excluding: seen)
      == lanternStreet)
  // Only the newest job for an item is taken, never an older one.
  #expect(
    RunDetails.newJob(forItem: "/music/Paper Lanterns", in: status, excluding: [])
      == newestPaperLanterns)
}

@Test func anActionStartedFromTheWindowNamesTheItemItQueues() throws {
  // The window selects the job an action queues, as a drop selects its own (N2): the item
  // is what it watches for, through ``RunDetails/newJob(forItem:in:excluding:)``.
  let done = try historyDetail(newestPaperLanterns)
  for intent in done.intents {
    #expect(intent.queuedItem == "/music/Paper Lanterns")
  }
  #expect(Intent.stop(jobID: newestPaperLanterns, graceSeconds: nil).queuedItem == nil)
  #expect(Intent.remove(jobID: newestPaperLanterns).queuedItem == nil)
}

@Test func aWaitingOrRunningJobCanBeTheNewJob() throws {
  let status = try statusFixture("status-running.json")
  #expect(
    RunDetails.newJob(forItem: "/music/Paper Lanterns", in: status, excluding: [])
      == "00000001765180000002-aaaa0001")
  #expect(
    RunDetails.newJob(forItem: "/music/Quiet Harbor", in: status, excluding: [])
      == "00000001765180000001-0b1c2d3e")
}

@Test func aRecordWithABaseIsReadUnderIt() throws {
  let status = try statusFixture("status-record-base.json")
  let running = try #require(RunDetails.detail(jobID: "00000001765180000001-0b1c2d3e", in: status))
  #expect(running.recordPath == "/work/example-tool/run-12/record.json")
  #expect(running.recordFolder == "/work/example-tool")
  let done = try #require(RunDetails.detail(jobID: "00000001765180000000-3fa2c91e", in: status))
  #expect(done.recordPath == "/work/example-tool/run-11/record.json")
  #expect(done.recordFolder == "/work/example-tool")
  // A job with no record has no folder to read it under either.
  let waiting = try #require(RunDetails.detail(jobID: "00000001765180000002-aaaa0001", in: status))
  #expect(waiting.recordPath == nil)
  #expect(waiting.recordFolder == nil)
}

@Test func aRecordWithoutABaseIsReadUnderItsItem() throws {
  let detail = try historyDetail(newestPaperLanterns)
  #expect(detail.recordFolder == "/music/Paper Lanterns")
}

@Test func aBaseThatIsNotAbsoluteGivesNoRecord() {
  #expect(RecordPath.resolve(item: "/music/A", record: "r.json", base: "work") == nil)
  #expect(RecordPath.resolve(item: "/music/A", record: "r.json", base: "/") == nil)
  #expect(RecordPath.resolve(item: "/music/A", record: "r.json", base: "///") == nil)
  #expect(RecordPath.resolve(item: "/music/A", record: "r.json", base: "/work/") == "/work/r.json")
  #expect(RecordPath.resolve(item: "/music/A", record: "../r.json", base: "/work") == nil)
  #expect(RecordPath.resolve(item: "/music/A", record: "a\0b", base: "/work") == nil)
  #expect(RecordPath.resolve(item: "/music/A", record: "r.json", base: "/work\0x") == nil)
  #expect(RecordPath.resolve(item: "/music\0A", record: "r.json") == nil)
}

@Test func aRecordsOwnFolderIsTheOneItsFileSitsIn() throws {
  let detail = try historyDetail(newestPaperLanterns)
  #expect(detail.recordDir == "/music/Paper Lanterns/.example/run-9")
  #expect(try historyDetail(quietHarborUndo).recordDir == nil)
  let text = try fixtureText("status-history.json")
    .replacingOccurrences(of: "/music/Paper Lanterns", with: "/")
    .replacingOccurrences(of: ".example/run-9/manifest.json", with: "manifest.json")
  let root = try StatusDecode.decode(json(text)).get()
  #expect(RunDetails.detail(jobID: newestPaperLanterns, in: root)?.recordDir == "/")
}

@Test func filePickIntentCarriesFileIntoArgvAndConfirmation() throws {
  let settings = try settingsFixture()
  let done = try historyDetail(newestPaperLanterns)
  let choose = ActionInfo(
    name: "choose-cover", label: "Choose cover\u{2026}",
    confirm: "Use {file_name} for {item_name}?", offerWhen: nil,
    pickFile: FilePickSpec(extensions: ["jpg", "png"], prompt: "Choose cover"))
  let intent = Intent.action(choose, item: done.item, file: "/tmp/front cover.jpg")
  #expect(
    intent.argv(settings)
      == Commands.enqueue(
        settings, action: "choose-cover", items: [URL(filePath: done.item)],
        file: "/tmp/front cover.jpg"))
  #expect(intent.title == "Choose cover\u{2026}")
  #expect(intent.queuedItem == done.item)
  #expect(intent.timeoutSeconds == nil)
  #expect(done.confirmation(for: intent) == "Use front cover.jpg for Paper Lanterns?")
}
