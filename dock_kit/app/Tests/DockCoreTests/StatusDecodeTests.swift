import Foundation
import Testing

@testable import DockCore

// The status document, format 1, as `--mode status --format json` prints it.

@Test func anEmptyStateDecodes() throws {
  let status = try statusFixture("status-empty.json")
  #expect(status.format == 1)
  #expect(status.name == "example-tool")
  #expect(status.displayName == "Example Tool")
  #expect(status.helpLine == "Drop a folder on the icon to process it.")
  #expect(status.stateDir == "/state/example-tool-dock")
  #expect(status.historyFile == "/state/example-tool-dock/history.jsonl")
  #expect(status.notificationsFile == "/state/example-tool-dock/app-notifications.json")
  #expect(!status.draining)
  #expect(status.waiting.isEmpty)
  #expect(status.running == nil)
  #expect(status.history.isEmpty)
  #expect(status.skippedHistoryLines == 0)
  #expect(status.historyTotal == nil)
  #expect(status.clearedItems.isEmpty)
  #expect(status.actions.map(\.name) == ["run"])
  #expect(status.tracks == nil)
}

@Test func theChooseLabelIsTheManifestsWhenItNamesOne() throws {
  let status = try statusFixture("status-pictures.json")
  #expect(StatusDocument.chooseLabel(for: status) == "Choose Albums\u{2026}")
}

@Test func theChooseLabelFallsBackWithoutOneOrBeforeAStatus() throws {
  let status = try statusFixture("status-empty.json")
  #expect(StatusDocument.chooseLabel(for: status) == "Choose Folder\u{2026}")
  #expect(StatusDocument.chooseLabel(for: nil) == "Choose Folder\u{2026}")
}

@Test func waitingJobsDecodeAndUnknownKeysAreIgnored() throws {
  let status = try statusFixture("status-waiting.json")
  #expect(
    status.waiting.map(\.jobID) == [
      "00000001765180000000-3fa2c91e", "00000001765180000001-0b1c2d3e",
    ])
  #expect(status.waiting.map(\.action) == ["run", "sync"])
  #expect(status.waiting[0].item == "/music/Paper Lanterns")
}

@Test func theRunningJobCarriesItsProgress() throws {
  let running = try #require(try statusFixture("status-running.json").running)
  #expect(running.jobID == "00000001765180000001-0b1c2d3e")
  #expect(running.item == "/music/Quiet Harbor")
  #expect(running.action == "run")
  #expect(running.started == "2026-12-08T10:00:00Z")
  #expect(running.progress == "track 4 of 11")
  #expect(running.progressValues == ["done": "4", "total": "11"])
}

@Test func runningRecordDecodes() throws {
  let status = try statusFixture("status-running.json")
  #expect(status.running?.record == ".example/run-12/manifest.json")
  let tracks = try richTracksFixture()
  let stopped = OutcomeOverride(
    path: "after.error.exc_type", equals: "KeyboardInterrupt", outcome: "stopped",
    tone: "quiet")
  #expect(tracks.overrides == [stopped])
  #expect(
    tracks.reasons == [
      ReasonSource(path: "after.check.flags", text: "flagged: {rule} ({detail})"),
      ReasonSource(path: "after.error", text: "failed at {stage}: {message}"),
    ])
  #expect(tracks.notes == ["not found": "no lyrics source had this track"])
}

