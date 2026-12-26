import Foundation
import Testing

@testable import DockCore

// A run record read through the tracks section: every row of the "what the window meets"
// table, from a record shaped like a lyrics tool's (`schema` 1, `tracks[].path`, `after`
// null or holding `status`, `source`, `kind`, and `check.flags`).

/// The record fixture's rows; a refused record fails the test.
private func fixtureRows() throws -> [TrackRow] {
  try TrackRecord.rows(fixture("record.json"), spec: tracksFixture()).get()
}

@Test func aWrittenTrackIsDoneWithItsDetails() throws {
  let row = try fixtureRows()[0]
  #expect(row.id == 0)
  #expect(row.name == "01 Morning Ferry.mp3")
  #expect(row.outcome == "written")
  #expect(row.tone == .done)
  #expect(row.details == ["provider-a", "synced"])
}

@Test func aNullDetailIsBlankAndAQuietOutcomeIsQuiet() throws {
  let row = try fixtureRows()[1]
  #expect(row.tone == .quiet)
  #expect(row.details == ["", "plain"])
}

@Test func aNonEmptyFlagListMarksTheTrackForALook() throws {
  let row = try fixtureRows()[2]
  #expect(row.outcome == "written")
  #expect(row.tone == .look)
}

@Test func anUnknownOutcomeIsShownVerbatimInTheNeutralTone() throws {
  let row = try fixtureRows()[3]
  #expect(row.outcome == "kept existing")
  #expect(row.tone == .neutral)
  // A whole number reads as one.
  #expect(row.details == ["file", "2"])
}

@Test func aNullAfterIsNotReached() throws {
  let row = try fixtureRows()[4]
  #expect(row.name == "05 Long Way Round.mp3")
  #expect(row.outcome == TrackRecord.notReached)
  #expect(row.tone == .neutral)
  #expect(row.details == ["", ""])
}

@Test func aMissingNameOrAWronglyTypedDetailIsUnavailableInThatCellOnly() throws {
  let row = try fixtureRows()[5]
  #expect(row.name == TrackRecord.unavailable)
  #expect(row.outcome == "not found")
  #expect(row.tone == .look)
  #expect(row.details == [TrackRecord.unavailable, "true"])
}

@Test func aSpecWithNoReasonsOrNotesGivesALookNoLines() throws {
  let row = try fixtureRows()[5]
  #expect(row.tone == .look)
  #expect(row.reasons.isEmpty)
}

@Test func aWronglyTypedOutcomeIsUnavailable() throws {
  let row = try fixtureRows()[6]
  #expect(row.name == "07 Last Light.mp3")
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.tone == .unavailable)
  #expect(row.details == ["provider-a", "1.5"])
}

@Test func aTrackThatIsNotAnObjectIsUnavailableThroughout() throws {
  let row = try fixtureRows()[7]
  #expect(row.id == 7)
  #expect(row.name == TrackRecord.unavailable)
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.tone == .unavailable)
  #expect(row.details == [TrackRecord.unavailable, TrackRecord.unavailable])
}

@Test func aMissingUnreachedFieldLeavesTheOutcomeToSpeak() throws {
  let record = json(#"{"schema": 1, "tracks": [{"path": "a.mp3"}]}"#)
  let row = try #require(try TrackRecord.rows(record, spec: tracksFixture()).get().first)
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.details == [TrackRecord.unavailable, TrackRecord.unavailable])
}

@Test func anotherSchemaIsUnavailableNamingTheFormat() throws {
  let result = TrackRecord.rows(try fixture("record-schema2.json"), spec: try tracksFixture())
  #expect(result.failure == .format("2"))
  #expect(result.failure?.message == "unavailable: record format 2")
}

