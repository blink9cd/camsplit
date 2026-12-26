import Foundation
import Testing

@testable import DockCore

// The notification for a finished job, and what a click on it, or on one of its buttons,
// asks the app to do.

private let newestPaperLanterns = "00000001765180000009-00000009"
private let olderPaperLanterns = "00000001765180000007-00000007"

@Test func aFinishedRunIsAnnouncedByItsItemAndSummaryWithItsOffers() throws {
  let status = try statusFixture("status-history.json")
  let note = try #require(Announcement.make(jobID: newestPaperLanterns, status: status))
  #expect(note.jobID == newestPaperLanterns)
  #expect(note.title == "Paper Lanterns")
  #expect(note.body == "9 written, 2 need a look")
  #expect(note.actions.map(\.name) == ["undo", "sync"])
  #expect(note.categoryID == "dock.actions.undo.sync")
}

@Test func anOlderRunIsAnnouncedWithNoButtons() throws {
  let status = try statusFixture("status-history.json")
  let note = try #require(Announcement.make(jobID: olderPaperLanterns, status: status))
  #expect(note.actions.isEmpty)
  #expect(note.categoryID == Announcement.plainCategory)
}

@Test func aJobNotInTheHistoryIsNotAnnounced() throws {
  let status = try statusFixture("status-running.json")
  #expect(Announcement.make(jobID: "00000001765180000001-0b1c2d3e", status: status) == nil)
}

/// A status whose newest history row is a failed sync on an item whose run came before it:
/// the sync left no values and no record.
private let failedSyncStatus = """
  {"format": 1, "name": "example-tool", "state_dir": "/state/example-tool-dock",
   "history_file": "/state/example-tool-dock/history.jsonl",
   "notifications_file": "/state/example-tool-dock/app-notifications.json",
   "draining": false, "waiting": [], "running": null, "skipped_history_lines": 0,
   "history": [
     {"job_id": "00000001765180000012-0000000c", "item": "/music/Paper Lanterns",
      "action": "sync", "exit_code": 2, "summary": "failed: example-tool sync: a tool is missing",
      "started": "2026-12-08T12:00:00Z", "ended": "2026-12-08T12:00:03Z",
      "values": {}, "record": null},
     {"job_id": "00000001765180000011-0000000b", "item": "/music/Paper Lanterns",
      "action": "run", "exit_code": 0, "summary": "9 written, 2 need a look",
      "started": "2026-12-08T11:00:00Z", "ended": "2026-12-08T11:05:00Z",
      "values": {"written": "9", "look": "2", "unsynced": "3"},
      "record": ".example/run-11/manifest.json"}],
   "actions": [
     {"name": "run", "label": "Process", "confirm": null, "offer_when": null},
     {"name": "sync", "label": "Sync timing", "confirm": null,
      "offer_when": {"field": "unsynced", "above": 0}}]}
  """

@Test func testAFailedSyncIsAnnouncedWithoutButtons() throws {
  // Nothing on the announcing path branches on the action: a failed sync, with no values
  // and no record, is announced as plainly as a failed run is.
  let status = try StatusDecode.decode(Data(failedSyncStatus.utf8)).get()
  let jobID = "00000001765180000012-0000000c"
  let note = try #require(Announcement.make(jobID: jobID, status: status))
  #expect(note.jobID == jobID)
  #expect(note.title == "Paper Lanterns")
  #expect(note.body == "failed: example-tool sync: a tool is missing")
  #expect(note.actions.isEmpty)
  #expect(note.categoryID == Announcement.plainCategory)
}

@Test func anActionsIdentifierRoundTrips() {
  let identifier = Announcement.identifier(ofAction: "sync")
  #expect(identifier == "action.sync")
  #expect(Announcement.action(fromIdentifier: identifier) == "sync")
  #expect(Announcement.action(fromIdentifier: "com.apple.default") == nil)
}

@Test func aClickOnTheBodyOpensTheRun() throws {
  let status = try statusFixture("status-history.json")
  let reply = NotificationReply.classify(
    identifier: "com.apple.UNNotificationDefaultActionIdentifier", jobID: olderPaperLanterns,
    status: status)
  #expect(reply == .open(jobID: olderPaperLanterns))
}

