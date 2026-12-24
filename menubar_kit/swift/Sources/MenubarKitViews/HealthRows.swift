// One health row: a light, a name, and its detail.
//
// Excluded from coverage as a real-host seam: it only draws the strings it is given.
import MenubarKitCore
import SwiftUI

/// A health row, drawn as a table row of three columns after the light's dot: the name in
/// a fixed-width column, the detail filling the middle on one line, and the time in a
/// fixed-width right-aligned column with monospaced digits. Each column truncates at its
/// tail, so names, details, and times line up from row to row. A row with no time has no
/// time column: its detail spans that width as well. A switched-off row has a
/// hollow gray ring where the dot goes; the ring alone says off, so the row is not dimmed. A
/// waiting row has a short gray dash there.
/// Hovering shows `help`, or the full detail and time when there is none.
public struct HealthRow: View {
  /// The name column's width, in points: a typical agent name, and "Site auto-publish".
  public static let nameWidth: CGFloat = 130
  /// The time column's width, in points: "yesterday 12:15 PM" in monospaced digits.
  public static let timeWidth: CGFloat = 120

  private let light: Light
  private let name: String
  private let detail: String
  private let time: String?
  private let detailAlignment: Alignment
  private let help: String?

  /// A row for `name` lit `light`, with `detail`, an optional `time` (no column when nil),
  /// `detailAlignment` (`.leading` for 3-column tables, `.trailing` for 2-column rows without
  /// a time column), and an optional longer `help` tooltip.
  public init(
    light: Light, name: String, detail: String, time: String? = nil,
    detailAlignment: Alignment = .leading, help: String?
  ) {
    self.light = light
    self.name = name
    self.detail = detail
    self.time = time
    self.detailAlignment = detailAlignment
    self.help = help
  }

  /// The tooltip: `help`, else the detail and the time joined.
  private var tooltip: String {
    help ?? [detail, time ?? ""].filter { !$0.isEmpty }.joined(separator: "  ")
  }

  public var body: some View {
    HStack(spacing: LeadingColumn.spacing) {
      LightDot(light: light).frame(width: LeadingColumn.width)
      Text(verbatim: name).lineLimit(1).truncationMode(.tail)
        .frame(width: Self.nameWidth, alignment: .leading)
      Text(verbatim: detail).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
        .frame(maxWidth: .infinity, alignment: detailAlignment)
      // No time: draw no column, so the detail spans it too (the name column is unchanged,
      // so details still start in line). The view is untested; the choice is one `if`.
      if let time {
        Text(verbatim: time).monospacedDigit().foregroundStyle(.secondary).lineLimit(1)
          .truncationMode(.tail).frame(width: Self.timeWidth, alignment: .trailing)
      }
    }
    .help(Text(verbatim: tooltip))
    .padding(.horizontal, 10)
  }
}

/// A health row's dot, read aloud by its light's name: a filled dot, or for a switched-off
/// row a hollow gray ring, or for a waiting row a gray dash, of the same width, so the names
/// stay in line. Public so a tray's own views (a full-status window's section titles) draw the
/// same dot as its menu rows.
public struct LightDot: View {
  /// The dot's diameter, in points.
  public static let diameter: CGFloat = 7
  /// The ring's stroke, in points.
  public static let ringWidth: CGFloat = 1
  /// The waiting dash's thickness, in points.
  public static let dashHeight: CGFloat = 2

  private let light: Light

  /// The dot for `light`: green, orange, red, gray, blue, a hollow gray ring for `.off`, or
  /// a gray dash for `.waiting`.
  public init(light: Light) {
    self.light = light
  }

  public var body: some View {
    shape.frame(width: Self.diameter, height: Self.diameter)
      .accessibilityElement()
      .accessibilityLabel(Text(verbatim: light.spokenName))
  }

  /// The filled dot, the ring for `.off`, or the dash for `.waiting`.
  @ViewBuilder private var shape: some View {
    if light == .off {
      Circle().strokeBorder(Color.gray, lineWidth: Self.ringWidth)
    } else if light == .waiting {
      Capsule().fill(color).frame(height: Self.dashHeight)
    } else {
      Circle().fill(color)
    }
  }

  /// Green, orange, red, gray, or blue; the ring and the dash are gray.
  private var color: Color {
    switch light {
    case .good: .green
    case .attention: .orange
    case .failed: .red
    case .finding: .blue
    case .unknown, .off, .waiting: .gray
    }
  }
}
