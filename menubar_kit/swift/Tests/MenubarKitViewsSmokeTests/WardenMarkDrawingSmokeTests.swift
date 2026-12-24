// The warden frame drawn to pixels with a sign holding one part of each kind, so the
// drawing order is under test: the shield filled, the cracks and the sign's cuts cleared,
// its fill-backs filled again. A CGContext over a plain bitmap, flipped so y runs down as on
// the grid; nothing here touches the host.
import CoreGraphics
import MenubarKitCore
import Testing

@testable import MenubarKitViews

/// Pixels to each grid unit: one unit is too thin to test at the menu bar's own size.
private let scale = 8
/// At or above this opacity a pixel counts as filled.
private let filledAlpha: UInt8 = 230
/// At or below this opacity a pixel counts as clear.
private let clearAlpha: UInt8 = 25

/// A sign with one part of each kind, apart from the cracks and from each other.
private struct SampleSign: WardenSign {
  var cutStrokes: [CGPath] {
    [WardenMark.crackPath([CGPoint(x: 6, y: 9), CGPoint(x: 9, y: 9)])]
  }
  var cutAreas: [CGPath] {
    [CGPath(rect: CGRect(x: 13, y: 8, width: 4, height: 4), transform: nil)]
  }
  var fillBacks: [CGPath] {
    [CGPath(ellipseIn: CGRect(x: 14, y: 9, width: 2, height: 2), transform: nil)]
  }
}

/// A sign with no parts: the frame alone.
private struct BlankSign: WardenSign {
  var cutStrokes: [CGPath] { [] }
  var cutAreas: [CGPath] { [] }
  var fillBacks: [CGPath] { [] }
}

/// A rendered frame's opacity, read per grid point.
private struct Opacity {
  let bytes: [UInt8]
  let rowBytes: Int

  /// The opacity at grid point (`gridX`, `gridY`), y running down.
  func at(_ gridX: CGFloat, _ gridY: CGFloat) -> UInt8 {
    let row = Int(gridY * CGFloat(scale))
    let column = Int(gridX * CGFloat(scale))
    return bytes[row * rowBytes + column * 4 + 3]
  }
}

/// The frame with `sign`, drawn filling a square bitmap of the grid at `scale`.
private func render(_ sign: some WardenSign) -> Opacity {
  let side = Int(WardenMark.grid) * scale
  guard
    let context = CGContext(
      data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0,
      space: CGColorSpaceCreateDeviceRGB(),
      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
  else { fatalError("a bitmap of side \(side)") }
  // Flipped, so the bitmap's first row in memory is the grid's top, as in a flipped NSImage.
  context.translateBy(x: 0, y: CGFloat(side))
  context.scaleBy(x: 1, y: -1)
  WardenMarkDrawing.draw(
    in: context, rect: CGRect(x: 0, y: 0, width: side, height: side), sign: sign)
  guard let data = context.data else { fatalError("the bitmap's memory") }
  let count = context.bytesPerRow * side
  let bytes = data.bindMemory(to: UInt8.self, capacity: count)
  return Opacity(
    bytes: Array(UnsafeBufferPointer(start: bytes, count: count)),
    rowBytes: context.bytesPerRow)
}

@Test func theFrameFillsTheShieldAndCutsBothCracks() {
  let opacity = render(BlankSign())
  let filled: [(CGFloat, CGFloat)] = [(5, 10), (18.5, 8), (9, 18), (7.5, 9), (15, 10)]
  for (gridX, gridY) in filled {
    #expect(opacity.at(gridX, gridY) >= filledAlpha, "filled at \(gridX), \(gridY)")
  }
  // On each crack, then outside the shield.
  let cleared: [(CGFloat, CGFloat)] = [(11.5, 3), (12.6, 17.45), (1, 1), (23, 23)]
  for (gridX, gridY) in cleared {
    #expect(opacity.at(gridX, gridY) <= clearAlpha, "clear at \(gridX), \(gridY)")
  }
}

@Test func aSignsCutsClearAndItsFillBacksFillAgain() {
  let opacity = render(SampleSign())
  // The cut stroke, then the cut area away from its fill-back.
  #expect(opacity.at(7.5, 9) <= clearAlpha)
  #expect(opacity.at(13.5, 11.5) <= clearAlpha)
  // The fill-back inside the cut area, and the shield beside them.
  #expect(opacity.at(15, 10) >= filledAlpha)
  #expect(opacity.at(5, 10) >= filledAlpha)
}