@Test func aButtonWithNoConfirmRunsAtOnce() throws {
  let status = try statusFixture("status-history.json")
  let sync = try #require(status.actions.first { $0.name == "sync" })
  let reply = NotificationReply.classify(
    identifier: "action.sync", jobID: newestPaperLanterns, status: status)
  #expect(reply == .perform(.action(sync, item: "/music/Paper Lanterns")))
}

@Test func aButtonWithAConfirmOpensTheRunOnItsSheet() throws {
  let status = try statusFixture("status-history.json")
  let undo = try #require(status.actions.first { $0.name == "undo" })
  let reply = NotificationReply.classify(
    identifier: "action.undo", jobID: newestPaperLanterns, status: status)
  #expect(
    reply == .confirm(jobID: newestPaperLanterns, .action(undo, item: "/music/Paper Lanterns")))
}

@Test func aButtonNoLongerOfferedOnlyOpensTheRun() throws {
  // A newer run on the item since the notification: Undo would act on that one instead.
  let status = try statusFixture("status-history.json")
  let reply = NotificationReply.classify(
    identifier: "action.undo", jobID: olderPaperLanterns, status: status)
  #expect(reply == .open(jobID: olderPaperLanterns))
}

@Test func aBadOrUnknownJobIsNothing() throws {
  let status = try statusFixture("status-history.json")
  #expect(NotificationReply.classify(identifier: "x", jobID: nil, status: status) == .nothing)
  #expect(NotificationReply.classify(identifier: "x", jobID: "../x", status: status) == .nothing)
  #expect(
    NotificationReply.classify(
      identifier: "action.sync", jobID: "00000000000000000000-00000000", status: status)
      == .nothing)
  #expect(
    NotificationReply.classify(identifier: "x", jobID: newestPaperLanterns, status: nil)
      == .nothing)
}

/// A status whose newest finished run offers ungrouped, grouped, and file-picker actions.
private let mixedActionsStatus = """
  {"format": 1, "name": "example-tool", "state_dir": "/state/example-tool-dock",
   "history_file": "/state/example-tool-dock/history.jsonl",
   "notifications_file": "/state/example-tool-dock/app-notifications.json",
   "draining": false, "waiting": [], "running": null, "skipped_history_lines": 0,
   "history": [
     {"job_id": "00000001765180000009-00000009", "item": "/music/Paper Lanterns",
      "action": "run", "exit_code": 0, "summary": "9 written",
      "started": "2026-12-08T11:00:00Z", "ended": "2026-12-08T11:05:00Z",
      "values": {"written": "9"}, "record": ".example/run-9/manifest.json"}],
   "actions": [
     {"name": "run", "label": "Process", "confirm": null, "offer_when": null},
     {"name": "undo", "label": "Undo", "confirm": "Undo {item_name}?", "offer_when": null},
     {"name": "sync", "label": "Sync timing", "confirm": null, "offer_when": null},
     {"name": "inspect", "label": "Inspect", "confirm": null, "offer_when": null,
      "group": "More"},
     {"name": "choose", "label": "Choose cover", "confirm": null, "offer_when": null,
      "pick_file": {"extensions": ["jpg"], "prompt": "Choose cover"}}]}
  """

@Test func announcementExcludesGroupedAndFilePickerActions() throws {
  let status = try StatusDecode.decode(Data(mixedActionsStatus.utf8)).get()
  let note = try #require(Announcement.make(jobID: newestPaperLanterns, status: status))
  #expect(note.actions.map(\.name) == ["undo", "sync"])
  #expect(note.categoryID == "dock.actions.undo.sync")
}

@Test func aFilePickerActionAlwaysConfirmsInsteadOfPerformingDirectly() throws {
  let status = try StatusDecode.decode(Data(mixedActionsStatus.utf8)).get()
  let choose = try #require(status.actions.first { $0.name == "choose" })
  let reply = NotificationReply.classify(
    identifier: "action.choose", jobID: newestPaperLanterns, status: status)
  #expect(
    reply == .confirm(jobID: newestPaperLanterns, .action(choose, item: "/music/Paper Lanterns")))
}
