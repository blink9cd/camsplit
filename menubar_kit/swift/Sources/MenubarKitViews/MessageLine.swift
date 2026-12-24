// One line standing in for a section's content.
//
// Excluded from coverage as a real-host seam: it only draws the string it is given, verbatim,
// so SwiftUI never reads Markdown in it.
import SwiftUI

/// A line standing in for a section's content, such as "Nothing waiting": menu size, gray
/// and italic, so it reads as a state rather than a title, inset as a menu item is.
public struct MessageLine: View {
  private let text: String

  /// A line reading `text`.
  public init(_ text: String) {
    self.text = text
  }

  public var body: some View {
    Text(verbatim: text).italic().foregroundStyle(.secondary)
      // The same vertical pad as a menu item, so the line sits like one.
      .padding(.horizontal, 10).padding(.vertical, 4)
  }
}
