import Foundation

/// How a declared secret is written into its target file.
public enum SecretFormat: String, Decodable, Sendable, Equatable {
  /// The secret value alone, followed by a newline.
  case raw
  /// A `<env_key>="<escaped>"` line in a dotenv-style file.
  case env
  /// A `<key> = "<escaped>"` entry in a TOML file, optionally under `[<section>]`.
  case tomlKey = "toml_key"
}

/// One secret a manifest declares in `secrets`, baked into the signed `dock-app.json` so
/// the app's Settings window can prompt for it and write it privately without Terminal.
public struct SecretSpec: Decodable, Sendable, Equatable, Identifiable {
  public let id: String
  /// The label shown in the Settings window.
  public let label: String
  /// Optional one-line guidance shown under the label and in the entry sheet.
  public let help: String?
  /// The target path under `~/` (`~/...`), validated against traversal.
  public let target: String
  /// The file format used when reading status or writing the value.
  public let format: SecretFormat
  /// Required when `format` is `.env`.
  public let envKey: String?
  /// Optional dotted TOML table header when `format` is `.tomlKey`.
  public let section: String?
  /// Required when `format` is `.tomlKey`.
  public let key: String?

  enum CodingKeys: String, CodingKey {
    case id, label, help, target, format, section, key
    case envKey = "env_key"
  }
}

/// Pure path resolution for a secret's `~/...` target: refuses traversal, absolute paths
/// outside `~/`, NUL bytes, and unsafe path characters.
public enum SecretTarget {
  /// The maximum length of the relative suffix after `~/`.
  public static let maxSuffixLength = 256

  /// Resolve *target* (`~/...`) under *home* (an absolute path); nil if *target* or *home*
  /// breaks any safety rule.
  public static func resolve(_ target: String, home: String) -> String? {
    guard let parts = components(target),
      home.hasPrefix("/"), !home.unicodeScalars.contains("\0")
    else { return nil }
    let suffix = parts.joined(separator: "/")
    let base = home.count > 1 && home.hasSuffix("/") ? String(home.dropLast()) : home
    return base == "/" ? "/\(suffix)" : "\(base)/\(suffix)"
  }

  /// The validated relative path components of *target* after `~/`; nil if *target* breaks
  /// any safety rule (missing `~/`, empty, over `maxSuffixLength`, NUL, `.`, `..`, or
  /// unsafe characters).
  public static func components(_ target: String) -> [String]? {
    guard target.hasPrefix("~/") else { return nil }
    let suffix = String(target.dropFirst(2))
    guard !suffix.isEmpty, suffix.count <= maxSuffixLength,
      !suffix.unicodeScalars.contains("\0")
    else { return nil }
    let parts = suffix.split(separator: "/", omittingEmptySubsequences: false)
    guard parts.allSatisfy(isSafePart) else { return nil }
    return parts.map(String.init)
  }

  /// Whether *part* is a non-empty `[A-Za-z0-9._-]+` path component that is neither `.` nor `..`.
  private static func isSafePart(_ part: Substring) -> Bool {
    guard !part.isEmpty, part != ".", part != ".." else { return false }
    return part.utf8.allSatisfy { byte in
      (UInt8(ascii: "A")...UInt8(ascii: "Z")).contains(byte)
        || (UInt8(ascii: "a")...UInt8(ascii: "z")).contains(byte)
        || (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte)
        || byte == UInt8(ascii: ".")
        || byte == UInt8(ascii: "_")
        || byte == UInt8(ascii: "-")
    }
  }
}

/// Why a secret update or removal could not be rendered. Error descriptions never include
/// any secret value.
public enum SecretWriteError: Error, Equatable, Sendable, CustomStringConvertible {
  case invalidValue(String)
  case invalidSpec
  case unreadable
  case tooLarge

  public var description: String {
    switch self {
    case .invalidValue(let reason): return reason
    case .invalidSpec: return "The secret declaration is incomplete."
    case .unreadable: return "The target file is not valid UTF-8."
    case .tooLarge: return "The target file exceeds the size limit."
    }
  }
}

/// Pure status detection and content rendering for declared secrets (no file I/O).
public enum SecretCodec {
  /// The largest target file read or written, in bytes (64 KiB).
  public static let maxBytes = 64 * 1024

  /// Validate a user-entered secret value; returns a user-facing reason, or nil when valid.
  /// Checks unicode scalars directly so CRLF (`\r\n`, one grapheme cluster in Swift) and
  /// control characters are always caught.
  public static func validateValue(_ value: String) -> String? {
    if value.unicodeScalars.contains(where: {
      $0.value < 0x20 || $0.value == 0x7F || $0.value == 0x85
        || $0.value == 0x2028 || $0.value == 0x2029
    }) {
      return "Secret cannot contain line breaks or control characters."
    }
    if value.trimmingCharacters(in: .whitespaces).isEmpty {
      return "Enter a value to save."
    }
    return nil
  }

