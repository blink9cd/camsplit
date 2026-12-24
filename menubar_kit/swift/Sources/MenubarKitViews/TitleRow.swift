// The menu's first row.
//
// Excluded from coverage as a real-host seam: it only draws the strings it is given.
import SwiftUI

/// The menu's first row: the app's name, and its version in the secondary color, so the
/// menu says whose it is and which build is running.
public struct TitleRow: View {
  private let title: String
  private let version: String

  /// A row naming the app `title` and its `version`.
  public init(title: String, version: String) {
    self.title = title
    self.version = version
  }

  public var body: some View {
    HStack {
      Text(verbatim: title).fontWeight(.semibold)
      Spacer()
      Text(verbatim: version).foregroundStyle(.secondary)
    }
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}
