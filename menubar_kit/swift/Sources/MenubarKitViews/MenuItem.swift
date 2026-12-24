// A clickable menu row, with an optional Command-key shortcut. It closes the menu through
// `closeMenu`, which `menuBarWindow` sets.
//
// Excluded from coverage as a real-host seam: it only draws and forwards a click.
import MenubarKitCore
import SwiftUI

/// A clickable menu row, highlighted under the pointer like a menu item. It closes the
/// menu before it acts, as a menu does, unless `closes` is false, as for a disclosure,
/// which keeps it open.
public struct MenuItem: View {
  private let title: String
  private let symbol: String?
  private let detail: String?
  private let trailingText: String?
  private let disclosure: Bool?
  private let closes: Bool
  private let enabled: Bool
  private let shortcut: Character?
  private let action: () -> Void

  /// A row titled `title`. `symbol` is an SF Symbol for the leading column, nil for a row
  /// without one; `detail` trails the title; `disclosure` is nil for any row but a
  /// disclosure, whose chevron shows whether it is expanded; `trailingText`, when given,
  /// shows right-aligned in italic secondary text (a progress word such as "Checking...");
  /// a row that is not `enabled` neither highlights nor acts; `shortcut`, when given, is a
  /// Command-key equivalent that acts as a click does, its label (`MenuWords.shortcutLabel`)
  /// shown last on the row as a menu shows one.
  public init(
    title: String, symbol: String?, detail: String? = nil, trailingText: String? = nil,
    disclosure: Bool? = nil, closes: Bool = true, enabled: Bool = true,
    shortcut: Character? = nil, action: @escaping () -> Void
  ) {
    self.title = title
    self.symbol = symbol
    self.detail = detail
    self.trailingText = trailingText
    self.disclosure = disclosure
    self.closes = closes
    self.enabled = enabled
    self.shortcut = shortcut
    self.action = action
  }

  public var body: some View {
    // The row reads its own enabled state from the environment, which only a modifier
    // outside it can set, so the row proper is one view down.
    MenuItemRow(
      title: title, symbol: symbol, detail: detail, trailingText: trailingText,
      disclosure: disclosure, closes: closes, shortcut: shortcut, action: action
    )
    .disabled(!enabled)
  }
}

/// The drawing of a `MenuItem`, reading `isEnabled` from the `.disabled` set above it.
private struct MenuItemRow: View {
  /// The share of its opacity a disabled row's icon keeps, dimmer than its title.
  static let disabledIconOpacity = 0.5

  let title: String
  let symbol: String?
  let detail: String?
  let trailingText: String?
  let disclosure: Bool?
  let closes: Bool
  let shortcut: Character?
  let action: () -> Void

  @State private var pointerOver = false
  @Environment(\.closeMenu) private var closeMenu
  /// False under `.disabled`: a disabled row neither highlights nor reads as live.
  @Environment(\.isEnabled) private var isEnabled

  /// Whether to draw the highlight: only an enabled row answers the pointer.
  private var hovering: Bool { pointerOver && isEnabled }

  var body: some View {
    Button {
      if closes { closeMenu() }
      action()
    } label: {
      HStack(spacing: LeadingColumn.spacing) {
        if let symbol {
          // Decorative: VoiceOver reads the title alone.
          Image(systemName: symbol)
            .foregroundStyle(hovering ? Color.white : Color.secondary)
            .opacity(isEnabled ? 1 : Self.disabledIconOpacity)
            .frame(width: LeadingColumn.width)
            .accessibilityHidden(true)
        }
        HStack(spacing: 6) {
          Text(verbatim: title).lineLimit(1)
          Spacer()
          if let disclosure {
            Image(systemName: disclosure ? "chevron.down" : "chevron.right")
              .font(.caption)
              .foregroundStyle(hovering ? Color.white : Color.secondary)
          }
          if let detail {
            Text(verbatim: detail).foregroundStyle(hovering ? Color.white : Color.secondary)
          }
          if let trailingText {
            Text(verbatim: trailingText).italic()
              .foregroundStyle(hovering ? Color.white : Color.secondary)
          }
          if let shortcut {
            Text(verbatim: MenuWords.shortcutLabel(shortcut))
              .foregroundStyle(hovering ? Color.white : Color.secondary)
          }
        }
      }
      .padding(.horizontal, 10).padding(.vertical, 4)
      .contentShape(Rectangle())
      .foregroundStyle(hovering ? Color.white : isEnabled ? Color.primary : Color.secondary)
      .background(
        RoundedRectangle(cornerRadius: 4).fill(hovering ? Color.accentColor : Color.clear))
    }
    .buttonStyle(.plain)
    .onHover { pointerOver = $0 }
    .modifier(CommandShortcut(key: shortcut))
  }
}

/// A Command-key shortcut on the row's button, when it has one.
private struct CommandShortcut: ViewModifier {
  let key: Character?

  func body(content: Content) -> some View {
    if let key {
      content.keyboardShortcut(KeyEquivalent(key), modifiers: .command)
    } else {
      content
    }
  }
}