  /// Whether *spec* appears configured in *fileData* (nil when the target file is missing).
  public static func isConfigured(_ spec: SecretSpec, fileData: Data?) -> Bool {
    guard let text = decodeExisting(fileData) else { return false }
    switch spec.format {
    case .raw:
      return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    case .env:
      guard let envKey = spec.envKey else { return false }
      return envValuePresent(in: text, key: envKey)
    case .tomlKey:
      guard let key = spec.key else { return false }
      return tomlValuePresent(in: text, section: spec.section, key: key)
    }
  }

  /// Render the updated target file bytes with *value* stored for *spec*, preserving
  /// unrelated lines and comments. Never embeds *value* in any error.
  public static func renderUpdate(
    _ spec: SecretSpec, existing: Data?, value: String
  ) -> Result<Data, SecretWriteError> {
    if let reason = validateValue(value) { return .failure(.invalidValue(reason)) }
    let baseText: String
    switch readExisting(existing) {
    case .success(let text): baseText = text
    case .failure(let err): return .failure(err)
    }
    let rendered: String
    switch spec.format {
    case .raw:
      rendered = value + "\n"
    case .env:
      guard let envKey = spec.envKey else { return .failure(.invalidSpec) }
      rendered = updateEnv(baseText, key: envKey, value: value)
    case .tomlKey:
      guard let key = spec.key else { return .failure(.invalidSpec) }
      rendered = updateToml(baseText, section: spec.section, key: key, value: value)
    }
    let bytes = Data(rendered.utf8)
    guard bytes.count <= maxBytes else { return .failure(.tooLarge) }
    return .success(bytes)
  }

  /// Render the target file bytes after clearing *spec*; `.success(nil)` means delete the
  /// file (for `.raw`).
  public static func renderRemoval(
    _ spec: SecretSpec, existing: Data?
  ) -> Result<Data?, SecretWriteError> {
    let baseText: String
    switch readExisting(existing) {
    case .success(let text): baseText = text
    case .failure(let err): return .failure(err)
    }
    switch spec.format {
    case .raw:
      return .success(nil)
    case .env:
      guard let envKey = spec.envKey else { return .failure(.invalidSpec) }
      let lines = splitLines(baseText).filter { !matchesEnvLine($0, key: envKey) }
      return .success(Data(joinLines(lines).utf8))
    case .tomlKey:
      guard let key = spec.key else { return .failure(.invalidSpec) }
      let updated = removeToml(baseText, section: spec.section, key: key)
      return .success(Data(updated.utf8))
    }
  }

  private static func decodeExisting(_ data: Data?) -> String? {
    guard let data, data.count <= maxBytes else { return nil }
    return String(data: data, encoding: .utf8)
  }

  private static func readExisting(_ data: Data?) -> Result<String, SecretWriteError> {
    guard let data else { return .success("") }
    guard data.count <= maxBytes else { return .failure(.tooLarge) }
    guard let text = String(data: data, encoding: .utf8) else { return .failure(.unreadable) }
    return .success(text)
  }

  private static func escapeQuoted(_ value: String) -> String {
    value
      .replacingOccurrences(of: "\\", with: "\\\\")
      .replacingOccurrences(of: "\"", with: "\\\"")
  }

  static func splitLines(_ text: String) -> [String] {
    guard !text.isEmpty else { return [] }
    // Normalize CRLF at the scalar level so Swift's "\r\n" grapheme cluster splits cleanly.
    var scalars = String.UnicodeScalarView()
    var prevCR = false
    for scalar in text.unicodeScalars {
      if scalar == "\r" {
        scalars.append("\n")
        prevCR = true
      } else if scalar == "\n" && prevCR {
        prevCR = false
      } else {
        scalars.append(scalar)
        prevCR = false
      }
    }
    let normalized = String(scalars)
    let stripped = normalized.hasSuffix("\n") ? String(normalized.dropLast()) : normalized
    return stripped.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
  }

  static func joinLines(_ lines: [String]) -> String {
    lines.isEmpty ? "" : lines.joined(separator: "\n") + "\n"
  }

  private static func envAssignment(_ line: String, key: String) -> Substring? {
    var trimmed = line.drop(while: { $0 == " " || $0 == "\t" })
    if trimmed.hasPrefix("export ") {
      trimmed = trimmed.dropFirst("export ".count).drop(while: { $0 == " " || $0 == "\t" })
    }
    guard trimmed.hasPrefix(key) else { return nil }
    let afterKey = trimmed.dropFirst(key.count).drop(while: { $0 == " " || $0 == "\t" })
    guard afterKey.hasPrefix("=") else { return nil }
    return afterKey.dropFirst()
  }

  private static func matchesEnvLine(_ line: String, key: String) -> Bool {
    envAssignment(line, key: key) != nil
  }

