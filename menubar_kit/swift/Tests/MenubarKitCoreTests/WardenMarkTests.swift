import CoreGraphics
import Testing

@testable import MenubarKitCore

// Each value below pins one of the family's frame constants, written out by hand, so
// changing a constant without its pin fails here.

/// Every element of `path`, in order.
private func elements(_ path: CGPath) -> [CGPathElementType] {
  var kinds: [CGPathElementType] = []
  path.applyWithBlock { kinds.append($0.pointee.type) }
  return kinds
}

@Test func theShieldIsTheFamilysOwn() {
  #expect(WardenMark.grid == 24)
  #expect(
    WardenMark.shield
      == WardenShape(
        start: CGPoint(x: 12, y: 1.5),
        steps: [
          .line(CGPoint(x: 20.5, y: 4.6)),
          .line(CGPoint(x: 20.5, y: 11)),
          .curve(CGPoint(x: 20.5, y: 16.2), CGPoint(x: 17, y: 20.1), CGPoint(x: 12, y: 22.5)),
          .curve(CGPoint(x: 7, y: 20.1), CGPoint(x: 3.5, y: 16.2), CGPoint(x: 3.5, y: 11)),
          .line(CGPoint(x: 3.5, y: 4.6)),
        ]))
}

@Test func theCracksAreShortenedToStopAtTheSign() {
  #expect(
    WardenMark.cracks == [
      [CGPoint(x: 13.2, y: 0.5), CGPoint(x: 10.8, y: 4.0), CGPoint(x: 12.2, y: 5.9)],
      [CGPoint(x: 11.8, y: 16.3), CGPoint(x: 13.4, y: 18.6), CGPoint(x: 11.8, y: 23.5)],
    ])
  #expect(WardenMark.crackWidth == 1.7)
  #expect(WardenMark.crackCap == .round)
  #expect(WardenMark.crackJoin == .round)
}

@Test func theShieldIsAClosedOutlineOfItsSteps() {
  let path = WardenMark.shield.path
  #expect(path.boundingBoxOfPath == CGRect(x: 3.5, y: 1.5, width: 17, height: 21))
  #expect(
    elements(path) == [
      .moveToPoint, .addLineToPoint, .addLineToPoint, .addCurveToPoint, .addCurveToPoint,
      .addLineToPoint, .closeSubpath,
    ])
}

@Test func aCrackIsAnOpenPolyline() {
  #expect(
    elements(WardenMark.crackPath(WardenMark.cracks[0]))
      == [.moveToPoint, .addLineToPoint, .addLineToPoint])
}
