/// One agent a tray's Settings switch: as the tray's installer writes it into the settings
/// document's `agents` list, `{label, name, confirm_on}`.
public struct AgentSetting: Decodable, Equatable, Sendable {
  /// The agent's launchd label.
  public let label: String
  /// The name shown beside the switch.
  public let name: String
  /// Whether switching it on asks first (JSON `confirm_on`): an agent that starts costly
  /// work on its own schedule does.
  public let confirmOn: Bool

  private enum CodingKeys: String, CodingKey {
    case label, name
    case confirmOn = "confirm_on"
  }

  /// A switch for `label`, shown as `name`, asking first when `confirmOn`.
  public init(label: String, name: String, confirmOn: Bool) {
    self.label = label
    self.name = name
    self.confirmOn = confirmOn
  }
}
