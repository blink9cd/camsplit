// The rows and buttons that clear a problem: Acknowledge, Undo, an action of the row's own,
// and the folded group of what was acknowledged.
//
// Excluded from coverage as a real-host seam: it only draws what it is given and forwards a
// click. The words, and what is acknowledged, are MenubarKitCore's, tested there; the
// rows' lines and alignment are checked by the MenubarKitViewsSmokeTests target.
import MenubarKitCore
import SwiftUI

/// What the icon button's column of a `ProblemRow` holds for one row.
public enum AcknowledgeControl {
  /// No button: a healthy row, or one with nothing to acknowledge.
  case none
  /// The Acknowledge button, running this on a click.
  case acknowledge(@MainActor () -> Void)
  /// The Undo button, running this on a click; the row is drawn in the quiet style.
  case undo(@MainActor () -> Void)

  /// Whether the row was acknowledged.
  var isQuiet: Bool {
    if case .undo = self { true } else { false }
  }

  /// Whether the row has an icon button.
  var isShown: Bool {
    if case .none = self { false } else { true }
  }
}

/// A row's own action, drawn as a small worded button under its reason, such as "Run again"
/// or "Clean up".
public struct RowAction {
  let title: String
  let help: String
  let pending: Bool
  let perform: @MainActor () -> Void

  /// The action whose button reads `title`, its tooltip `help` saying what it does. While
  /// `pending`, from the click until the work it started has ended, the button reads
  /// `MenuWords.running` and is disabled, so it cannot be started twice. An action that
  /// publishes, spends, or removes something asks `MenuActions.confirm` in `perform`.
  public init(
    title: String, help: String, pending: Bool = false, perform: @escaping @MainActor () -> Void
  ) {
    self.title = title
    self.help = help
    self.pending = pending
    self.perform = perform
  }
}

/// A row that can be a problem. A problem, an acknowledged row, or one with actions takes two
/// lines or more: the light, the name, the time, and Acknowledge or Undo; then the reason
/// under the name, on at most two lines, with the row's actions after it. Any other row is
/// one `HealthRow` line. Every row keeps the icon button's column, so the lights, names, and
/// times of a section drawn with `ProblemRow` alone stay in line.
///
/// A click on a row's text opens `path` when there is one; the buttons sit beside that click
/// target, never inside it. An acknowledged row is drawn quiet, in place.
public struct ProblemRow: View {
  /// The icon button's width, in points.
  static let iconWidth: CGFloat = 22
  /// The first line's height, and an icon button's, in points.
  static let lineHeight: CGFloat = 20
  /// The gap after the icon button, in points: its glyph ends about where a row's text does.
  static let trailingPadding: CGFloat = 6
  /// The sideways inset of a `HealthRow`.
  private static let inset: CGFloat = 10
  /// The gap between the reason and the buttons, and between two buttons.
  private static let actionSpacing: CGFloat = 8
  /// The lines a reason may take before it is cut; the tooltip has the whole of it.
  private static let reasonLines = 2
  /// The share of its opacity an acknowledged row keeps: plainly set back, still readable.
  private static let quietOpacity = 0.6

  private let light: Light
  private let name: String
  private let detail: String
  private let time: String?
  private let help: String?
  private let path: String?
  private let onOpen: (@MainActor () -> Void)?
  private let compact: Bool
  private let control: AcknowledgeControl
  private let actions: [RowAction]

  /// A row for `name` lit `light`, with its reason `detail` and an optional `time`, opening
  /// `onOpen` (or `path` when `onOpen` is nil) on a click, with the button `control` asks for
  /// and its own `actions`, each title used once. `help` adds to the tooltip, which always
  /// holds the whole reason. When `compact` is true, a problem row without actions stays on
  /// one inline line (showing the first line of `detail` and the full reason in the tooltip).
  public init(
    light: Light, name: String, detail: String, time: String? = nil, help: String? = nil,
    path: String? = nil, onOpen: (@MainActor () -> Void)? = nil, compact: Bool = false,
    control: AcknowledgeControl = .none, actions: [RowAction] = []
  ) {
    self.light = light
    self.name = name
    self.detail = detail
    self.time = time
    self.help = help
    self.path = path
    self.onOpen = onOpen
    self.compact = compact
    self.control = control
    self.actions = actions
  }

  /// What a click on the row's text runs: `onOpen` when given, otherwise opening `path`.
  private var openAction: (@MainActor () -> Void)? {
    if let onOpen { return onOpen }
    guard let path else { return nil }
    return { MenuActions.open(path) }
  }

