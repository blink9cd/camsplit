// The warden mark drawn: the kit's frame with a tray's own sign.
//
// Excluded from coverage as a real-host seam: CoreGraphics drawing only. What it draws is
// MenubarKitCore's `WardenMark` and the caller's `WardenSign`, tested there; the pixels are
// checked by the MenubarKitViewsSmokeTests target.
import AppKit
import MenubarKitCore

/// Draws a warden mark into a context, for a tray's bar label to wrap in a template image.
public enum WardenMarkDrawing {
  /// Draw the frame with `sign` filling `rect` of a flipped `context`, so y runs down as on
  /// the grid: the shield filled; the cracks and the sign's strokes cut in the cracks' style,
  /// then the sign's areas cut; then the sign's fill-backs filled.
  ///
  /// The cuts erase with the clear blend mode inside a transparency layer of their own, so
  /// they remove only the shield, never whatever the context already held beneath it.
  public static func draw(in context: CGContext, rect: CGRect, sign: some WardenSign) {
    context.saveGState()
    context.translateBy(x: rect.minX, y: rect.minY)
    context.scaleBy(x: rect.width / WardenMark.grid, y: rect.height / WardenMark.grid)
    context.beginTransparencyLayer(auxiliaryInfo: nil)
    context.setFillColor(NSColor.black.cgColor)
    context.addPath(WardenMark.shield.path)
    context.fillPath()
    context.setBlendMode(.clear)
    context.setStrokeColor(NSColor.black.cgColor)
    context.setLineWidth(WardenMark.crackWidth)
    context.setLineCap(WardenMark.crackCap)
    context.setLineJoin(WardenMark.crackJoin)
    for stroke in WardenMark.cracks.map(WardenMark.crackPath) + sign.cutStrokes {
      context.addPath(stroke)
      context.strokePath()
    }
    fill(sign.cutAreas, in: context)
    context.setBlendMode(.normal)
    fill(sign.fillBacks, in: context)
    context.endTransparencyLayer()
    context.restoreGState()
  }

  /// Fill each of `paths` in turn, in the context's current blend mode.
  private static func fill(_ paths: [CGPath], in context: CGContext) {
    for path in paths {
      context.addPath(path)
      context.fillPath()
    }
  }
}