@Test func aStatusWithoutTheNewFieldsStillDecodes() throws {
  #expect(try statusFixture("status-history.json").cover == nil)
  // A tracks section from before overrides, reasons, and notes existed.
  let section = """
    {"schema": {"field": "s", "equals": 1}, "list": "t", "name": "n", "outcome": "o",
     "unreached": "u", "details": [], "look_if_nonempty": [], "outcomes": {}}
    """
  let tracks = try JSONDecoder().decode(TracksSpec.self, from: json(section))
  #expect(tracks.overrides.isEmpty)
  #expect(tracks.reasons.isEmpty)
  #expect(tracks.notes.isEmpty)
  // A running job from before it carried its record and its progress values.
  let text = try fixtureText("status-running.json")
    .replacingOccurrences(
      of: #""record": ".example/run-12/manifest.json""#, with: #""extra": 1"#
    )
    .replacingOccurrences(
      of: #""progress_values": {"done": "4", "total": "11"},"#, with: "")
  let running = try #require(try StatusDecode.decode(json(text)).get().running)
  #expect(running.record == nil)
  #expect(running.progressValues == nil)
}

@Test func historyRecordsKeepValuesAndRecordAndAPhaseOneLineReadsWithDefaults() throws {
  let status = try statusFixture("status-history.json")
  let newest = status.history[0]
  #expect(newest.exitCode == 0)
  #expect(newest.summary == "9 written, 2 need a look")
  #expect(newest.started == "2026-12-08T11:00:00Z")
  #expect(newest.ended == "2026-12-08T11:05:00Z")
  #expect(newest.values == ["written": "9", "look": "2", "unsynced": "3"])
  #expect(newest.record == ".example/run-9/manifest.json")
  // A line written before the upgrade has no action, values, or record.
  let old = status.history[3]
  #expect(old.action == "run")
  #expect(old.values.isEmpty)
  #expect(old.record == nil)
  #expect(status.skippedHistoryLines == 1)
}

@Test func actionsCarryTheirConfirmAndOfferRule() throws {
  let actions = try statusFixture("status-history.json").actions
  #expect(actions.map(\.label) == ["Process", "Undo", "Sync timing"])
  #expect(actions[1].confirm != nil)
  #expect(actions[1].offerWhen == nil)
  #expect(actions[2].offerWhen == OfferWhen(field: "unsynced", above: 0))
}

@Test func theTracksSectionDecodesInTheManifestsShape() throws {
  let tracks = try tracksFixture()
  #expect(tracks.schemaField == "schema")
  #expect(tracks.schemaValue == 1)
  #expect(tracks.listField == "tracks")
  #expect(tracks.nameField == "path")
  #expect(tracks.outcomeField == "after.status")
  #expect(tracks.unreachedField == "after")
  #expect(
    tracks.detailFields == [
      DetailField(title: "Source", path: "after.source"),
      DetailField(title: "Kind", path: "after.kind"),
    ])
  #expect(tracks.lookIfNonempty == ["after.check.flags"])
  #expect(tracks.outcomes["not found"] == "look")
}

@Test func aDetailThatIsNotATitleAndPathPairIsMalformed() {
  let text = """
    {"schema": {"field": "s", "equals": 1}, "list": "t", "name": "n", "outcome": "o",
     "unreached": "u", "details": [["Only a title"]], "look_if_nonempty": [], "outcomes": {}}
    """
  #expect(throws: DecodingError.self) {
    try JSONDecoder().decode(TracksSpec.self, from: json(text))
  }
}

@Test func aDetailWithAThirdPartIsMalformed() {
  let text = """
    {"schema": {"field": "s", "equals": 1}, "list": "t", "name": "n", "outcome": "o",
     "unreached": "u", "details": [["Title", "a.b", "extra"]], "look_if_nonempty": [],
     "outcomes": {}}
    """
  #expect(throws: DecodingError.self) {
    try JSONDecoder().decode(TracksSpec.self, from: json(text))
  }
}

@Test func anotherFormatIsRefused() {
  #expect(StatusDecode.decode(json(#"{"format": 2}"#)).failure == .unsupportedFormat)
  #expect(StatusDecode.decode(json(#"{"format": "1"}"#)).failure == .unsupportedFormat)
  #expect(StatusDecode.decode(json(#"{"name": "x"}"#)).failure == .unsupportedFormat)
}

@Test func textThatIsNotAJSONObjectIsRefused() {
  #expect(StatusDecode.decode(json("not json")).failure == .notJSON)
  #expect(StatusDecode.decode(json("[1, 2]")).failure == .notJSON)
}

