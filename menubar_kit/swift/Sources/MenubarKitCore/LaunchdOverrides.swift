import Foundation

/// launchd's per-user override table: the one authoritative answer to whether an agent's
/// switch is on.
///
/// A tray's status file says how an agent is doing, not whether it is switched off, and the
/// tray's own agent has no row there at all. A switch command writes launchd's override, so
/// the tray reads the override back, through `launchctl print-disabled`, which changes
/// nothing.
public enum LaunchdOverrides {
  /// The longest the query may take, in seconds. It answers from launchd's memory, at once
  /// on a quiet machine, but a busy one can take tens of seconds over a good answer.
  public static let timeoutSeconds: Double = 60
  /// launchctl's path, absolute, since a tray starts with launchd's short `PATH`.
  static let launchctl = "/bin/launchctl"
  /// What separates an entry's quoted label from its word.
  static let arrow = " => "

  /// `launchctl print-disabled gui/<uid>`: the overrides of the user's own domain.
  public static func command(uid: UInt32) -> Command {
    Command(
      executable: launchctl, arguments: ["print-disabled", "gui/\(uid)"],
      timeoutSeconds: timeoutSeconds)
  }

  /// Every label the answer lists, true when it is disabled. A line that is not one
  /// `"label" => word` entry, the header and the closing brace among them, is skipped.
  public static func parse(_ output: Data) -> [String: Bool] {
    // A lossy decode: one bad byte in another agent's label must not hide every entry.
    // swiftlint:disable:next optional_data_string_conversion
    let text = String(decoding: output, as: UTF8.self)
    var disabled: [String: Bool] = [:]
    for line in text.split(whereSeparator: \.isNewline) {
      if let found = entry(line) { disabled[found.label] = found.disabled }
    }
    return disabled
  }

  /// Whether `label` is switched on: launchd runs an agent that has no override.
  public static func isOn(_ label: String, in disabled: [String: Bool]) -> Bool {
    !(disabled[label] ?? false)
  }

  /// One entry's label and whether it is disabled, or nil for any other line. launchd has
  /// written the word as `disabled`/`enabled` and, in older releases, `true`/`false`.
  static func entry(_ line: Substring) -> (label: String, disabled: Bool)? {
    let parts = line.trimmingCharacters(in: .whitespaces).components(separatedBy: arrow)
    guard parts.count == 2, parts[0].hasPrefix("\""), parts[0].hasSuffix("\"") else {
      return nil
    }
    let label = String(parts[0].dropFirst().dropLast())
    switch parts[1] {
    case "disabled", "true": return (label, true)
    case "enabled", "false": return (label, false)
    default: return nil
    }
  }
}
