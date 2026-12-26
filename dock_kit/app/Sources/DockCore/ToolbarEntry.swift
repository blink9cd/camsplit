import Foundation

/// One optional labeled section inside a toolbar menu, grouped by `ActionInfo.subgroup`.
public struct ToolbarMenuSection: Equatable, Sendable, Identifiable {
  /// The section's heading, or nil for actions with no `subgroup`.
  public let title: String?
  /// The section's actions, in manifest order.
  public let actions: [ActionInfo]

  public var id: String { title.map { "section:\($0)" } ?? "section:" }

  public init(title: String?, actions: [ActionInfo]) {
    self.title = title
    self.actions = actions
  }
}

/// One entry in the main window's toolbar for the manifest's global actions.
///
/// Global actions without a `group` appear as standalone buttons; those sharing a `group`
/// collapse into one menu at the position of the first action in that group, keeping
/// manifest order.
public enum ToolbarEntry: Equatable, Sendable, Identifiable {
  /// A standalone global action button.
  case button(ActionInfo)
  /// A toolbar menu collapsing global actions that share *label*.
  case menu(label: String, symbol: String?, actions: [ActionInfo])

  public var id: String {
    switch self {
    case .button(let action): return "button:\(action.name)"
    case .menu(let label, _, _): return "menu:\(label)"
    }
  }

  /// Groups *actions* by `ActionInfo.subgroup` in first-seen order, with any unlabeled
  /// (`nil` subgroup) actions first.
  public static func sections(for actions: [ActionInfo]) -> [ToolbarMenuSection] {
    var unlabeled: [ActionInfo] = []
    var named: [(title: String, actions: [ActionInfo])] = []
    var indexByTitle: [String: Int] = [:]
    for action in actions {
      guard let title = action.subgroup else {
        unlabeled.append(action)
        continue
      }
      if let index = indexByTitle[title] {
        named[index].actions.append(action)
      } else {
        indexByTitle[title] = named.count
        named.append((title: title, actions: [action]))
      }
    }
    let leading = unlabeled.isEmpty ? [] : [ToolbarMenuSection(title: nil, actions: unlabeled)]
    return leading + named.map { ToolbarMenuSection(title: $0.title, actions: $0.actions) }
  }
}

extension StatusDocument {
  /// The toolbar entries for *status*'s global actions, grouped by `ActionInfo.group` at
  /// the first-seen position of each group and taking the first non-nil `groupSymbol`.
  public static func toolbarEntries(for status: StatusDocument?) -> [ToolbarEntry] {
    enum Slot {
      case button(ActionInfo)
      case group(Int)
    }
    struct MenuGroup {
      let label: String
      var symbol: String?
      var actions: [ActionInfo]
    }
    var slots: [Slot] = []
    var groupIndex: [String: Int] = [:]
    var groups: [MenuGroup] = []
    for action in status?.globalActions ?? [] {
      guard let group = action.group else {
        slots.append(.button(action))
        continue
      }
      if let index = groupIndex[group] {
        groups[index].symbol = groups[index].symbol ?? action.groupSymbol
        groups[index].actions.append(action)
      } else {
        groupIndex[group] = groups.count
        slots.append(.group(groups.count))
        groups.append(MenuGroup(label: group, symbol: action.groupSymbol, actions: [action]))
      }
    }
    return slots.map { slot in
      switch slot {
      case .button(let action): return .button(action)
      case .group(let index):
        let group = groups[index]
        return .menu(label: group.label, symbol: group.symbol, actions: group.actions)
      }
    }
  }
}
