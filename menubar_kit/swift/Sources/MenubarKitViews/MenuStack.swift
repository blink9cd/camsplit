// The menu's frame: the outer stack, its sections, its action groups, and the Settings
// groups' stack, which own every gap between rows, so no tray picks a spacing number.
//
// Excluded from coverage as a real-host seam: it only lays out the views it is given.
import MenubarKitCore
import SwiftUI

/// Every gap the kit's menu frame draws, in points.
public enum MenuLayout {
  /// Every tray's menu width: the leading column, the 130-point name column and the
  /// 120-point time column leave the detail column about 110 points.
  public static let width: CGFloat = 420
  /// The gap between the outer stack's children: the title, each divider, each section,
  /// and each action row.
  public static let stackSpacing: CGFloat = 6
  /// The outer stack's sideways inset, so a highlight stops short of the window's edge.
  public static let stackHorizontalPadding: CGFloat = 6
  /// The outer stack's inset above the title and below the last row.
  public static let stackVerticalPadding: CGFloat = 4
  /// The gap between a section's heading and rows, as health and status rows sit.
  public static let sectionRowSpacing: CGFloat = 4
  /// The tighter gap for compact waiting rows, in a section with no inset.
  public static let tightRowSpacing: CGFloat = 2
  /// A standard section's own inset above its heading and below its last row.
  public static let sectionVerticalPadding: CGFloat = 2
  /// The gap between a Settings group's heading and switches.
  public static let settingsSpacing: CGFloat = 2
  /// The Settings groups' indent under the Settings row.
  public static let settingsLeadingPadding: CGFloat = 10
  /// The Settings groups' inset above and below.
  public static let settingsVerticalPadding: CGFloat = 2
}

/// The menu's outer container, which every tray's menu is drawn in: its children `stackSpacing`
/// apart, inset `stackHorizontalPadding` sideways and `stackVerticalPadding` above and below.
/// Put the `TitleRow` first, then `MenuSection`s and `MenuGroup`s, each of which draws the
/// divider above itself; apply `menuBarWindow()` outside it.
public struct MenuStack<Content: View>: View {
  private let content: Content

  /// A menu holding `content`, top to bottom.
  public init(@ViewBuilder content: () -> Content) {
    self.content = content()
  }

  public var body: some View {
    VStack(alignment: .leading, spacing: MenuLayout.stackSpacing) {
      content
    }
    // The window brings its own inset; this keeps no empty half row above the title or
    // below the last row, and no cramped edge beside the highlights.
    .padding(.horizontal, MenuLayout.stackHorizontalPadding)
    .padding(.vertical, MenuLayout.stackVerticalPadding)
  }
}

extension MenuStack where Content == EmptyView {
  /// Every tray's menu width, `MenuLayout.width`, for `menuBarWindow()`.
  public static var width: CGFloat { MenuLayout.width }
}

/// How a section sets its rows, so a tray names a kind and never a number.
public enum SectionRows: Sendable, Equatable {
  /// Health and status rows: `sectionRowSpacing` apart, the section inset
  /// `sectionVerticalPadding` above and below.
  case standard
  /// Compact waiting rows: `tightRowSpacing` apart, with no inset of the section's own.
  case tight

  /// The gap between the heading and each row.
  var spacing: CGFloat {
    switch self {
    case .standard: MenuLayout.sectionRowSpacing
    case .tight: MenuLayout.tightRowSpacing
    }
  }

  /// The section's own inset above its heading and below its last row.
  var verticalPadding: CGFloat {
    switch self {
    case .standard: MenuLayout.sectionVerticalPadding
    case .tight: 0
    }
  }
}

/// A headed section of the menu: a bare divider in the outer stack, then the heading and the
/// rows in a stack of their own, set as `rows` says. Its two parts join the enclosing
/// `MenuStack` as two children, so the divider sits `stackSpacing` from what is above and
/// below it, with no padding of its own. A section with no rows draws what `whenEmpty`
/// says, decided by `SectionFill`: nothing at all, divider included, for `.hide`, or the
/// heading over a `MessageLine` for `.message`.
public struct MenuSection<Content: View>: View {
  private let header: String
  private let rows: SectionRows
  private let fill: SectionFill
  private let content: Content

  /// A section headed `header` holding `content`, its rows set `.standard` (health and
  /// status) or `.tight` (compact waiting rows). `isEmpty` says the section has no
  /// rows to show, and `whenEmpty` what it shows then; both are required, so no section
  /// can be built without answering it.
  public init(
    header: String, rows: SectionRows = .standard, isEmpty: Bool, whenEmpty: WhenEmpty,
    @ViewBuilder content: () -> Content
  ) {
    self.header = header
    self.rows = rows
    self.fill = SectionFill.decide(isEmpty: isEmpty, whenEmpty: whenEmpty)
    self.content = content()
  }

  public var body: some View {
    switch fill {
    case .hidden:
      EmptyView()
    case .content:
      Divider()
      VStack(alignment: .leading, spacing: rows.spacing) {
        SectionHeading(text: header)
        content
      }
      .padding(.vertical, rows.verticalPadding)
    case .message(let text):
      Divider()
      VStack(alignment: .leading, spacing: rows.spacing) {
        SectionHeading(text: header)
        MessageLine(text)
      }
      .padding(.vertical, rows.verticalPadding)
    }
  }
}

/// An unheaded group of action rows: a bare divider in the outer stack, then the rows
/// straight in that stack, `stackSpacing` apart.
public struct MenuGroup<Content: View>: View {
  private let content: Content

  /// A group of `content`'s rows under a divider.
  public init(@ViewBuilder content: () -> Content) {
    self.content = content()
  }

  public var body: some View {
    Divider()
    content
  }
}

/// The Settings disclosure's content: its groups, each a `SectionHeader` and its
/// `SwitchRow`s, `settingsSpacing` apart, indented under the Settings row.
public struct SettingsStack<Content: View>: View {
  private let content: Content

  /// The Settings groups in `content`.
  public init(@ViewBuilder content: () -> Content) {
    self.content = content()
  }

  public var body: some View {
    VStack(alignment: .leading, spacing: MenuLayout.settingsSpacing) {
      content
    }
    .padding(.leading, MenuLayout.settingsLeadingPadding)
    .padding(.vertical, MenuLayout.settingsVerticalPadding)
  }
}

/// The menu's closing group: a divider separating Quit from Settings (whether collapsed or
/// expanded) and the standard Quit row with Command-Q.
public struct QuitGroup: View {
  private let title: String
  private let action: @MainActor () -> Void

  /// A Quit group titled `title` (default `"Quit"`), running `action` (default
  /// `MenuActions.quit`).
  public init(
    title: String = "Quit", action: @escaping @MainActor () -> Void = MenuActions.quit
  ) {
    self.title = title
    self.action = action
  }

  public var body: some View {
    MenuGroup {
      MenuItem(title: title, symbol: "power", shortcut: "q") { action() }
    }
  }
}
