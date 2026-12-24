import Foundation

/// The question asked before an action that starts something, spends something, or removes
/// something. `MenuActions.confirm(_:)` asks it.
public struct ConfirmDialog: Sendable, Equatable {
  /// The button that goes ahead with a switch-on.
  public static let switchOnAction = "Switch on"

  /// What is asked about: the agent's or the row's name.
  public let title: String
  /// What going ahead does.
  public let text: String
  /// The button that goes ahead, such as "Run again" or "Clean up".
  public let action: String
  /// Whether going ahead removes something: the button is then drawn so, and Return does not
  /// press it.
  public let destructive: Bool

  /// A dialog titled `title` saying `text`, going ahead on `action`.
  public init(title: String, text: String, action: String, destructive: Bool = false) {
    self.title = title
    self.text = text
    self.action = action
    self.destructive = destructive
  }

  /// The question before the agent `name` is switched on, `detail` saying what that starts.
  public static func switchOn(_ name: String, detail: String) -> ConfirmDialog {
    ConfirmDialog(title: name, text: detail, action: switchOnAction)
  }
}
