// One status row: a label and its value.
//
// Excluded from coverage as a real-host seam: it only draws the strings it is given. Every
// string from a tool or a report is drawn verbatim, so SwiftUI never reads Markdown in it.
import SwiftUI

/// A status row: the label, and its value in the secondary color, or orange when `warn`.
public struct StatusRow: View {
  private let label: String
  private let value: String
  private let warn: Bool

  /// A row of `label` and `value`; `warn` draws the value orange.
  public init(label: String, value: String, warn: Bool = false) {
    self.label = label
    self.value = value
    self.warn = warn
  }

  public var body: some View {
    HStack {
      Text(verbatim: label)
      Spacer()
      Text(verbatim: value).foregroundStyle(warn ? Color.orange : Color.secondary).lineLimit(1)
    }
    .padding(.horizontal, 10)
  }
}
