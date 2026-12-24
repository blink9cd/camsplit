import CoreGraphics
import Testing

@testable import MenubarKitCore

/// The mark every kit tray draws, 16 points square.
private let glyph = CGSize(width: 16, height: 16)
/// A line height taller than the glyph, so the height check sees which one wins.
private let line: CGFloat = 17

@Test func noCountGivesTheGlyphAlone() {
  #expect(BarCountFit.size(glyph: glyph, countWidth: nil, lineHeight: line) == glyph)
}

@Test func aCountAddsTheGapAndItsWidthRoundedUp() {
  let size = BarCountFit.size(glyph: glyph, countWidth: 7.2, lineHeight: line)
  #expect(size == CGSize(width: 16 + BarCountFit.countGap + 8, height: line))
}

@Test func aShortCountIsNarrowerThanTheWidest() {
  let short = BarCountFit.size(glyph: glyph, countWidth: 7.2, lineHeight: line)
  let widest = BarCountFit.size(glyph: glyph, countWidth: 24.1, lineHeight: line)
  #expect(short.width < widest.width)
  #expect(widest.width == 16 + BarCountFit.countGap + 25)
}

@Test func theGlyphSetsTheHeightWhenItIsTaller() {
  let size = BarCountFit.size(glyph: glyph, countWidth: 7, lineHeight: 12)
  #expect(size.height == glyph.height)
}

@Test func theCountSitsAfterTheGlyphAndTheGap() {
  let rect = BarCountFit.countRect(
    in: CGRect(x: 0, y: 0, width: 27, height: 17),
    glyph: CGRect(x: 0, y: 0.5, width: 16, height: 16), countWidth: 7.2, lineHeight: 17)
  #expect(rect == CGRect(x: 16 + BarCountFit.countGap, y: 0, width: 8, height: 17))
}
