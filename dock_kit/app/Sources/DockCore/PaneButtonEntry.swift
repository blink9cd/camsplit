import Foundation

/// One optional labeled section inside a ``PaneButtonGroup`` menu, grouped by
/// `ActionInfo.subgroup`.
public struct PaneButtonSection: Equatable, Sendable, Identifiable {
  /// The section's heading, or nil for buttons with no `subgroup`.
  public let title: String?
  /// The section's buttons, in manifest order.
  public let buttons: [PaneButton]

  public var id: String { title.map { "section:\($0)" } ?? "section:" }

  public init(title: String?, buttons: [PaneButton]) {
    self.title = title
    self.buttons = buttons
  }
}

/// A pane menu collapsing non-pictured item actions that share a manifest `group` label.
public struct PaneButtonGroup: Equatable, Sendable {
  /// The menu's label, taken from `ActionInfo.group`.
  public let label: String
  /// The menu's SF Symbol, taken from the first non-nil `ActionInfo.groupSymbol` in the group.
  public let symbol: String?
  /// The grouped pane buttons, in manifest order.
  public let buttons: [PaneButton]

  /// Whether at least one button in the group is enabled.
  public var isEnabled: Bool { buttons.contains(where: \.isEnabled) }

  /// Buttons grouped by `ActionInfo.subgroup` in first-seen order, with any unlabeled
  /// (`nil` subgroup) buttons first.
  public var sections: [PaneButtonSection] {
    var unlabeled: [PaneButton] = []
    var named: [(title: String, buttons: [PaneButton])] = []
    var indexByTitle: [String: Int] = [:]
    for button in buttons {
      guard let title = Self.subgroup(of: button) else {
        unlabeled.append(button)
        continue
      }
      if let index = indexByTitle[title] {
        named[index].buttons.append(button)
      } else {
        indexByTitle[title] = named.count
        named.append((title: title, buttons: [button]))
      }
    }
    let leading = unlabeled.isEmpty ? [] : [PaneButtonSection(title: nil, buttons: unlabeled)]
    return leading + named.map { PaneButtonSection(title: $0.title, buttons: $0.buttons) }
  }

  private static func subgroup(of button: PaneButton) -> String? {
    if case .perform(.action(let info, _, _)) = button.intent { return info.subgroup }
    return nil
  }

  public init(label: String, symbol: String?, buttons: [PaneButton]) {
    self.label = label
    self.symbol = symbol
    self.buttons = buttons
  }
}

/// One entry in the run pane's button row: either a standalone button or a grouped menu.
public enum PaneButtonEntry: Equatable, Sendable, Identifiable {
  /// A standalone pane button (Show in Finder, run again, an ungrouped item action, Stop, Remove).
  case button(PaneButton)
  /// A pane menu collapsing item actions that share a `group`.
  case menu(PaneButtonGroup)

  public var id: String {
    switch self {
    case .button(let button):
      switch button.intent {
      case .reveal: return "button:reveal"
      case .perform(.action(let info, _, _)), .perform(.globalAction(let info)):
        return "button:action:\(info.name)"
      case .perform(.stop): return "button:stop"
      case .perform(.remove): return "button:remove"
      }
    case .menu(let group):
      return "menu:\(group.label)"
    }
  }
}

extension RunDetail {
  /// The pane's button row with grouped item actions collapsed into `.menu` entries at the
  /// first-seen position of each group (taking the first non-nil `groupSymbol`), keeping
  /// Show in Finder, run again, and ungrouped item actions as `.button`, and showing Stop
  /// only while running and Remove only while waiting.
  public var buttonEntries: [PaneButtonEntry] {
    enum Slot {
      case button(PaneButton)
      case group(Int)
    }
    struct MenuGroup {
      let label: String
      var symbol: String?
      var buttons: [PaneButton]
    }
    var slots: [Slot] = []
    var groupIndex: [String: Int] = [:]
    var groups: [MenuGroup] = []
    for action in fixedItemActions {
      let paneButton = button(for: action)
      guard let group = action.group else {
        slots.append(.button(paneButton))
        continue
      }
      if let index = groupIndex[group] {
        groups[index].symbol = groups[index].symbol ?? action.groupSymbol
        groups[index].buttons.append(paneButton)
      } else {
        groupIndex[group] = groups.count
        slots.append(.group(groups.count))
        groups.append(MenuGroup(label: group, symbol: action.groupSymbol, buttons: [paneButton]))
      }
    }
    let middle: [PaneButtonEntry] = slots.map { slot in
      switch slot {
      case .button(let paneButton): return .button(paneButton)
      case .group(let index):
        let group = groups[index]
        return .menu(
          PaneButtonGroup(label: group.label, symbol: group.symbol, buttons: group.buttons))
      }
    }
    let leading = ([revealButton] + [againButton].compactMap(\.self)).map(PaneButtonEntry.button)
    var trailing: [PaneButtonEntry] = []
    if row.canStop { trailing.append(.button(stopButton)) }
    if row.canRemove { trailing.append(.button(removeButton)) }
    return leading + middle + trailing
  }
}
