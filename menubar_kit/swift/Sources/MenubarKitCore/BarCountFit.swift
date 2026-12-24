import CoreGraphics

/// The arithmetic of a tray's bar label: the glyph, then the count beside it, the label
/// exactly as wide as the count it shows.
///
/// The count is measured by the caller (AppKit, in a tray's live layer), so this stays pure.
/// The label does not reserve a slot as wide as the widest count, `"99+"`: that slot left a
/// visible gap after every one-digit count. The bar may shift when the count gains or loses
/// a digit, which is acceptable.
public enum BarCountFit {
  /// The space between the glyph and the count, in points.
  public static let countGap: CGFloat = 3

  /// The label's size: `glyph` alone when there is no count; otherwise the glyph, the gap,
  /// and `countWidth` rounded up to a whole point, as tall as the taller of the glyph and
  /// the count's `lineHeight`.
  public static func size(glyph: CGSize, countWidth: CGFloat?, lineHeight: CGFloat) -> CGSize {
    guard let countWidth else { return glyph }
    return CGSize(
      width: glyph.width + countGap + countWidth.rounded(.up),
      height: max(glyph.height, lineHeight))
  }

  /// Where the count is drawn in the label's `canvas`: just past the `glyph`'s rectangle and
  /// the gap, as wide as `countWidth` rounded up, one `lineHeight` tall, centered vertically.
  public static func countRect(
    in canvas: CGRect, glyph: CGRect, countWidth: CGFloat, lineHeight: CGFloat
  ) -> CGRect {
    CGRect(
      x: glyph.maxX + countGap, y: canvas.midY - lineHeight / 2,
      width: countWidth.rounded(.up), height: lineHeight)
  }
}
