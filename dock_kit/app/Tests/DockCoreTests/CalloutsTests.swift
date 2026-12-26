import Foundation
import Testing

@testable import DockCore

// The lines saying what a run left to review: which show for a row's values, how each
// text is filled from those values and the run's record, and on which rows they show.

private let newestRun = "00000001765180000009-00000009"

/// One callout as the status carries it, *extra* its optional keys, each led by a comma.
private func callout(
  _ text: String, field: String = "square", above: Int = 0, tone: String = "review",
  extra: String = ""
) throws -> CalloutSpec {
  let printed =
    #"{"field": "\#(field)", "above": \#(above), "tone": "\#(tone)", "text": "\#(text)"\#(extra)}"#
  return try JSONDecoder().decode(CalloutSpec.self, from: json(printed))
}

/// The one callout with *text* shown for *values* and *record*, or nil when it is not.
private func filled(
  _ text: String, values: [String: String] = ["square": "1"], record: String? = nil,
  extra: String = ""
) throws -> String? {
  let loaded = try record.map { try TrackRecord.document(json($0)).get() }
  let shown = Callouts.evaluate(
    specs: [try callout(text, extra: extra)], values: values, record: loaded)
  return shown.first?.text
}

@Test func aCalloutDecodesWithAndWithoutItsOptionalKeys() throws {
  let whole = try callout(
    "t", above: 2, tone: "info", extra: #", "fallback_text": "f", "action": "fix""#)
  #expect(whole.field == "square")
  #expect(whole.above == 2)
  #expect(whole.tone == .info)
  #expect(whole.text == "t")
  #expect(whole.fallbackText == "f")
  #expect(whole.action == "fix")
  let bare = try JSONDecoder().decode(
    CalloutSpec.self, from: json(#"{"field": "n", "tone": "review", "text": "t"}"#))
  #expect(bare.above == 0)
  #expect(bare.tone == .review)
  #expect(bare.fallbackText == nil)
  #expect(bare.action == nil)
}

@Test func aToneThisAppDoesNotKnowReadsAsAQuietHint() throws {
  #expect(try callout("t", tone: "urgent").tone == .info)
}

@Test func aCalloutShowsOnlyWhenItsFieldExceedsItsBound() throws {
  let specs = [
    try callout("zero", field: "zero"),
    try callout("one", field: "one", extra: #", "action": "a""#),
    try callout("at", field: "two", above: 2), try callout("over", field: "two", above: 1),
    try callout("missing", field: "gone"), try callout("text", field: "text"),
    try callout("huge", field: "huge"), try callout("below", field: "below"),
  ]
  let values = [
    "zero": "0", "one": "1", "two": "2", "text": "many", "below": "-1",
    "huge": "99999999999999999999999999",
  ]
  #expect(
    Callouts.evaluate(specs: specs, values: values, record: nil) == [
      ShownCallout(tone: .review, text: "one", action: "a"),
      ShownCallout(tone: .review, text: "over", action: nil),
    ])
}

@Test func aTextTakesTheRowsValuesAndCountWords() throws {
  let text = "{square} {square:error|errors}: see below"
  #expect(try filled(text) == "1 error: see below")
  #expect(try filled(text, values: ["square": "3"]) == "3 errors: see below")
  // A value that is no whole number takes the plural, as the summary's own template does.
  #expect(try filled("{n:one|many}", values: ["square": "1", "n": "few"]) == "many")
  #expect(try filled("{square:}") == "1")
}

@Test func doubledBracesAreLiteralAsInTheSummary() throws {
  #expect(try filled("{{square}} is {square}, {{{square}}}") == "{square} is 1, {1}")
}

@Test func aTextTakesPlainFieldsAtTheTopOfTheRecord() throws {
  let record = #"{"off_text": "1%", "n": 2, "big": 1e300, "flag": true, "square": "record"}"#
  #expect(
    try filled("{off_text} {n} {flag} {big}", record: record) == "1% 2 true 1e+300")
  // The row's own value wins over a record field of the same name.
  #expect(try filled("{square}", record: record) == "1")
}

@Test func aFieldTheRecordLacksShowsTheFallback() throws {
  let extra = #", "fallback_text": "{square} off: fix it""#
  let text = "Off by {off_text}: fix it"
  #expect(try filled(text, record: #"{"off_text": "2%"}"#, extra: extra) == "Off by 2%: fix it")
  for record in [
    nil, "{}", #"{"off_text": null}"#, #"{"off_text": ["2%"]}"#, #"{"off_text": {"a": 1}}"#,
  ] {
    #expect(try filled(text, record: record, extra: extra) == "1 off: fix it", "\(record ?? "")")
  }
  // A field name is one plain key, never a path into the record.
  #expect(try filled("{a.b}", record: #"{"a": {"b": "x"}}"#, extra: extra) == "1 off: fix it")
}

@Test(
  arguments: [
    "{gone}", "{gone:one|many}", "{off:one|many}", "{square:one}", "{square:one|two|three}",
    "{square:|many}", "{square!r}", "{}", "open {square", "shut square}",
  ])
func aTextThatCannotBeFilledIsNeverShownRaw(text: String) throws {
  let record = #"{"off": "1"}"#
  #expect(try filled(text, record: record) == nil)
  #expect(try filled(text, record: record, extra: #", "fallback_text": "{gone}""#) == nil)
}

@Test func aFallbackNeverReadsTheRecord() throws {
  let extra = #", "fallback_text": "{off}""#
  #expect(try filled("{gone}", record: #"{"off": "1"}"#, extra: extra) == nil)
}

@Test func aFilledValueIsNeverFilledAgain() throws {
  let record = #"{"off": "{square} {gone} {{x}}"}"#
  #expect(try filled("Off {off}, {square}", record: record) == "Off {square} {gone} {{x}}, 1")
  #expect(try filled("{square}", values: ["square": "+1", "a": "{square}"]) == "+1")
}

// Which rows show them: a finished row that is its item's newest run, by its own action.

/// The history fixture with one callout on its run action, about its rows' `look` count.
private func calloutStatus(clearing cleared: String = "[]") throws -> StatusDocument {
  let declared =
    #""callouts": [{"field": "flagged", "above": 0, "tone": "review", "#
    + #""text": "{flagged} to review at {off}", "fallback_text": "{flagged} to review"}]"#
  let text = try fixtureText("status-pictures.json")
    .replacingOccurrences(of: #""values": {"undone": "0"}"#, with: #""values": {"flagged": "2"}"#)
    .replacingOccurrences(of: #"{"name": "run","#, with: #"{"name": "run", \#(declared),"#)
    .replacingOccurrences(
      of: #""format": 1,"#, with: #""format": 1, "cleared_items": \#(cleared),"#)
  return try StatusDecode.decode(json(text)).get()
}

@Test func aNewestFinishedRowShowsItsActionsCallouts() throws {
  let detail = try #require(RunDetails.detail(jobID: newestRun, in: try calloutStatus()))
  #expect(
    detail.callouts(loaded: .object(["off": .string("1%")]))
      == [ShownCallout(tone: .review, text: "2 to review at 1%", action: nil)])
  #expect(detail.callouts(loaded: nil).map(\.text) == ["2 to review"])
}

@Test func aClearedItemsRowShowsNoCallouts() throws {
  let status = try calloutStatus(clearing: #"["/music/Album D"]"#)
  let detail = try #require(RunDetails.detail(jobID: newestRun, in: status))
  #expect(detail.itemCleared)
  #expect(detail.callouts(loaded: nil).isEmpty)
}

@Test func anOlderRowShowsNoCallouts() throws {
  let text = try fixtureText("status-pictures.json")
    .replacingOccurrences(of: "/music/Album A", with: "/music/Album D")
    .replacingOccurrences(
      of: #"{"name": "run","#,
      with: #"{"name": "run", "callouts": [{"field": "undone", "above": -1, "#
        + #""tone": "info", "text": "t"}],"#)
  let status = try StatusDecode.decode(json(text)).get()
  let detail = try #require(RunDetails.detail(jobID: newestRun, in: status))
  #expect(detail.hasNewerJob)
  #expect(detail.callouts(loaded: nil).isEmpty)
}

@Test func aRowWithNoDeclaredCalloutsShowsNone() throws {
  let running = try statusFixture("status-running.json")
  let job = try #require(running.running)
  #expect(
    try #require(RunDetails.detail(jobID: job.jobID, in: running)).callouts(loaded: nil).isEmpty)
  let history = try statusFixture("status-pictures.json")
  #expect(
    try #require(RunDetails.detail(jobID: newestRun, in: history)).callouts(loaded: nil).isEmpty)
}

@Test func runErrorsBecomeReviewCalloutsWithNoAction() {
  #expect(Callouts.forRunErrors([]).isEmpty)
  #expect(
    Callouts.forRunErrors(["tags: disk full", "art: timeout"]) == [
      ShownCallout(tone: .review, text: "tags: disk full", action: nil),
      ShownCallout(tone: .review, text: "art: timeout", action: nil),
    ])
}
