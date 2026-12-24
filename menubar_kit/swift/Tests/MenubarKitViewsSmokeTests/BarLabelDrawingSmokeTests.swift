// The bar label drawn to pixels: the dot's color for each kind, its place at the glyph's
// lower right corner, and the template flag and spoken words the image carries. An offscreen
// bitmap only; nothing here touches the menu bar.
import AppKit
import MenubarKitCore
import Testing

@testable import MenubarKitViews

/// The test glyph's side, in points, drawn at one pixel per point.
private let side: CGFloat = 16

/// A plain filled square standing in for a tray's mark.
@Sendable private func squareGlyph() -> NSImage {
  let image = NSImage(size: NSSize(width: side, height: side), flipped: false) { rect in
    NSColor.black.setFill()
    rect.fill()
    return true
  }
  image.isTemplate = true
  return image
}

/// The color at (`column`, `row`) of `image` drawn into a bitmap of its own size, rows
/// counted up from the bottom.
@MainActor private func pixel(of image: NSImage, column: Int, row: Int) -> NSColor? {
  guard
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: Int(image.size.width), pixelsHigh: Int(image.size.height),
      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)
  else { return nil }
  NSGraphicsContext.saveGraphicsState()
  NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
  image.draw(in: NSRect(origin: .zero, size: image.size))
  NSGraphicsContext.restoreGraphicsState()
  // The bitmap's rows run down from its top; `row` runs up from the bottom.
  return rep.colorAt(x: column, y: rep.pixelsHigh - 1 - row)?.usingColorSpace(.deviceRGB)
}

@Test(arguments: [
  (BarDot.failed, NSColor.systemRed), (.attention, .systemOrange), (.unknown, .systemGray),
  (.finding, .systemBlue), (.waiting, .systemGreen),
])
func eachDotHasItsColor(dot: BarDot, color: NSColor) {
  #expect(BarLabelDrawing.color(of: dot) == color)
}

@Test @MainActor func theDotSitsAtTheGlyphsLowerRightInItsColor() throws {
  let state = BarState(count: nil, dot: .failed)
  let image = BarLabelDrawing.image(for: state, template: squareGlyph, spoken: "words")
  let dot = try #require(pixel(of: image, column: Int(side) - 3, row: 2))
  #expect(dot.redComponent > 0.8 && dot.greenComponent < 0.5 && dot.blueComponent < 0.5)
  // The glyph's upper left is tinted the label color, never the dot's.
  let glyph = try #require(pixel(of: image, column: 2, row: Int(side) - 3))
  #expect(abs(glyph.redComponent - glyph.greenComponent) < 0.1)
}

@Test func anImageWithADotIsNoTemplateAndOneWithoutIs() {
  let plain = BarLabelDrawing.image(
    for: BarState(count: "3", dot: nil), template: squareGlyph, spoken: "a")
  let dotted = BarLabelDrawing.image(
    for: BarState(count: nil, dot: .unknown), template: squareGlyph, spoken: "b")
  #expect(plain.isTemplate && !dotted.isTemplate)
  #expect(plain.accessibilityDescription == "a" && dotted.accessibilityDescription == "b")
  // The count widens the label past the glyph; the dot alone does not.
  #expect(plain.size.width > side && dotted.size.width == side)
}
