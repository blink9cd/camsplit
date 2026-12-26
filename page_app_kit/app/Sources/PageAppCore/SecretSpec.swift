import Foundation

/// One manifest-declared secret stored under the user's home folder.
///
/// The Swift app collects values only through a native secure sheet and writes them atomically
/// with user-only permissions; secret values never enter JavaScript or HTML.
public struct SecretSpec: Decodable, Equatable, Sendable {
  /// Stable identifier matching `^[a-z][a-z0-9-]{0,31}$`.
  public let id: String
  /// Human-readable label shown in the native secret sheet (1 to 80 characters).
  public let label: String
  /// Optional guidance text shown in the sheet (at most 400 characters; newlines allowed).
  public let help: String
  /// Home-relative target path (`~/...`), never containing `..`, `.`, `\`, or control chars.
  public let target: String
  // prose: ignore[review-tag] ASCII env-var regex
  /// Optional environment variable name (`^[A-Z][A-Z0-9_]{0,63}$`) for `KEY=VALUE\n` format.
  public let envKey: String?
  /// User-only POSIX file mode (`0o600` by default, or `0o400`).
  public let mode: UInt16

  static let maxSecrets = 16
  static let maxID = 32
  static let maxLabel = 80
  static let maxHelp = 400
  static let maxEnvKey = 64
  public static let defaultMode: UInt16 = 0o600
  public static let allowedModes: Set<UInt16> = [0o400, 0o600]

  enum CodingKeys: String, CodingKey {
    case id
    case label
    case help
    case target
    case envKey = "env_key"
    case mode
  }

  /// A secret spec as given; decoding holds it to the contract rules.
  public init(
    id: String, label: String, help: String = "", target: String, envKey: String? = nil,
    mode: UInt16 = defaultMode
  ) {
    self.id = id
    self.label = label
    self.help = help
    self.target = target
    self.envKey = envKey
    self.mode = mode
  }

  /// Decode one secret spec, refusing malformed ids, labels, help text, targets, env keys, or
  /// non-user-only modes.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    id = try container.decode(String.self, forKey: .id)
    label = try container.decode(String.self, forKey: .label)
    help = try container.decodeIfPresent(String.self, forKey: .help) ?? ""
    target = try container.decode(String.self, forKey: .target)
    envKey = try container.decodeIfPresent(String.self, forKey: .envKey)
    mode = try container.decodeIfPresent(UInt16.self, forKey: .mode) ?? Self.defaultMode
    if let (field, problem) = problem() {
      throw DecodingError.dataCorruptedError(
        forKey: field, in: container, debugDescription: problem)
    }
  }

  /// The first invalid field and why, or nil when valid.
  func problem() -> (CodingKeys, String)? {
    if !MenuItemSpec.isWellFormedID(id) {
      return (.id, "secret id must match ^[a-z][a-z0-9-]{0,31}$")
    }
    let labelScalars = label.unicodeScalars
    let labelTrimmed = label.trimmingCharacters(in: .whitespacesAndNewlines)
    if !(1...Self.maxLabel).contains(labelScalars.count) || labelTrimmed.isEmpty
      || labelScalars.contains(where: isControlOrFormat)
    {
      return (.label, "secret label must be 1 to 80 non-blank characters with no control/format")
    }
    let helpScalars = help.unicodeScalars
    if helpScalars.count > Self.maxHelp
      || helpScalars.contains(where: { $0 != "\n" && isControlOrFormat($0) })
    {
      return (
        .help,
        "secret help must be at most 400 characters with no control/format but newline"
      )
    }
    if Self.relativeComponents(of: target) == nil {
      return (.target, "secret target must be a clean ~/ relative path")
    }
    if let envKey, !Self.isWellFormedEnvKey(envKey) {
      // prose: ignore[review-tag] ASCII env-var regex
      return (.envKey, "secret env_key must match ^[A-Z][A-Z0-9_]{0,63}$")
    }
    if !Self.allowedModes.contains(mode) {
      return (.mode, "secret mode must be user-only (0600 or 0400)")
    }
    return nil
  }

  /// Why a list of secret specs is refused as a whole, or nil when valid.
  static func secretsProblem(_ secrets: [SecretSpec]) -> String? {
    if secrets.count > maxSecrets {
      return "secrets may hold at most \(maxSecrets) entries"
    }
    if Set(secrets.map(\.id)).count != secrets.count {
      return "secrets repeats an id"
    }
    let foldedTargets = secrets.map {
      $0.target.precomposedStringWithCanonicalMapping.lowercased()
    }
    if Set(foldedTargets).count != foldedTargets.count {
      return "secrets repeats a target path"
    }
    return nil
  }

  /// Split a `~/...` target into plain relative path components, or nil when invalid.
  public static func relativeComponents(of target: String) -> [String]? {
    guard target.hasPrefix("~/") else { return nil }
    let rest = String(target.dropFirst(2))
    guard !rest.isEmpty, !rest.contains("\\"),
      !rest.unicodeScalars.contains(where: isControlOrFormat)
    else { return nil }
    let parts = rest.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
    guard parts.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) else { return nil }
    return parts
  }

  // prose: ignore[review-tag] ASCII env-var regex
  /// Whether `key` matches `^[A-Z][A-Z0-9_]{0,63}$` as ASCII.
  static func isWellFormedEnvKey(_ key: String) -> Bool {
    let scalars = key.unicodeScalars
    guard let first = scalars.first, ("A"..."Z").contains(first), scalars.count <= maxEnvKey else {
      return false
    }
    return scalars.allSatisfy {
      ("A"..."Z").contains($0) || ("0"..."9").contains($0) || $0 == "_"
    }
  }
}

/// Safe metadata returned to the WebView for a declared secret; never holds the secret value.
public struct SecretStatus: Equatable, Sendable {
  public let id: String
  public let configured: Bool
  public let modeOK: Bool

  public init(id: String, configured: Bool, modeOK: Bool) {
    self.id = id
    self.configured = configured
    self.modeOK = modeOK
  }
}

/// Failure modes for secret storage operations; descriptions never contain secret values.
public enum SecretError: Error, Equatable, Sendable, CustomStringConvertible {
  case invalidTarget(String)
  case symlinkRefused(String)
  case invalidValue(String)
  case ioFailure(String)

  public var description: String {
    switch self {
    case .invalidTarget(let msg), .symlinkRefused(let msg), .invalidValue(let msg),
      .ioFailure(let msg):
      msg
    }
  }
}
