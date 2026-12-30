import Foundation

/// Distinguishes a silent `launchd` LaunchAgent login startup from an interactive
/// Finder, Spotlight, or Dock launch without hardcoding a bundle or service label.
public enum LaunchContext {
  /// Environment variable populated by `launchd` with the running job's XPC service name.
  static let xpcServiceNameKey = "XPC_SERVICE_NAME"

  /// Returns `true` when the process was started directly by its own `launchd` LaunchAgent
  /// (`XPC_SERVICE_NAME` equals `label`), and `false` for interactive launches (where
  /// LaunchServices sets `application.<bundle-id>.<pid>...`, `"0"`, or omits the variable).
  public static func isLaunchAgent(
    environment: [String: String] = ProcessInfo.processInfo.environment,
    label: String? = Bundle.main.bundleIdentifier
  ) -> Bool {
    guard let label, !label.isEmpty else { return false }
    return environment[xpcServiceNameKey] == label
  }
}
