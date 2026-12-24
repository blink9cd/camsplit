// The count beside a tray's bar glyph, measured and drawn in the menu bar's own font.
//
// Excluded from coverage as a real-host seam: AppKit measuring and drawing only. The size
// arithmetic is MenubarKitCore's `BarCountFit`, tested there.
import AppKit
import MenubarKitCore

/// The count's text: its font, its measured width, the label size that fits it, and its
/// drawing, so every kit tray sizes its bar label the same way.
public enum BarCountText {
  /// The count's font, the menu bar's own.
  public static var font: NSFont { NSFont.menuBarFont(ofSize: 0) }

  /// The count's line height: the font's line, never the string drawn, rounded up.
  public static var lineHeight: CGFloat {
    let font = font
    return (font.ascender - font.descender + font.leading).rounded(.up)
  }

  /// The count's attributes: the menu bar's font in black, so a template keeps only the
  /// opacity.
  public static var attributes: [NSAttributedString.Key: Any] {
    [.font: font, .foregroundColor: NSColor.black]
  }

  /// The width `count` takes in the menu bar's font, unrounded.
  public static func width(of count: String) -> CGFloat {
    (count as NSString).size(withAttributes: attributes).width
  }

  /// The label's size for a `glyph` and the `count` shown beside it, or the glyph alone.
  public static func labelSize(glyph: NSSize, count: String?) -> NSSize {
    BarCountFit.size(glyph: glyph, countWidth: count.map(width(of:)), lineHeight: lineHeight)
  }

  /// Draw `count` just past `glyph` in the label's `canvas`.
  public static func draw(_ count: String, in canvas: NSRect, after glyph: NSRect) {
    let rect = BarCountFit.countRect(
      in: canvas, glyph: glyph, countWidth: width(of: count), lineHeight: lineHeight)
    (count as NSString).draw(in: rect, withAttributes: attributes)
  }
}
