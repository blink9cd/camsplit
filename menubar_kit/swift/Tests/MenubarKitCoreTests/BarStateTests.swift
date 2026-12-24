import Testing

@testable import MenubarKitCore

@Test func noProblemsShowsNoCountAndNoDot() {
  #expect(BarState(problems: 0, worst: nil) == BarState(count: nil, dot: nil))
}

@Test func aFailureWinsTheDot() {
  #expect(BarState(problems: 3, worst: .failed).dot == .failed)
}

@Test func overNinetyNineReadsNinetyNinePlus() {
  #expect(BarState(problems: 140, worst: .attention).count == "99+")
}

@Test func offGoodAndWaitingNeverLightTheDot() {
  // Not `BarDot.waiting`, which is a tray's own green dot for work waiting for review.
  #expect(BarState(problems: 0, worst: .waiting).dot == nil)
  #expect(BarState(problems: 0, worst: .off).dot == nil)
  #expect(BarState(problems: 0, worst: .good).dot == nil)
}

@Test(arguments: [(1, "1"), (99, "99"), (100, "99+")])
func theCountIsTheNumberUpToTheCap(problems: Int, text: String) {
  #expect(BarState(problems: problems, worst: nil).count == text)
}

@Test(arguments: [
  (Light.attention, BarDot.attention), (.unknown, .unknown), (.finding, .finding),
])
func eachProblemLightMapsToItsDot(light: Light, dot: BarDot) {
  #expect(BarState(problems: 1, worst: light).dot == dot)
}
