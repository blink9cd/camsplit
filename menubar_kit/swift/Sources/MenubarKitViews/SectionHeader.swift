// A section's heading, and the leading column its rows share.
//
// Excluded from coverage as a real-host seam: it only draws the strings it is given.
import SwiftUI

/// A Settings group's heading, with a dividing line above it, so each group under the
/// Settings row is set off from the one before. A menu's own sections take their heading
/// from `MenuSection`, whose divider sits in the outer stack instead.
public struct SectionHeader: View {
  private let text: String

  /// A heading reading `text`.
  public init(_ text: String) {
    self.text = text
  }

  public var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      Divider().padding(.vertical, 2)
      SectionHeading(text: text)
    }
  }
}

/// A heading's text alone: small, bold, and secondary, inset to the rows' edge. Both
/// `SectionHeader` and `MenuSection` draw it, so every heading reads alike.
struct SectionHeading: View {
  let text: String

  var body: some View {
    Text(verbatim: text).font(.caption2.bold()).foregroundStyle(.secondary)
      .padding(.horizontal, 10)
  }
}

/// The column a health row's dot and an action's icon share, each centered in it, so the
/// dots sit under the icons and the health names start where the action titles do.
public enum LeadingColumn {
  /// The column's width, in points: wide enough for the widest action symbol.
  public static let width: CGFloat = 16
  /// The gap between the column and the row's text, in points.
  public static let spacing: CGFloat = 8
}
