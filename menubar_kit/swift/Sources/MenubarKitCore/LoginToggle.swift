/// Start at login: the tray's own `menubar.py` switches the app's own launchd agent, and
/// switching it off quits the app once the command took (the agent would not start it again
/// until the next login anyway).
public enum LoginToggle {
  /// `menubar.py`'s mode that switches the app's agent on.
  static let enableMode = "enable"
  /// `menubar.py`'s mode that switches it off.
  static let disableMode = "disable"

  /// `python menubar --mode enable|disable`, stopped after `timeoutSeconds`.
  public static func command(
    python: String, menubar: String, turnOn: Bool, timeoutSeconds: Double
  ) -> Command {
    command(
      python: python, prefix: [menubar, "--mode"], turnOn: turnOn,
      timeoutSeconds: timeoutSeconds)
  }

  /// `python` followed by `prefix` and `enable|disable` (for a subcommand CLI), stopped after
  /// `timeoutSeconds`.
  public static func command(
    python: String, prefix: [String], turnOn: Bool, timeoutSeconds: Double
  ) -> Command {
    Command(
      executable: python,
      arguments: prefix + [turnOn ? enableMode : disableMode],
      timeoutSeconds: timeoutSeconds)
  }

  /// Whether the app quits once the command switching Start at login to `turnOn` took: only
  /// when switching it off.
  public static func quitsAfter(turningOn turnOn: Bool) -> Bool {
    !turnOn
  }
}
