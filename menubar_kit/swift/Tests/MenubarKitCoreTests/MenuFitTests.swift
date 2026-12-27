import Testing

@testable import MenubarKitCore

@Test(arguments: [
  (670.0, 3, 130.0), (799, 3, 130.0), (800, 5, 150.0), (1100, 5, 150.0), (1101, 8, 180.0),
  (2000, 8, 180.0),
])
func aTallerScreenShowsMoreRows(height: Double, rows: Int, sectionHeight: Double) {
  let fit = MenuFit(screenHeight: height)
  #expect(fit.rowsShown == rows && fit.sectionScrollHeight == sectionHeight)
}

@Test(arguments: [nil, 0, -5] as [Double?])
func aScreenNotKnownYetShowsTheFewestRowsAndCutsNoHeight(height: Double?) {
  let fit = MenuFit(screenHeight: height)
  #expect(fit.rowsShown == 3 && fit == .unknown)
  #expect(fit.sectionScrollHeight == 130)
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

@Test func aBoundedSubListUsesFoldHeightOrItsOwnLimitBeforeScrolling() {
  let fit = MenuFit(screenHeight: 670)
  #expect(fit.boundedHeight(content: 100) == 100 && !fit.boundedScrolls(content: 100))
  #expect(fit.boundedHeight(content: 500) == fit.foldHeight && fit.boundedScrolls(content: 500))
  #expect(!fit.boundedScrolls(content: fit.foldHeight))
  #expect(fit.boundedHeight(content: 180, limit: 150) == 150)
  #expect(fit.boundedScrolls(content: 180, limit: 150))
  #expect(fit.boundedHeight(content: 120, limit: 150) == 120)
  #expect(!fit.boundedScrolls(content: 120, limit: 150))
}

@Test func scrollEdgesReportOffScreenContentAtTopMiddleBottomAndFit() {
  let fits = ScrollEdges(contentMinY: 0, contentHeight: 120, viewportHeight: 150)
  #expect(!fits.above && !fits.below)
  let nearFit = ScrollEdges(contentMinY: 0, contentHeight: 150.5, viewportHeight: 150)
  #expect(!nearFit.above && !nearFit.below)
  let top = ScrollEdges(contentMinY: 0, contentHeight: 300, viewportHeight: 150)
  #expect(!top.above && top.below)
  let middle = ScrollEdges(contentMinY: -60, contentHeight: 300, viewportHeight: 150)
  #expect(middle.above && middle.below)
  let bottom = ScrollEdges(contentMinY: -150, contentHeight: 300, viewportHeight: 150)
  #expect(bottom.above && !bottom.below)
  let nearTop = ScrollEdges(contentMinY: -0.5, contentHeight: 300, viewportHeight: 150)
  #expect(!nearTop.above && nearTop.below)
  let nearBottom = ScrollEdges(contentMinY: -149.5, contentHeight: 300, viewportHeight: 150)
  #expect(nearBottom.above && !nearBottom.below)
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
