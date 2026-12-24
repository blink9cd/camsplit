import Testing

@testable import DockCore

// The pane's button row keeps every button at its full width and wraps to a new line when
// the pane is too narrow, so no label is cut off.

@Test func everyButtonFitsOnOneLineWhenThereIsRoom() {
  let lines = RowWrap.lines(widths: [120, 80, 130], available: 400, spacing: 8)
  #expect(lines == [[0, 1, 2]])
}

@Test func aButtonThatWouldOverflowStartsTheNextLine() {
  let lines = RowWrap.lines(widths: [120, 80, 130, 70, 90], available: 350, spacing: 8)
  #expect(lines == [[0, 1, 2], [3, 4]])
}

@Test func theSpacingCountsOnlyBetweenButtons() {
  // 100 + 8 + 100 is exactly 208, so both fit; one point less and the second wraps.
  #expect(RowWrap.lines(widths: [100, 100], available: 208, spacing: 8) == [[0, 1]])
  #expect(RowWrap.lines(widths: [100, 100], available: 207, spacing: 8) == [[0], [1]])
}

@Test func aButtonWiderThanThePaneGetsALineOfItsOwn() {
  let lines = RowWrap.lines(widths: [50, 300, 50], available: 200, spacing: 8)
  #expect(lines == [[0], [1], [2]])
}

@Test func noButtonsMeanNoLines() {
  #expect(RowWrap.lines(widths: [], available: 200, spacing: 8).isEmpty)
}