  public var body: some View {
    if !compact && (light.isProblem || control.isShown || !actions.isEmpty) {
      VStack(alignment: .leading, spacing: 0) {
        withIconColumn { firstLine }
        if !detail.isEmpty || !actions.isEmpty { reasonAndActions }
      }
    } else if compact && !actions.isEmpty {
      VStack(alignment: .leading, spacing: 0) {
        compactLine
        reasonAndActions
      }
    } else {
      compactLine
    }
  }

  /// First line of `detail` for single-line inline display; the full detail stays in `tooltip`.
  private var inlineDetail: String {
    detail.split(separator: "\n", maxSplits: 1).first.map(String.init) ?? detail
  }

  /// A single-line row keeping the icon column, click target, quiet opacity, and full tooltip.
  private var compactLine: some View {
    withIconColumn {
      OpensPage(onOpen: openAction) {
        HealthRow(
          light: light, name: name, detail: compact ? inlineDetail : detail, time: time,
          detailAlignment: time == nil ? .trailing : .leading,
          help: compact ? tooltip : help)
      }
      .opacity(opacity)
    }
  }

  /// The whole reason, with the time or the caller's `help` after it.
  var tooltip: String {
    guard let help else {
      return [detail, time ?? ""].filter { !$0.isEmpty }.joined(separator: "  ")
    }
    return detail.isEmpty || help.contains(detail) ? help : detail + "\n" + help
  }

  /// What VoiceOver reads after the name and time: the reason, and that it was acknowledged.
  private var spokenValue: String {
    [detail, control.isQuiet ? MenuWords.acknowledgedValue : ""].filter { !$0.isEmpty }
      .joined(separator: ", ")
  }

  private var opacity: Double { control.isQuiet ? Self.quietOpacity : 1 }

  /// `line`, then the icon button's column, its width kept when it holds nothing.
  private func withIconColumn(@ViewBuilder _ line: () -> some View) -> some View {
    HStack(spacing: 0) {
      line()
      ZStack { iconButton }.frame(width: Self.iconWidth)
    }
    .frame(height: Self.lineHeight)
    .padding(.trailing, Self.trailingPadding)
  }

  /// The light, the name, and the time, set as `HealthRow` sets them. The name takes the room
  /// of the detail, which is on the next line.
  private var firstLine: some View {
    OpensPage(onOpen: openAction) {
      HStack(spacing: LeadingColumn.spacing) {
        LightDot(light: light).frame(width: LeadingColumn.width)
        Text(verbatim: name).lineLimit(1).truncationMode(.tail)
          .frame(maxWidth: .infinity, alignment: .leading)
        if let time {
          Text(verbatim: time).monospacedDigit().foregroundStyle(.secondary).lineLimit(1)
            .fixedSize()
        }
      }
      .padding(.horizontal, Self.inset)
      .accessibilityElement(children: .combine)
    }
    .opacity(opacity)
    .help(Text(verbatim: tooltip))
    .accessibilityValue(Text(verbatim: spokenValue))
  }

  /// The reason with the actions at its right when both fit on one line, else under it.
  private var reasonAndActions: some View {
    ViewThatFits(in: .horizontal) {
      HStack(spacing: Self.actionSpacing) {
        reason
        Spacer(minLength: 0)
        actionButtons
      }
      VStack(alignment: .trailing, spacing: 2) {
        reason.frame(maxWidth: .infinity, alignment: .leading)
        actionButtons
      }
    }
    .padding(.leading, Self.inset + LeadingColumn.width + LeadingColumn.spacing)
    .padding(.trailing, Self.inset)
    .padding(.bottom, 2)
  }

  /// The reason, a second target for the row's click. VoiceOver reads it with the first line,
  /// so it is not a second stop there.
  private var reason: some View {
    OpensPage(onOpen: openAction) {
      Text(verbatim: detail).foregroundStyle(.secondary).multilineTextAlignment(.leading)
        .lineLimit(Self.reasonLines).truncationMode(.tail)
    }
    .opacity(opacity)
    .help(Text(verbatim: tooltip))
    .accessibilityHidden(true)
  }

  @ViewBuilder private var actionButtons: some View {
    if !actions.isEmpty {
      HStack(spacing: Self.actionSpacing) {
        ForEach(actions, id: \.title) { ActionButton(action: $0, name: name) }
      }
    }
  }

  @ViewBuilder private var iconButton: some View {
    switch control {
    case .none: EmptyView()
    case .acknowledge(let perform): AcknowledgeButton(name: name, action: perform)
    case .undo(let perform): UndoButton(name: name, action: perform)
    }
  }
}

/// A `RowAction`'s worded button, highlighting under the pointer as a `MenuItem` does, and
/// read aloud with the row's name.
private struct ActionButton: View {
  /// The button's fill at rest, as a share of the text color.
  static let restingFill = 0.1

  let action: RowAction
  let name: String

  @State private var pointerOver = false