@Test func aFormatOneDocumentMissingAFieldNamesIt() {
  let failure = StatusDecode.decode(json(#"{"format": 1, "name": "x"}"#)).failure
  guard case .malformed(let field) = failure else {
    Issue.record("expected a malformed document, got \(String(describing: failure))")
    return
  }
  #expect(!field.isEmpty)
}

@Test func aMalformedNestedFieldNamesItsPath() throws {
  var text = try fixtureText("status-waiting.json")
  text = text.replacingOccurrences(of: #""action": "sync""#, with: #""action": 5"#)
  #expect(StatusDecode.decode(json(text)).failure == .malformed(field: "waiting.1.action"))
}

@Test func failuresDescribeThemselves() {
  #expect(DecodeFailure.notJSON.description == "the status is not JSON")
  #expect(DecodeFailure.unsupportedFormat.description == "the status is not format 1")
  #expect(DecodeFailure.malformed(field: "name").description == "the status has a bad name")
}

extension Result {
  /// The failure, or nil on success: a test reads one side without a switch.
  var failure: Failure? {
    if case .failure(let error) = self { return error }
    return nil
  }
}

@Test func theHistoryTotalAndTheClearedItemsDecode() throws {
  let text = try fixtureText("status-history.json").replacingOccurrences(
    of: #""skipped_history_lines": 1,"#,
    with: #""skipped_history_lines": 1, "history_total": 9, "cleared_items": ["/music/A"],"#)
  let status = try StatusDecode.decode(json(text)).get()
  #expect(status.historyTotal == 9)
  #expect(status.clearedItems == ["/music/A"])
  #expect(!status.listsWholeHistory)
  #expect(try statusFixture("status-history.json").listsWholeHistory)
}

@Test func anActionWithoutTheOfferKeysReadsWithTheirDefaults() throws {
  // The empty fixture's run predates offered_on, pictures, and because altogether.
  let run = try #require(try statusFixture("status-empty.json").actions.first)
  #expect(run.offeredOn == [ActionInfo.run])
  #expect(run.pictures.isEmpty)
  let rule = try JSONDecoder().decode(OfferWhen.self, from: json(#"{"field": "a", "above": 1}"#))
  #expect(rule.because.isEmpty)
  #expect(rule.reason == nil)
}

@Test func nullOfferedOnAndPicturesReadAsTheirDefaults() throws {
  let text = """
    {"name": "x", "label": "X", "confirm": null, "offer_when": null,
     "offered_on": null, "pictures": null}
    """
  let action = try JSONDecoder().decode(ActionInfo.self, from: json(text))
  #expect(action.offeredOn == ["run"])
  #expect(action.pictures.isEmpty)
}

@Test func anOfferedOnOfTwoActionsDecodesInOrder() throws {
  let text = """
    {"name": "x", "label": "X", "confirm": null, "offer_when": null,
     "offered_on": ["run", "undo"], "pictures": null}
    """
  let action = try JSONDecoder().decode(ActionInfo.self, from: json(text))
  #expect(action.offeredOn == ["run", "undo"])
}

@Test func theOfferKeysDecodeWhenPresent() throws {
  let actions = try statusFixture("status-pictures.json").actions
  let front = PictureInfo(label: "Front", files: ["art/front.jpg", "cover.jpg"], action: "sync")
  #expect(actions[1].pictures == [front])
  #expect(actions[2].offeredOn == ["undo"])
  #expect(
    actions[2].offerWhen?.because == [
      OfferBecause(field: "errors", above: 0, reason: "Fix the errors first"),
      OfferBecause(field: "skipped", above: 0, reason: "Some tracks were skipped"),
    ])
  #expect(actions[2].offerWhen?.reason == "Nothing was undone")
}

@Test func aPictureMissingAKeyIsMalformed() throws {
  let text = try fixtureText("status-pictures.json").replacingOccurrences(
    of: #", "action": "sync"}"#, with: "}")
  #expect(
    StatusDecode.decode(json(text)).failure == .malformed(field: "actions.1.pictures.0.action"))
}

@Test func rowsCarryTheirRecordBase() throws {
  let status = try statusFixture("status-record-base.json")
  #expect(status.running?.recordBase == "/work/example-tool")
  #expect(status.history[0].recordBase == "/work/example-tool")
  // A null base and an absent one both read as none.
  #expect(try statusFixture("status-history.json").history[0].recordBase == nil)
  #expect(try statusFixture("status-history.json").history[3].recordBase == nil)
  #expect(try statusFixture("status-running.json").running?.recordBase == nil)
  let nulled = try fixtureText("status-record-base.json").replacingOccurrences(
    of: #""/work/example-tool""#, with: "null")
  let decoded = try StatusDecode.decode(json(nulled)).get()
  #expect(decoded.running?.recordBase == nil)
  #expect(decoded.history[0].recordBase == nil)
}

@Test func actionPickFileAndGroupDecodeAndDefaultToNil() throws {
  let withKeys = """
    {"name": "choose", "label": "Choose cover", "confirm": null, "offer_when": null,
     "pick_file": {"extensions": ["jpg", "png"], "prompt": "Choose cover image"},
     "group": "Library", "group_symbol": "books.vertical"}
    """
  let action = try JSONDecoder().decode(ActionInfo.self, from: json(withKeys))
  #expect(
    action.pickFile == FilePickSpec(extensions: ["jpg", "png"], prompt: "Choose cover image"))
  #expect(action.group == "Library")
  #expect(action.groupSymbol == "books.vertical")

  let bare = """
    {"name": "run", "label": "Run", "confirm": null, "offer_when": null}
    """
  let plain = try JSONDecoder().decode(ActionInfo.self, from: json(bare))
  #expect(plain.pickFile == nil)
  #expect(plain.group == nil)
  #expect(plain.groupSymbol == nil)

  let tracksWithErrors = """
    {"schema": {"field": "s", "equals": 1}, "list": "t", "name": "n", "outcome": "o",
     "unreached": "u", "details": [], "look_if_nonempty": [], "outcomes": {},
     "run_errors": "step_errors"}
    """
  let decodedTracks = try JSONDecoder().decode(TracksSpec.self, from: json(tracksWithErrors))
  #expect(decodedTracks.runErrorsField == "step_errors")
  #expect(try tracksFixture().runErrorsField == nil)
}

@Test func offerWithoutRecordDecodesAndDefaultsFalse() throws {
  let enabled = """
    {"name": "choose", "label": "Choose", "confirm": null, "offer_when": null,
     "offer_without_record": true}
    """
  #expect(try JSONDecoder().decode(ActionInfo.self, from: json(enabled)).offerWithoutRecord)

  let disabled = """
    {"name": "undo", "label": "Undo", "confirm": null, "offer_when": null,
     "offer_without_record": false}
    """
  #expect(!(try JSONDecoder().decode(ActionInfo.self, from: json(disabled)).offerWithoutRecord))

  let nulled = """
    {"name": "undo", "label": "Undo", "confirm": null, "offer_when": null,
     "offer_without_record": null}
    """
  #expect(!(try JSONDecoder().decode(ActionInfo.self, from: json(nulled)).offerWithoutRecord))

  let absent = """
    {"name": "undo", "label": "Undo", "confirm": null, "offer_when": null}
    """
  #expect(!(try JSONDecoder().decode(ActionInfo.self, from: json(absent)).offerWithoutRecord))
}

@Test func filePickSpecInItemDecodesAndDefaultsFalse() throws {
  let inItem = """
    {"extensions": ["mp3"], "prompt": "Choose track", "in_item": true}
    """
  let decodedTrue = try JSONDecoder().decode(FilePickSpec.self, from: json(inItem))
  #expect(decodedTrue == FilePickSpec(extensions: ["mp3"], prompt: "Choose track", inItem: true))
  #expect(decodedTrue.inItem)

  let explicitFalse = """
    {"extensions": ["mp3"], "prompt": "Choose track", "in_item": false}
    """
  #expect(!(try JSONDecoder().decode(FilePickSpec.self, from: json(explicitFalse)).inItem))

  let nulled = """
    {"extensions": ["mp3"], "prompt": "Choose track", "in_item": null}
    """
  #expect(!(try JSONDecoder().decode(FilePickSpec.self, from: json(nulled)).inItem))

  let omitted = """
    {"extensions": ["jpg", "png"], "prompt": "Choose cover"}
    """
  let decodedDefault = try JSONDecoder().decode(FilePickSpec.self, from: json(omitted))
  #expect(decodedDefault == FilePickSpec(extensions: ["jpg", "png"], prompt: "Choose cover"))
  #expect(!decodedDefault.inItem)
}