  private static func envValuePresent(in text: String, key: String) -> Bool {
    for line in splitLines(text) {
      guard let rhs = envAssignment(line, key: key) else { continue }
      let cleaned = rhs.trimmingCharacters(in: .whitespaces)
      let unquoted = stripQuotes(cleaned)
      if !unquoted.isEmpty { return true }
    }
    return false
  }

  private static func updateEnv(_ text: String, key: String, value: String) -> String {
    let entry = "\(key)=\"\(escapeQuoted(value))\""
    var result: [String] = []
    var replaced = false
    for line in splitLines(text) {
      if matchesEnvLine(line, key: key) {
        if !replaced {
          result.append(entry)
          replaced = true
        }
      } else {
        result.append(line)
      }
    }
    if !replaced { result.append(entry) }
    return joinLines(result)
  }

  private static func stripQuotes(_ text: String) -> String {
    guard text.count >= 2,
      (text.hasPrefix("\"") && text.hasSuffix("\""))
        || (text.hasPrefix("'") && text.hasSuffix("'"))
    else { return text }
    return String(text.dropFirst().dropLast())
  }
}

extension SecretCodec {
  enum TomlHeader {
    case table(String)
    case arrayTable
  }

  static func tomlHeader(_ line: String) -> TomlHeader? {
    let trimmed = line.trimmingCharacters(in: .whitespaces)
    if trimmed.hasPrefix("[[") { return .arrayTable }
    guard trimmed.hasPrefix("["), let close = trimmed.firstIndex(of: "]") else { return nil }
    let name = trimmed[trimmed.index(after: trimmed.startIndex)..<close]
      .trimmingCharacters(in: .whitespaces)
    return .table(name)
  }

  static func tomlAssignment(_ line: String, key: String) -> Substring? {
    let trimmed = line.drop(while: { $0 == " " || $0 == "\t" })
    guard trimmed.hasPrefix(key) else { return nil }
    let afterKey = trimmed.dropFirst(key.count).drop(while: { $0 == " " || $0 == "\t" })
    guard afterKey.hasPrefix("=") else { return nil }
    return afterKey.dropFirst()
  }

  static func applyHeader(
    _ header: TomlHeader, currentSection: inout String?, inArrayTable: inout Bool
  ) {
    switch header {
    case .table(let name):
      currentSection = name
      inArrayTable = false
    case .arrayTable:
      currentSection = nil
      inArrayTable = true
    }
  }

  private static func tomlValuePresent(in text: String, section: String?, key: String) -> Bool {
    var currentSection: String?
    var inArrayTable = false
    for line in splitLines(text) {
      if let header = tomlHeader(line) {
        applyHeader(header, currentSection: &currentSection, inArrayTable: &inArrayTable)
        continue
      }
      guard !inArrayTable, currentSection == section, let rhs = tomlAssignment(line, key: key)
      else { continue }
      let cleaned = rhs.trimmingCharacters(in: .whitespaces)
      if !stripQuotes(cleaned).isEmpty { return true }
    }
    return false
  }

  private static func updateToml(
    _ text: String, section: String?, key: String, value: String
  ) -> String {
    updateTomlEntry(text, section: section, key: key, entry: "\(key) = \"\(escapeQuoted(value))\"")
  }

  static func updateTomlEntry(
    _ text: String, section: String?, key: String, entry: String
  ) -> String {
    var lines = splitLines(text)
    var currentSection: String?
    var inArrayTable = false
    var sectionEnd: Int?

    for index in lines.indices {
      if let header = tomlHeader(lines[index]) {
        if !inArrayTable && currentSection == section && sectionEnd == nil {
          sectionEnd = index
        }
        applyHeader(header, currentSection: &currentSection, inArrayTable: &inArrayTable)
        continue
      }
      if !inArrayTable, currentSection == section, tomlAssignment(lines[index], key: key) != nil {
        lines[index] = entry
        return joinLines(lines)
      }
    }

    guard let section else {
      lines.insert(entry, at: sectionEnd ?? lines.count)
      return joinLines(lines)
    }
    if !inArrayTable && currentSection == section {
      lines.append(entry)
      return joinLines(lines)
    }
    if let insertAt = sectionEnd {
      lines.insert(entry, at: insertAt)
      return joinLines(lines)
    }
    if !lines.isEmpty && !lines[lines.count - 1].isEmpty { lines.append("") }
    lines.append("[\(section)]")
    lines.append(entry)
    return joinLines(lines)
  }

  private static func removeToml(_ text: String, section: String?, key: String) -> String {
    var currentSection: String?
    var inArrayTable = false
    var kept: [String] = []
    for line in splitLines(text) {
      if let header = tomlHeader(line) {
        applyHeader(header, currentSection: &currentSection, inArrayTable: &inArrayTable)
        kept.append(line)
        continue
      }
      if !inArrayTable, currentSection == section, tomlAssignment(line, key: key) != nil {
        continue
      }
      kept.append(line)
    }
    return joinLines(kept)
  }
}
