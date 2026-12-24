// One note line under a row.
//
// Excluded from coverage as a real-host seam: it only draws the string it is given, verbatim,
// so SwiftUI never reads Markdown in a tool's output.
import SwiftUI

/// A one-line note under a row: a failed action's or switch's line, a settings problem, or
/// an overflow count. Small and secondary, indented to start where the row's title does, so
/// every tray shows a failure alike.
public struct NoteLine: View {
  /// The most lines a note wraps to before it is cut.
  static let lineLimit = 2

  private let text: String

  /// A note reading `text`.
  public init(text: String) {
    self.text = text
  }

  public var body: some View {
    Text(verbatim: text)
      .font(.caption).foregroundStyle(.secondary).lineLimit(Self.lineLimit)
      .padding(.leading, 10 + LeadingColumn.width + LeadingColumn.spacing).padding(.trailing, 10)
  }
}
