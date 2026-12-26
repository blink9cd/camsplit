import Foundation
import Testing

@testable import DockCore

// The tracks view while a run goes and after: a stopped track, the gray reason lines under a
// row worth a look, the pending tracks, and the progress they make. Every value in the
// records here is invented.

/// The rows of a record read through the running fixture's tracks section.
private func richRows(_ data: Data, running: Bool = false) throws -> [TrackRow] {
  try TrackRecord.rows(data, spec: richTracksFixture(), running: running).get()
}

/// A one-track record whose `after` is *after*, a JSON object text.
private func oneTrack(after: String) -> Data {
  json(#"{"schema": 1, "tracks": [{"path": "a.mp3", "after": "# + after + "}]}")
}

/// The only row of a one-track record.
private func onlyRow(after: String) throws -> TrackRow {
  try #require(try richRows(oneTrack(after: after)).first)
}

@Test func anInterruptedTrackReadsStopped() throws {
  let row = try richRows(fixture("record-stopped.json"))[1]
  #expect(row.name == "02 Tide Table.mp3")
  #expect(row.outcome == "stopped")
  #expect(row.tone == .quiet)
  #expect(row.reasons.isEmpty)
}

@Test func anOverrideOnAMissingFieldDoesNothing() throws {
  let row = try onlyRow(after: #"{"status": "error", "source": null}"#)
  #expect(row.outcome == "error")
  #expect(row.tone == .look)
}

@Test func anOverrideOnAFieldOfAnotherTypeOrValueDoesNothing() throws {
  let number = try onlyRow(after: #"{"status": "error", "error": {"exc_type": 3}}"#)
  #expect(number.outcome == "error")
  let other = try onlyRow(after: #"{"status": "error", "error": {"exc_type": "ValueError"}}"#)
  #expect(other.outcome == "error")
}

@Test func anOverrideSetsItsToneEvenOnAnUnreadableOutcome() throws {
  let row = try onlyRow(after: #"{"status": 4, "error": {"exc_type": "KeyboardInterrupt"}}"#)
  #expect(row.outcome == "stopped")
  #expect(row.tone == .quiet)
}

@Test func aFlaggedTrackGetsOneLinePerFlag() throws {
  let row = try richRows(fixture("record-running.json"))[1]
  #expect(row.tone == .look)
  #expect(
    row.reasons == ["flagged: ends short (2:10 of 3:45)", "flagged: starts late (0:12 of 0:03)"])
}

@Test func aFailedTrackGetsItsErrorLine() throws {
  let row = try onlyRow(
    after: #"""
      {"status": "error", "error": {"stage": "fetch", "exc_type": "ConnectionError",
                                    "message": "ConnectionError"}}
      """#)
  #expect(row.tone == .look)
  #expect(row.reasons == ["failed at fetch: ConnectionError"])
}

@Test func aNotFoundTrackGetsItsNote() throws {
  let row = try onlyRow(after: #"{"status": "not found", "check": {"flags": []}}"#)
  #expect(row.reasons == ["no lyrics source had this track"])
}

@Test func aDoneTrackGetsNoLines() throws {
  // Its error object would give a line on a look; a done row shows none.
  let row = try onlyRow(
    after: #"{"status": "written", "error": {"stage": "tag", "message": "late"}}"#)
  #expect(row.tone == .done)
  #expect(row.reasons.isEmpty)
  #expect(try richRows(fixture("record-running.json"))[0].reasons.isEmpty)
}

@Test func aMissingPlaceholderFillsUnavailable() throws {
  let row = try onlyRow(
    after: #"""
      {"status": "written", "check": {"flags": [
        {"rule": "short"}, {"rule": 2, "detail": [1]}, {"rule": true, "detail": null},
        "a bare flag"
      ]}}
      """#)
  #expect(
    row.reasons == [
      "flagged: short (unavailable)", "flagged: 2 (unavailable)",
      "flagged: true (unavailable)", "flagged: unavailable (unavailable)",
    ])
}

@Test func aReasonPathHoldingNoObjectOrListGivesNoLine() throws {
  let row = try onlyRow(after: #"{"status": "not found", "error": "a string"}"#)
  #expect(row.reasons == ["no lyrics source had this track"])
}

@Test func reasonsPastFiveEndWithACount() throws {
  let flags = (1...7).map { #"{"rule": "r\#($0)", "detail": "d\#($0)"}"# }
  let row = try onlyRow(
    after: #"{"status": "written", "check": {"flags": ["# + flags.joined(separator: ", ")
      + "]}}")
  #expect(row.reasons.count == TrackReasons.maxLines)
  #expect(row.reasons.count == 5)
  #expect(row.reasons[0] == "flagged: r1 (d1)")
  #expect(row.reasons[3] == "flagged: r4 (d4)")
  #expect(row.reasons[4] == "and 3 more")
}

@Test func exactlyFiveLinesNeedNoCount() throws {
  let flags = (1...5).map { #"{"rule": "r\#($0)", "detail": "d"}"# }
  let row = try onlyRow(
    after: #"{"status": "written", "check": {"flags": ["# + flags.joined(separator: ", ")
      + "]}}")
  #expect(row.reasons.last == "flagged: r5 (d)")
}

@Test func aTemplateKeepsWhatIsNotAPlainPlaceholder() {
  let object = JSONValue.object(["a": .string("x"), "b_2": .number(1.5)])
  let filled = TrackReasons.fill("{a} {b_2} {A} {0} {a.b} {} {a", from: object)
  #expect(filled == "x 1.5 {A} {0} {a.b} {} {a")
}

@Test func unreachedReadsPendingWhileRunning() throws {
  let row = try richRows(fixture("record-running.json"), running: true)[2]
  #expect(row.outcome == TrackRecord.pending)
  #expect(row.outcome == "pending")
  #expect(row.tone == .neutral)
  #expect(row.reasons.isEmpty)
}

@Test func unreachedReadsNotReachedAfter() throws {
  let row = try richRows(fixture("record-running.json"))[2]
  #expect(row.outcome == TrackRecord.notReached)
}

@Test func progressCountsTheReachedTracks() throws {
  let rows = try richRows(fixture("record-running.json"), running: true)
  #expect(TrackProgress.of(rows) == TrackProgress(done: 2, total: 3))
  #expect(TrackProgress.of([]) == TrackProgress(done: 0, total: 0))
}

// The pane's bar: the progress line's own count first, then the record's tracks. A record
// whose tracks all read as reached while the run still goes on says nothing of how far.
@Test func thePanesBarFollowsTheCountThenTheTracks() throws {
  let rows = try richRows(fixture("record-running.json"), running: true)
  let reached = try richRows(fixture("record-running.json"))
  let counted = ["done": "1", "total": "4"]
  let stage = ["done": "", "total": ""]
  #expect(PaneProgress.of(reached, values: counted) == .share(0.25))
  #expect(PaneProgress.of(rows, values: nil) == .share(2.0 / 3.0))
  #expect(PaneProgress.of(reached, values: stage) == .working)
  #expect(PaneProgress.of(reached, values: nil) == .working)
  #expect(PaneProgress.of([], values: counted) == nil)
}

@Test func anEmptyReasonPathReadsFieldsDirectlyFromTheTrack() throws {
  let specText = """
    {"schema": {"field": "schema", "equals": 1}, "list": "tracks", "name": "path",
     "outcome": "status", "unreached": "status", "details": [], "look_if_nonempty": [],
     "outcomes": {"ok": "done", "error": "look"},
     "reasons": [{"path": "", "text": "{error}"}]}
    """
  let spec = try JSONDecoder().decode(TracksSpec.self, from: json(specText))
  let record = json(
    """
    {"schema": 1, "tracks": [
      {"path": "01.mp3", "status": "error", "error": "permission denied"},
      {"path": "02.mp3", "status": "error"}
    ]}
    """)
  let rows = try TrackRecord.rows(record, spec: spec).get()
  #expect(rows[0].tone == .look)
  #expect(rows[0].reasons == ["permission denied"])
  #expect(rows[1].tone == .look)
  #expect(rows[1].reasons == ["unavailable"])
}