@Test func aSchemaOfAnotherTypeOrNoneIsNamedToo() throws {
  let spec = try tracksFixture()
  let text = TrackRecord.rows(json(#"{"schema": "one", "tracks": []}"#), spec: spec)
  #expect(text.failure?.message == "unavailable: record format one")
  let none = TrackRecord.rows(json(#"{"tracks": []}"#), spec: spec)
  #expect(none.failure?.message == "unavailable: record format none")
  let nested = TrackRecord.rows(json(#"{"schema": [1], "tracks": []}"#), spec: spec)
  #expect(nested.failure?.message == "unavailable: record format [1]")
}

@Test func aRecordThatIsNotJSONIsUnavailable() throws {
  let result = TrackRecord.rows(try fixture("record-not-json.txt"), spec: try tracksFixture())
  #expect(result.failure == .unreadable)
  #expect(result.failure?.message == "unavailable")
}

@Test func aRecordThatIsNotAnObjectIsUnavailable() throws {
  let result = TrackRecord.rows(json("[1]"), spec: try tracksFixture())
  #expect(result.failure == .unreadable)
}

@Test func anOversizedRecordIsUnavailableBeforeItIsParsed() throws {
  let big = Data(repeating: 0x20, count: TrackRecord.maxBytes + 1)
  let result = TrackRecord.rows(big, spec: try tracksFixture())
  #expect(result.failure == .tooLarge)
  #expect(result.failure?.message == "unavailable")
}

@Test func aMissingListIsUnavailable() throws {
  let result = TrackRecord.rows(json(#"{"schema": 1, "tracks": {}}"#), spec: try tracksFixture())
  #expect(result.failure == .missingList)
  #expect(result.failure?.message == "unavailable")
}

@Test func anEmptyListHasNoRows() throws {
  let rows = try TrackRecord.rows(json(#"{"schema": 1, "tracks": []}"#), spec: tracksFixture())
  #expect(try rows.get().isEmpty)
}

@Test func aFlagPathThatIsMissingOrNotAListMarksNothing() throws {
  let record = json(
    """
    {"schema": 1, "tracks": [
      {"path": "a.mp3", "after": {"status": "written", "source": "s", "kind": "k"}},
      {"path": "b.mp3", "after": {"status": "written", "source": "s", "kind": "k",
                                  "check": {"flags": "short"}}}
    ]}
    """)
  let rows = try TrackRecord.rows(record, spec: tracksFixture()).get()
  #expect(rows.map(\.tone) == [.done, .done])
}

// What a run changed: each done track's own lines, and the notes about the run as a whole.

/// The history fixture's tracks section, reading `after.changes` and `notes` too.
private func changesFixture() throws -> TracksSpec {
  let text = try fixtureText("status-history.json").replacingOccurrences(
    of: #""tracks": {"#,
    with: #""tracks": {"changes": "after.changes", "run_notes": "notes", "#)
  return try #require(try StatusDecode.decode(json(text)).get().tracks)
}

/// The only row of a record whose track has *changes*, a JSON text, and *status*.
private func changedRow(
  _ changes: String, status: String = "written", flags: String = "[]", spec: TracksSpec? = nil
) throws -> TrackRow {
  let record = json(
    #"{"schema": 1, "tracks": [{"path": "a.mp3", "after": {"status": "\#(status)", "#
      + #""check": {"flags": \#(flags)}, "changes": \#(changes)}}]}"#)
  let rows = try TrackRecord.rows(record, spec: spec ?? changesFixture()).get()
  return try #require(rows.first)
}

@Test func theChangesAndNotesPathsAreOptional() throws {
  let spec = try changesFixture()
  #expect(spec.changesField == "after.changes")
  #expect(spec.runNotesField == "notes")
  let plain = try tracksFixture()
  #expect(plain.changesField == nil)
  #expect(plain.runNotesField == nil)
  #expect(try changedRow(#"["Title"]"#, spec: plain).changes.isEmpty)
}

@Test func aDoneTrackListsItsChanges() throws {
  let row = try changedRow(#"["Title: A to B", "cover metadata stripped"]"#)
  #expect(row.tone == .done)
  #expect(row.changes == ["Title: A to B", "cover metadata stripped"])
  #expect(row.reasons.isEmpty)
}

@Test func onlyADoneTrackListsItsChanges() throws {
  #expect(try changedRow(#"["Title"]"#, status: "kept existing").changes.isEmpty)
  let flagged = try changedRow(#"["Title"]"#, flags: #"["short"]"#)
  #expect(flagged.tone == .look)
  #expect(flagged.changes.isEmpty)
}

@Test func anOverrideToDoneListsItsChangesToo() throws {
  let text = try fixtureText("status-running.json")
    .replacingOccurrences(of: #""tone": "quiet"}"#, with: #""tone": "done"}"#)
    .replacingOccurrences(of: #""tracks": {"#, with: #""tracks": {"changes": "changes", "#)
  let spec = try #require(try StatusDecode.decode(json(text)).get().tracks)
  let record = json(
    #"{"schema": 1, "tracks": [{"path": "a.mp3", "changes": ["Title"], "#
      + #""after": {"error": {"exc_type": "KeyboardInterrupt"}}}]}"#)
  let row = try #require(try TrackRecord.rows(record, spec: spec).get().first)
  #expect(row.tone == .done)
  #expect(row.changes == ["Title"])
}

@Test func changesPastFiveEndWithACount() throws {
  let list = { (count: Int) in
    "[" + (1...count).map { "\"c\($0)\"" }.joined(separator: ", ") + "]"
  }
  #expect(try changedRow(list(5)).changes == ["c1", "c2", "c3", "c4", "c5"])
  #expect(try changedRow(list(7)).changes == ["c1", "c2", "c3", "c4", "and 3 more"])
}

@Test func changesOfAnotherShapeNeverHideTheRow() throws {
  for text in ["null", "7", #""Title""#, "{}", "[]"] {
    let row = try changedRow(text)
    #expect(row.outcome == "written", "\(text)")
    #expect(row.changes.isEmpty, "\(text)")
  }
  #expect(
    try changedRow(#"["Title", 1e300, null, ["x"]]"#).changes
      == ["Title", "1e+300", "unavailable", "unavailable"])
}

/// The run notes of a record holding *notes*, a JSON text, read as format *schema*.
private func notes(_ text: String, schema: Int = 1) throws -> [String] {
  let record = try TrackRecord.document(
    json(#"{"schema": \#(schema), "notes": \#(text), "tracks": []}"#)
  ).get()
  return TrackRecord.runNotes(record, spec: try changesFixture())
}

@Test func theRunsNotesAreReadFromTheRecordsTop() throws {
  #expect(try notes(#"["wrote folder.jpg", 3]"#) == ["wrote folder.jpg", "3"])
  #expect(try notes("[]").isEmpty)
  #expect(try notes(#""wrote folder.jpg""#).isEmpty)
}

@Test func aLongListOfNotesIsCappedAsARowsChangesAre() throws {
  let five = #"["a", "b", "c", "d", "e"]"#
  #expect(try notes(five) == ["a", "b", "c", "d", "e"])
  let nine = #"["a", "b", "c", "d", "e", "f", "g", "h", "i"]"#
  #expect(try notes(nine) == ["a", "b", "c", "d", "and 5 more"])
}

@Test func noNotesAreReadWithoutAPathOrFromAnotherFormat() throws {
  let record = try TrackRecord.document(json(#"{"schema": 1, "notes": ["a"]}"#)).get()
  #expect(TrackRecord.runNotes(record, spec: try tracksFixture()).isEmpty)
  #expect(TrackRecord.runNotes(record, spec: try changesFixture()) == ["a"])
  #expect(try notes(#"["a"]"#, schema: 2).isEmpty)
}

@Test func theRunsErrorsAreReadFromTheRecordsTopAndCapped() throws {
  let text = try fixtureText("status-history.json").replacingOccurrences(
    of: #""tracks": {"#,
    with: #""tracks": {"run_errors": "step_errors", "#)
  let spec = try #require(try StatusDecode.decode(json(text)).get().tracks)
  #expect(spec.runErrorsField == "step_errors")

  let record = try TrackRecord.document(
    json(#"{"schema": 1, "step_errors": ["tags: disk full", "art: timeout"], "tracks": []}"#)
  ).get()
  #expect(TrackRecord.runErrors(record, spec: spec) == ["tags: disk full", "art: timeout"])
  #expect(TrackRecord.runErrors(record, spec: try tracksFixture()).isEmpty)

  let wrongSchema = try TrackRecord.document(
    json(#"{"schema": 2, "step_errors": ["tags: disk full"], "tracks": []}"#)
  ).get()
  #expect(TrackRecord.runErrors(wrongSchema, spec: spec).isEmpty)

  let many = try TrackRecord.document(
    json(#"{"schema": 1, "step_errors": ["e1", "e2", "e3", "e4", "e5", "e6"], "tracks": []}"#)
  ).get()
  #expect(TrackRecord.runErrors(many, spec: spec) == ["e1", "e2", "e3", "e4", "and 2 more"])
}
