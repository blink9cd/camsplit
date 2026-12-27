// The bar label drawn: a tray's template glyph, the count beside it, and the dot over it,
// and the SwiftUI image that carries it with its spoken label.
//
// Excluded from coverage as a real-host seam: AppKit drawing only. What it draws is
// MenubarKitCore's `BarState` and `BarCountFit`, and what it speaks is `BarSpeech`, each
// tested there; the dot's color and place are checked by MenubarKitViewsSmokeTests.
import AppKit
import MenubarKitCore
import SwiftUI

/// Draws a `BarState` beside a tray's glyph: the template glyph alone when there is no count
/// and no dot; the count beside it when there is one; the dot over the glyph's lower right
/// corner, red for failed, orange for attention, gray for unknown, blue for finding, green
/// for waiting. The count and the dot are independent.
public enum BarLabelDrawing {
  /// The dot's share of the glyph's side.
  public static let dotShare: CGFloat = 0.42

  /// The label for `state` beside the glyph `template` returns, which VoiceOver reads as
  /// `spoken` (`BarSpeech.describe`). The image is a template, which the menu bar tints,
  /// until a dot's color must survive.
  public static func image(
    for state: BarState, template: @escaping @Sendable () -> NSImage, spoken: String
  ) -> NSImage {
    let glyph = template().size
    let size = BarCountText.labelSize(glyph: glyph, count: state.count)
    let image = NSImage(size: size, flipped: false) { rect in
      // Drawn at display time, so the label color follows the menu bar's appearance.
      let glyphRect = NSRect(
        x: rect.minX, y: rect.midY - glyph.height / 2, width: glyph.width, height: glyph.height)
      template().draw(in: glyphRect)
      if let count = state.count { BarCountText.draw(count, in: rect, after: glyphRect) }
      if let dot = state.dot { tintAndDot(rect, glyph: glyphRect, dot: dot) }
      return true
    }
    image.isTemplate = state.dot == nil
    image.accessibilityDescription = spoken
    return image
  }

  /// Paint what is drawn in `rect` the label color, keeping its opacity, then the `dot` at
  /// the lower right corner of the `glyph`'s own rectangle. A label that draws its own
  /// content calls this alone.
  public static func tintAndDot(_ rect: NSRect, glyph: NSRect, dot: BarDot) {
    NSColor.labelColor.set()
    rect.fill(using: .sourceAtop)
    let side = glyph.width * dotShare
    color(of: dot).setFill()
    NSBezierPath(ovalIn: NSRect(x: glyph.maxX - side, y: glyph.minY, width: side, height: side))
      .fill()
  }

  /// The dot's color: red for failed, orange for attention, gray for unknown, the system blue
  /// for finding, the system green for waiting.
  public static func color(of dot: BarDot) -> NSColor {
    switch dot {
    case .failed: .systemRed
    case .attention: .systemOrange
    case .unknown: .systemGray
    case .finding: .systemBlue
    case .waiting: .systemGreen
    }
  }
}

/// A `MenuBarExtra`'s label: the bar image, with optional native count text beside it so
/// macOS tints the count for the menu bar's live wallpaper contrast even when a colored dot
/// disables template rendering on the glyph, and `spoken` as the accessibility label.
public struct BarLabelImage: View {
  private let image: NSImage
  private let count: String?
  private let spoken: String

  /// The label showing `image`, read as `spoken`.
  public init(image: NSImage, spoken: String) {
    self.image = image
    self.count = nil
    self.spoken = spoken
  }

  /// The label for `state` beside `template`'s glyph, read as `spoken`.
  public init(
    state: BarState, template: @escaping @Sendable () -> NSImage, spoken: String
  ) {
    let iconOnly = BarState(count: nil, dot: state.dot)
    self.image = BarLabelDrawing.image(for: iconOnly, template: template, spoken: spoken)
    self.count = state.count
    self.spoken = spoken
  }

  public var body: some View {
    HStack(spacing: BarCountFit.countGap) {
      Image(nsImage: image)
      if let count {
        Text(verbatim: count)
      }
    }
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(Text(verbatim: spoken))
  }
}
