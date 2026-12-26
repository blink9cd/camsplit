import Foundation

/// One boolean switch a manifest declares in `toml_switches`, baked into the signed
/// `dock-app.json` so the app's Settings window can render a native toggle that reads and
/// updates a TOML key under `~/`.
public struct TomlSwitchSpec: Decodable, Sendable, Equatable, Identifiable {
  /// The switch's unique identifier.
  public let id: String
  /// The toggle's label shown in the Settings window.
  public let label: String
  /// The Settings group heading this switch appears under.
  public let group: String
  /// One-line guidance shown under the toggle.
  public let help: String
  /// The target TOML path under `~/` (`~/...`), validated via ``SecretTarget``.
  public let target: String
  /// The dotted TOML table header (for example `"apple"` or `"provider.api"`).
  public let section: String
  /// The bare TOML key name (for example `"enabled"`).
  public let key: String
  /// The value assumed when the target file, section, or key is absent or invalid.
  public let defaultValue: Bool

  enum CodingKeys: String, CodingKey {
    case id, label, group, help, target, section, key
    case defaultValue = "default"
  }

  public init(
    id: String,
    label: String,
    group: String,
    help: String,
    target: String,
    section: String,
    key: String,
    defaultValue: Bool
  ) {
    self.id = id
    self.label = label
    self.group = group
    self.help = help
    self.target = target
    self.section = section
    self.key = key
    self.defaultValue = defaultValue
  }
}

extension SecretCodec {
  /// Read a bare boolean `key = true` / `key = false` inside `[section]` of TOML *text*,
  /// ignoring surrounding whitespace and trailing `# comments`. Returns *defaultValue* when
  /// the section or key is absent or the value is not a bare TOML boolean.
  public static func tomlBoolValue(
    _ text: String, section: String, key: String, defaultValue: Bool
  ) -> Bool {
    var currentSection: String?
    var inArrayTable = false
    for line in splitLines(text) {
      if let header = tomlHeader(line) {
        applyHeader(header, currentSection: &currentSection, inArrayTable: &inArrayTable)
        continue
      }
      guard !inArrayTable, currentSection == section, let rhs = tomlAssignment(line, key: key)
      else { continue }
      return parseTomlBool(rhs) ?? defaultValue
    }
    return defaultValue
  }

  /// Update *key* in `[section]` of TOML *text* to bare `true` or `false`, preserving all
  /// comments and sibling keys. Inserts into `[section]` when the key is absent there, or
  /// appends a new `[section]` block when the section does not exist yet.
  public static func updateTomlBool(
    _ text: String, section: String, key: String, value: Bool
  ) -> String {
    let entry = "\(key) = \(value ? "true" : "false")"
    return updateTomlEntry(text, section: section, key: key, entry: entry)
  }

  /// Parse a bare TOML boolean (`true` or `false`) after `=`, stripping any `# comment`.
  private static func parseTomlBool(_ rhs: Substring) -> Bool? {
    let withoutComment = rhs.firstIndex(of: "#").map { rhs[..<$0] } ?? rhs
    switch withoutComment.trimmingCharacters(in: .whitespaces) {
    case "true": return true
    case "false": return false
    default: return nil
    }
  }
}
