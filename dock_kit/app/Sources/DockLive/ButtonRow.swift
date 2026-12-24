// The pane's button row layout, each of its buttons, and the hover text of a grayed one.
//
// Excluded from coverage as a real-host seam: a SwiftUI layout, a button, and an AppKit
// tooltip view. Where the row breaks, and what each button says and does, are DockCore's
// (``RowWrap``, ``PaneButton``).
import AppKit
import DockCore
import SwiftUI

/// Lays its subviews out at their ideal widths, left to right, starting a new line wherever
/// ``RowWrap`` breaks them, so a narrow pane wraps the row instead of cutting off labels.
struct WrappingRow: Layout {
  /// The gap between buttons, across and down.
  var spacing: CGFloat = 8

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    let placed = arrange(width: proposal.width ?? .infinity, subviews: subviews)
    return CGSize(width: proposal.width ?? placed.width, height: placed.height)
  }

  func placeSubviews(
    in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()
  ) {
    let placed = arrange(width: bounds.width, subviews: subviews)
    for (index, origin) in placed.origins {
      subviews[index].place(
        at: CGPoint(x: bounds.minX + origin.x, y: bounds.minY + origin.y),
        proposal: .unspecified)
    }
  }

  /// Where each subview goes in a row, and the size its lines take.
  private struct Arrangement {
    /// Each subview's index and its origin within the row.
    var origins: [(Int, CGPoint)]
    /// The widest line's width.
    var width: CGFloat
    /// The lines' height together, with the spacing between them.
    var height: CGFloat
  }

  /// Each subview's origin for a row *width* wide, and the size the lines take.
  private func arrange(width: CGFloat, subviews: Subviews) -> Arrangement {
    let sizes = subviews.map { $0.sizeThatFits(.unspecified) }
    let lines = RowWrap.lines(
      widths: sizes.map { Double($0.width) }, available: Double(width), spacing: Double(spacing))
    var origins: [(Int, CGPoint)] = []
    var top: CGFloat = 0
    var widest: CGFloat = 0
    for line in lines {
      var left: CGFloat = 0
      let height = line.map { sizes[$0].height }.max() ?? 0
      for index in line {
        origins.append((index, CGPoint(x: left, y: top)))
        left += sizes[index].width + spacing
      }
      widest = max(widest, left - spacing)
      top += height + spacing
    }
    return Arrangement(origins: origins, width: widest, height: max(0, top - spacing))
  }
}

/// One pane button, in the fixed row or under a picture: drawn with its symbol at its full
/// width, grayed when it does not apply, and saying why on hover through ``ToolTipArea``,
/// since SwiftUI's `.help` shows nothing on a disabled button. A grayed button cannot be
/// pressed, so a confirmation or a bound only ever applies to an enabled one.
struct PaneButtonView: View {
  let button: PaneButton
  /// What pressing it does: the pane reveals the item or asks the model, which shows the
  /// action's confirmation sheet first when it has one.
  let press: (PaneIntent) -> Void

  var body: some View {
    Button {
      press(button.intent)
    } label: {
      Label(button.title, systemImage: button.symbol)
    }
    .fixedSize()
    .disabled(!button.isEnabled)
    .overlay {
      if let reason = button.disabledReason { ToolTipArea(text: reason) }
    }
  }
}

/// A transparent AppKit view carrying *text* as its tooltip. SwiftUI's `.help` gives no
/// tooltip on a disabled button, while an AppKit tooltip shows whatever the view under it
/// is doing, so a grayed button's reason rides on this view laid over it.
struct ToolTipArea: NSViewRepresentable {
  let text: String

  func makeNSView(context: Context) -> NSView {
    let view = NSView()
    view.toolTip = text
    return view
  }

  func updateNSView(_ view: NSView, context: Context) {
    view.toolTip = text
  }
}
