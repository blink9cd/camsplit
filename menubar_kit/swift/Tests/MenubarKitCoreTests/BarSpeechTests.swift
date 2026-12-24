import Testing

@testable import MenubarKitCore

/// A phrase in the shape the trays pass: a singular and a plural.
private let triage = CountPhrase(singular: "needs triage", plural: "need triage")

@Test func aBareOneTakesTheSingular() {
  let state = BarState(count: "1", dot: .attention)
  #expect(
    BarSpeech.describe(app: "Crashwarden", state: state, phrase: triage)
      == "Crashwarden: 1 needs triage")
}

@Test(arguments: ["2", "42", "99", "99+"])
func everyOtherCountTakesThePlural(count: String) {
  let state = BarState(count: count, dot: nil)
  #expect(
    BarSpeech.describe(app: "Crashwarden", state: state, phrase: triage)
      == "Crashwarden: \(count) need triage")
}

@Test(arguments: [BarDot.attention, .failed, .unknown, .finding, .waiting])
func aCountIsSpokenWhateverTheDot(dot: BarDot) {
  let state = BarState(count: "3", dot: dot)
  #expect(
    BarSpeech.describe(app: "Watchpost", state: state, phrase: triage)
      == "Watchpost: 3 need triage")
}

@Test(arguments: [
  (BarDot?.none, "all clear"),
  (.attention, "something needs a look"),
  (.unknown, "something cannot be judged"),
  (.failed, "something failed"),
  (.finding, "something was found"),
  (.waiting, "something is waiting"),
])
func withNoCountTheDotIsSpoken(dot: BarDot?, words: String) {
  let state = BarState(count: nil, dot: dot)
  #expect(
    BarSpeech.describe(app: "Fuzzwarden", state: state, phrase: triage)
      == "Fuzzwarden: \(words)")
}

@Test func aPhrasePicksItsFormByTheCountShown() {
  #expect(triage.form(for: "1") == "needs triage")
  #expect(triage.form(for: "01") == "need triage")
  #expect(triage.form(for: "99+") == "need triage")
}
