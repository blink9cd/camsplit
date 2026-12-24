import Testing

@testable import MenubarKitCore

@Test(arguments: [WhenEmpty.hide, .message("None")])
func aSectionWithRowsShowsThemWhateverItsEmptyAnswer(whenEmpty: WhenEmpty) {
  #expect(SectionFill.decide(isEmpty: false, whenEmpty: whenEmpty) == .content)
}

@Test func anEmptySectionThatHidesIsLeftOut() {
  #expect(SectionFill.decide(isEmpty: true, whenEmpty: .hide) == .hidden)
}

@Test func anEmptySectionWithAMessageShowsThatMessage() {
  #expect(
    SectionFill.decide(isEmpty: true, whenEmpty: .message("All in Needs attention"))
      == .message("All in Needs attention"))
}
