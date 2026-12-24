import Testing

@testable import DockCore

// When the pane moves to another run: whole, never a part at a time.

@Test func anotherRunWaitsUntilItsRecordAndPicturesAreRead() {
  for (record, pictures) in [(false, false), (true, false), (false, true)] {
    #expect(
      PaneSwap.next(
        shown: "a", selection: "b", recordRead: record, picturesRead: pictures, late: false)
        == .keep)
  }
  #expect(
    PaneSwap.next(shown: "a", selection: "b", recordRead: true, picturesRead: true, late: false)
      == .all)
}

@Test func anotherRunThatTakesTooLongShowsWhatItHas() {
  #expect(
    PaneSwap.next(shown: "a", selection: "b", recordRead: false, picturesRead: false, late: true)
      == .all)
}

@Test func theRunOnShowKeepsItsRowsWhileItsRecordIsReadAgain() {
  #expect(
    PaneSwap.next(shown: "a", selection: "a", recordRead: false, picturesRead: true, late: false)
      == .header)
  // Its pictures are not waited for, so a running run's rows are never held up by them.
  #expect(
    PaneSwap.next(shown: "a", selection: "a", recordRead: true, picturesRead: false, late: false)
      == .all)
}

@Test func anEmptyPaneShowsTheRunsHeaderAtOnce() {
  #expect(
    PaneSwap.next(shown: nil, selection: "a", recordRead: false, picturesRead: false, late: false)
      == .header)
  #expect(
    PaneSwap.next(shown: nil, selection: "a", recordRead: true, picturesRead: false, late: false)
      == .all)
}