  private var title: String { action.pending ? MenuWords.running : action.title }
  private var hovering: Bool { pointerOver && !action.pending }

  var body: some View {
    Button(action: action.perform) {
      Text(verbatim: title).font(.callout).lineLimit(1).fixedSize()
        .foregroundStyle(hovering ? Color.white : Color.primary)
        .padding(.horizontal, 8).padding(.vertical, 2)
        .contentShape(Rectangle())
        .background(
          RoundedRectangle(cornerRadius: 5)
            .fill(hovering ? Color.accentColor : Color.primary.opacity(Self.restingFill)))
    }
    .buttonStyle(.plain)
    // The plain style dims a disabled button by itself.
    .disabled(action.pending)
    .onHover { pointerOver = $0 }
    .help(Text(verbatim: action.help))
    .accessibilityLabel(Text(verbatim: MenuWords.actionLabel(title, name)))
  }
}

/// The compact Acknowledge button, for a tray's own row that `ProblemRow` does not fit. It
/// keeps the menu open.
public struct AcknowledgeButton: View {
  private let name: String
  private let action: @MainActor () -> Void

  /// The button for the row `name`, running `action` on a click.
  public init(name: String, action: @escaping @MainActor () -> Void) {
    self.name = name
    self.action = action
  }

  public var body: some View {
    RowButton(
      symbol: "checkmark.circle", help: MenuWords.acknowledgeHelp,
      label: MenuWords.acknowledgeLabel(name), action: action)
  }
}

/// The compact Undo button, the size of `AcknowledgeButton` and in its column.
public struct UndoButton: View {
  private let name: String
  private let action: @MainActor () -> Void

  /// The button for the acknowledged row `name`, running `action` on a click.
  public init(name: String, action: @escaping @MainActor () -> Void) {
    self.name = name
    self.action = action
  }

  public var body: some View {
    RowButton(
      symbol: "arrow.uturn.backward", help: MenuWords.undoHelp,
      label: MenuWords.undoLabel(name), action: action)
  }
}

/// A trailing icon button that highlights under the pointer as a `MenuItem` does, read aloud
/// as `label`: Acknowledge and Undo alone, whose meaning the tooltip spells out.
private struct RowButton: View {
  let symbol: String
  let help: String
  let label: String
  let action: @MainActor () -> Void

  @State private var pointerOver = false

  var body: some View {
    Button(action: action) {
      Image(systemName: symbol)
        .foregroundStyle(pointerOver ? Color.white : Color.secondary)
        .frame(width: ProblemRow.iconWidth, height: ProblemRow.lineHeight)
        .contentShape(Rectangle())
        .background(
          RoundedRectangle(cornerRadius: 4).fill(pointerOver ? Color.accentColor : Color.clear))
    }
    .buttonStyle(.plain)
    .onHover { pointerOver = $0 }
    .help(Text(verbatim: help))
    .accessibilityLabel(Text(verbatim: label))
  }
}

/// The Acknowledge all item under a section's problems, drawn only while `offered`
/// (`ProblemSplit.offersAcknowledgeAll`), saying how many it takes, folded ones included. It
/// keeps the menu open.
public struct AcknowledgeAllItem: View {
  private let offered: Bool
  private let count: Int
  private let action: @MainActor () -> Void

  /// The item for `count` problems, shown while `offered`, running `action` on a click.
  public init(offered: Bool, count: Int, action: @escaping @MainActor () -> Void) {
    self.offered = offered
    self.count = count
    self.action = action
  }

  public var body: some View {
    if offered {
      MenuItem(title: MenuWords.acknowledgeAll(count), symbol: "checkmark.circle", closes: false) {
        action()
      }
      .help(Text(verbatim: MenuWords.acknowledgeAllHelp))
    }
  }
}

/// The folded "Acknowledged (3)" group of a tray with a problem list, holding `content`'s
/// `ProblemRow`s, each with Undo. Put it straight in the `MenuStack` after the list's
/// `MenuSection`: it draws the divider above itself, so it stands when the section is hidden,
/// and draws nothing at a count of zero. An open one scrolls past `MenuFit.foldHeight`. It
/// starts folded each time the menu draws it afresh.
public struct AcknowledgedGroup<Content: View>: View {
  private let count: Int
  private let content: Content
  @State private var expanded = false

  /// A fold of `count` acknowledged rows, drawn by `content`.
  public init(count: Int, @ViewBuilder content: () -> Content) {
    self.count = count
    self.content = content()
  }

  public var body: some View {
    if count > 0 {
      MenuGroup {
        MenuItem(
          title: MenuWords.acknowledged(count), symbol: nil, disclosure: expanded, closes: false
        ) { expanded.toggle() }
        if expanded { FoldScroll { content } }
      }
    }
  }
}
