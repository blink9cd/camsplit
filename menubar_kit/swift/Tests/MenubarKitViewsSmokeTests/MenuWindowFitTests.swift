import CoreGraphics
import Testing

@testable import MenubarKitViews

/// A window-style menu grows to fit its content but never shrinks on its own, so a section
/// that gets shorter (fewer rows) would leave blank space at its bottom. The fitted
/// frame takes the new height and keeps the top edge, where the menu hangs from the menu bar.
@Test func aShorterMenuKeepsItsTopEdge() {
  let old = CGRect(x: 40, y: 300, width: 320, height: 500)
  let fitted = MenuWindowRef.topAnchored(old, height: 380)
  #expect(fitted == CGRect(x: 40, y: 420, width: 320, height: 380))
  #expect(fitted.maxY == old.maxY)
}

@Test func aTallerMenuKeepsItsTopEdge() {
  let old = CGRect(x: 40, y: 420, width: 320, height: 380)
  let fitted = MenuWindowRef.topAnchored(old, height: 500)
  #expect(fitted == CGRect(x: 40, y: 300, width: 320, height: 500))
}
