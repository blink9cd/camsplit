import Testing

@testable import MenubarKitCore

@Test(arguments: [
  (670.0, 3), (799, 3), (800, 5), (1100, 5), (1101, 8), (2000, 8),
])
func aTallerScreenShowsMoreRows(height: Double, rows: Int) {
  #expect(MenuFit(screenHeight: height).rowsShown == rows)
}

@Test(arguments: [nil, 0, -5] as [Double?])
func aScreenNotKnownYetShowsTheFewestRowsAndCutsNoHeight(height: Double?) {
  let fit = MenuFit(screenHeight: height)
  #expect(fit.rowsShown == 3 && fit == .unknown)
  #expect(fit.menuHeight(content: 5000) == 5000)
  #expect(fit.foldHeight > 100)
}

@Test func theMenuIsItsContentsHeightUntilTheScreenRunsOut() {
  let fit = MenuFit(screenHeight: 670)
  #expect(fit.menuHeight(content: 400) == 400 && !fit.scrolls(content: 400))
  let tallest = fit.menuHeight(content: 900)
  #expect(tallest < 670 && tallest > 640 && fit.scrolls(content: 900))
  #expect(!fit.scrolls(content: tallest))
}

@Test func anOpenFoldTakesAShareOfTheScreen() {
  let small = MenuFit(screenHeight: 670)
  #expect(small.foldHeight > 150 && small.foldHeight < 335)
  #expect(MenuFit(screenHeight: 1300).foldHeight > small.foldHeight)
}

/// The lights of `rows`, each a name's first letter: f failed, a attention, g good.
private func light(_ name: String) -> Light {
  ["f": .failed, "a": .attention, "u": .unknown, "b": .finding][name.prefix(1)] ?? .good
}

@Test func theWorstRowsShowAndEveryRowKeepsItsPlace() {
  let split = CappedSplit(["g1", "a1", "b1", "f1", "a2", "a3"], limit: 3, light: light)
  #expect(split.shown == ["a1", "f1", "a2"])
  #expect(split.folded == ["g1", "b1", "a3"])
}

@Test func anAcknowledgedProblemNeverFoldsALiveOneAway() {
  // Three quiet ones keep their orange and red lights in place, and one live one follows.
  let split = CappedSplit(
    ["f-quiet", "a-quiet", "a2-quiet", "a", "g"], limit: 3, light: light
  ) { $0.hasSuffix("quiet") }
  #expect(split.shown == ["f-quiet", "a-quiet", "a"])
  #expect(split.folded == ["a2-quiet", "g"])
}

@Test func withNoLightTheFirstRowsShow() {
  let split = CappedSplit([1, 2, 3, 4, 5], limit: 3)
  #expect(split.shown == [1, 2, 3] && split.folded == [4, 5])
}

@Test func aLoneLeftoverRowIsShownSinceItsFoldWouldTakeItsRoom() {
  #expect(CappedSplit([1, 2, 3], limit: 3).folded.isEmpty)
  let four = CappedSplit([1, 2, 3, 4], limit: 3)
  #expect(four.shown == [1, 2, 3, 4] && four.folded.isEmpty)
}

@Test func rowsAlwaysFoldedFollowTheRestAndLeaveNoRoomForALoneRow() {
  let split = CappedSplit([1, 2, 3, 4], alwaysFolded: [9], limit: 3)
  #expect(split.shown == [1, 2, 3] && split.folded == [4, 9])
  let few = CappedSplit([1], alwaysFolded: [9], limit: 3)
  #expect(few.shown == [1] && few.folded == [9])
}

@Test func acknowledgeAllSaysHowManyItTakes() {
  #expect(MenuWords.acknowledgeAll(9) == "Acknowledge all (9)")
}
