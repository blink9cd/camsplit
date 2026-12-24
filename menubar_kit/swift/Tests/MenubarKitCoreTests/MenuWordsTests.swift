import Testing

@testable import MenubarKitCore

@Test(arguments: [(1, "1 more on the page"), (3, "3 more on the page")])
func theOverflowNoteCountsWhatOnlyThePageShows(count: Int, text: String) {
  #expect(MenuWords.moreOnPage(count) == text)
}

@Test func aFoldWithNoNounReadsAsACountAlone() {
  #expect(MenuWords.more(3) == "3 more")
  #expect(MenuWords.more(3, noun: nil) == "3 more")
}

@Test func aFoldWithANounNamesWhatItHolds() {
  #expect(MenuWords.more(3, noun: "healthy") == "3 more healthy")
}

@Test func aMissingPageReadsNoPageYet() {
  #expect(MenuWords.noPageYet == "no page yet")
  #expect(MenuWords.pageTrailing(hasPage: false) == "no page yet")
}

@Test func aPageThatExistsTakesNoTrailingWord() {
  #expect(MenuWords.pageTrailing(hasPage: true) == nil)
}

@Test func aSwitchSaysSoOnlyWhileItsCommandRuns() {
  #expect(MenuWords.switchTrailing(pending: true) == "switching…")
  #expect(MenuWords.switchTrailing(pending: false) == nil)
}

@Test(arguments: [(Character("q"), "⌘Q"), (",", "⌘,"), ("R", "⌘R")])
func aShortcutReadsAsTheCommandMarkAndItsKey(key: Character, label: String) {
  #expect(MenuWords.shortcutLabel(key) == label)
}

@Test func theAcknowledgeWordsReadAlikeInEveryTray() {
  #expect(MenuWords.acknowledge == "Acknowledge")
  #expect(MenuWords.undo == "Undo")
  #expect(MenuWords.acknowledged(3) == "Acknowledged (3)")
  #expect(MenuWords.acknowledgeHelp.hasPrefix("Acknowledge: "))
  #expect(MenuWords.undoHelp.hasPrefix("Undo: "))
}

@Test func aRowsButtonsAreSpokenWithTheRowsName() {
  #expect(MenuWords.acknowledgeLabel("Gate tree sweep") == "Acknowledge Gate tree sweep")
  #expect(MenuWords.undoLabel("Gate tree sweep") == "Undo acknowledging Gate tree sweep")
  #expect(MenuWords.actionLabel("Run again", "Gate tree sweep") == "Run again, Gate tree sweep")
  #expect(MenuWords.acknowledgedValue == "acknowledged")
}
