import Foundation

/// Per-item status token in a schema-1 global-action record.
public enum GlobalRecordStatus: String, Decodable, Equatable, Sendable {
  // swiftlint:disable:next identifier_name - schema-1 JSON status token is literally "ok"
  case ok
  case warn
  case fail
  case info
}

/// Allowlisted inline fix-action kinds on a global-action record row.
public enum GlobalRecordActionKind: String, Decodable, Equatable, Sendable {
  case openSettings = "open-settings"
  case resetSettings = "reset-settings"
  case runGlobal = "run-global"
  case openSecret = "open-secret"
  case reveal
}

/// A validated inline fix action resolved against the live manifest declarations.
public enum ResolvedGlobalAction: Equatable, Sendable {
  case openSettings(key: String?)
  case resetSettings
  case runGlobal(ActionInfo)
  case openSecret(id: String)
  case reveal(path: String)
}

/// One inline fix button attached to a row inside a global-action record.
public struct GlobalRecordAction: Equatable, Sendable {
  public let label: String
  public let kind: GlobalRecordActionKind
  public let target: String?

  public init(label: String, kind: GlobalRecordActionKind, target: String? = nil) {
    self.label = label
    self.kind = kind
    self.target = target
  }

  /// Resolve this action against declared global actions and secrets, or nil when refused.
  public func resolve(in status: StatusDocument?, secrets: [SecretSpec]) -> ResolvedGlobalAction? {
    switch kind {
    case .openSettings:
      return .openSettings(key: target)
    case .resetSettings:
      return target == nil ? .resetSettings : nil
    case .runGlobal:
      guard let target,
        let action = status?.globalActions.first(where: { $0.name == target })
      else { return nil }
      return .runGlobal(action)
    case .openSecret:
      guard let target, secrets.contains(where: { $0.id == target }) else { return nil }
      return .openSecret(id: target)
    case .reveal:
      guard let target, target.hasPrefix("/"),
        target.unicodeScalars.count <= GlobalRecordDecode.maxDetailChars,
        !target.unicodeScalars.contains(where: SettingCheck.isForbiddenControl)
      else {
        return nil
      }
      return .reveal(path: target)
    }
  }
}

/// One row inside a schema-1 global-action record.
public struct GlobalRecordItem: Identifiable, Equatable, Sendable {
  public let id: Int
  public let name: String
  public let status: GlobalRecordStatus
  public let badge: String?
  public let detail: String
  public let action: GlobalRecordAction?

  public init(
    id: Int, name: String, status: GlobalRecordStatus, badge: String? = nil,
    detail: String = "", action: GlobalRecordAction? = nil
  ) {
    self.id = id
    self.name = name
    self.status = status
    self.badge = badge
    self.detail = detail
    self.action = action
  }
}

/// A structured schema-1 JSON record emitted by a global dock action.
public struct GlobalRecord: Equatable, Sendable {
  public let schema: Int
  public let title: String?
  public let summary: String?
  public let items: [GlobalRecordItem]

  public init(
    schema: Int = GlobalRecordDecode.schema, title: String? = nil, summary: String? = nil,
    items: [GlobalRecordItem]
  ) {
    self.schema = schema
    self.title = title
    self.summary = summary
    self.items = items
  }
}

/// Strict decoder for schema-1 global-action records saved under `<state>/records/`.
public enum GlobalRecordDecode {
  /// The one supported schema version.
  public static let schema = 1
  /// Maximum record byte size accepted (512 KiB).
  public static let maxBytes = 512 * 1024
  /// Maximum number of item rows accepted.
  public static let maxItems = 500
  /// Per-field Unicode scalar limits matching `dk_global_record.py`.
  public static let maxTitleChars = 120
  public static let maxSummaryChars = 400
  public static let maxItemNameChars = 200
  public static let maxBadgeChars = 32
  public static let maxDetailChars = 1000
  public static let maxActionLabelChars = 60
  public static let maxSettingsTargetChars = 64
  private static let maxActionNameChars = 32
  private static let maxSecretIDChars = 40

  private static let allowedTopKeys: Set<String> = ["schema", "title", "summary", "items"]
  private static let allowedItemKeys: Set<String> = ["name", "status", "badge", "detail", "action"]
  private static let allowedActionKeys: Set<String> = ["label", "kind", "target"]

  /// Decodes `schema` strictly as an integer, refusing booleans, strings, and fractions.
  private struct SchemaHeader: Decodable {
    let schema: Int
  }

  /// Decode *data* into a validated ``GlobalRecord``, or why it is unavailable.
  public static func decode(_ data: Data) -> Result<GlobalRecord, RecordUnavailable> {
    guard data.count <= maxBytes else { return .failure(.tooLarge) }
    guard case .object(let fields)? = try? JSONDecoder().decode(JSONValue.self, from: data),
      Set(fields.keys).isSubset(of: allowedTopKeys)
    else { return .failure(.unreadable) }
    guard let header = try? JSONDecoder().decode(SchemaHeader.self, from: data),
      header.schema == schema,
      hasIntegerSchema(data)
    else {
      return .failure(.format(fields["schema"]?.shown ?? TrackRecord.noFormat))
    }
    guard case .array(let rawItems)? = fields["items"], rawItems.count <= maxItems else {
      return .failure(.missingList)
    }
    guard let title = optionalCleanString(fields["title"], maxChars: maxTitleChars),
      let summary = optionalCleanString(fields["summary"], maxChars: maxSummaryChars)
    else { return .failure(.unreadable) }
    var items: [GlobalRecordItem] = []
    items.reserveCapacity(rawItems.count)
    for (index, entry) in rawItems.enumerated() {
      guard let item = decodeItem(id: index, entry: entry) else {
        return .failure(.unreadable)
      }
      items.append(item)
    }
    return .success(GlobalRecord(schema: schema, title: title, summary: summary, items: items))
  }

  /// Decode one item object, or nil when malformed.
  private static func decodeItem(id: Int, entry: JSONValue) -> GlobalRecordItem? {
    guard case .object(let fields) = entry,
      Set(fields.keys).isSubset(of: allowedItemKeys),
      case .string(let name)? = fields["name"],
      isCleanText(name, maxChars: maxItemNameChars, allowNewline: false, nonempty: true),
      case .string(let statusText)? = fields["status"],
      let status = GlobalRecordStatus(rawValue: statusText),
      let badge = optionalCleanString(fields["badge"], maxChars: maxBadgeChars),
      let detail = optionalCleanString(
        fields["detail"], maxChars: maxDetailChars, allowNewline: true)
    else { return nil }
    let action: GlobalRecordAction?
    if let rawAction = fields["action"], rawAction != .null {
      guard let parsed = decodeAction(rawAction) else { return nil }
      action = parsed
    } else {
      action = nil
    }
    return GlobalRecordItem(
      id: id, name: name, status: status, badge: badge, detail: detail ?? "", action: action)
  }

  /// Decode one inline action object, or nil when malformed or disallowed.
  private static func decodeAction(_ value: JSONValue) -> GlobalRecordAction? {
    guard case .object(let fields) = value,
      Set(fields.keys).isSubset(of: allowedActionKeys),
      case .string(let label)? = fields["label"],
      isCleanText(label, maxChars: maxActionLabelChars, allowNewline: false, nonempty: true),
      case .string(let kindText)? = fields["kind"],
      let kind = GlobalRecordActionKind(rawValue: kindText),
      let target = optionalString(fields["target"])
    else { return nil }
    guard isValidTarget(kind: kind, target: target) else { return nil }
    return GlobalRecordAction(label: label, kind: kind, target: target)
  }

  /// Validate an inline action's target against the Python-side rules for *kind*.
  private static func isValidTarget(kind: GlobalRecordActionKind, target: String?) -> Bool {
    switch kind {
    case .resetSettings:
      return target == nil
    case .openSettings:
      guard let target else { return true }
      return isCleanText(
        target, maxChars: maxSettingsTargetChars, allowNewline: false, nonempty: true)
    case .runGlobal:
      guard let target else { return false }
      return matchesIdentifier(target, maxLength: maxActionNameChars, separator: "-")
    case .openSecret:
      guard let target else { return false }
      return matchesIdentifier(target, maxLength: maxSecretIDChars, separator: "_")
    case .reveal:
      guard let target, target.hasPrefix("/") else { return false }
      return isCleanText(target, maxChars: maxDetailChars, allowNewline: false)
    }
  }

  /// Match `\A[a-z][a-z0-9<separator>]{0,<maxLength - 1>}\Z` without regex overhead.
  private static func matchesIdentifier(
    _ text: String, maxLength: Int, separator: Character
  ) -> Bool {
    let scalars = Array(text.unicodeScalars)
    guard let first = scalars.first, scalars.count <= maxLength,
      first >= "a", first <= "z"
    else { return false }
    let sep = separator.unicodeScalars.first
    return scalars.dropFirst().allSatisfy { scalar in
      (scalar >= "a" && scalar <= "z") || (scalar >= "0" && scalar <= "9") || scalar == sep
    }
  }

  /// Whether *text* fits *maxChars* Unicode scalars and contains no forbidden characters.
  static func isCleanText(
    _ text: String, maxChars: Int, allowNewline: Bool, nonempty: Bool = false
  ) -> Bool {
    guard text.unicodeScalars.count <= maxChars else { return false }
    if nonempty, text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return false }
    return !text.unicodeScalars.contains { isForbiddenScalar($0, allowNewline: allowNewline) }
  }

  /// Reject `Cc`/`Cf`/`Cs` everywhere, plus `Zl`/`Zp` on single-line fields; allow `\n` only
  /// when *allowNewline* is true, matching `dk_global_record.py`.
  private static func isForbiddenScalar(_ scalar: Unicode.Scalar, allowNewline: Bool) -> Bool {
    if allowNewline {
      if scalar == "\n" { return false }
      switch scalar.properties.generalCategory {
      case .control, .format, .surrogate: return true
      default: return false
      }
    }
    return SettingCheck.isForbiddenControl(scalar)
  }

  /// Whether every top-level `"schema"` token in *data* consists solely of ASCII digits
  /// (rejecting `1.0`, `1e0`, and duplicate non-integer `"schema"` entries).
  private static func hasIntegerSchema(_ data: Data) -> Bool {
    let bytes = Array(data)
    var index = 0
    var depth = 0
    var found = false
    while index < bytes.count {
      let byte = bytes[index]
      if byte == UInt8(ascii: "\"") {
        let end = ToolSettingsFile.skipString(bytes, from: index)
        if depth == 1 {
          var after = end
          while after < bytes.count, ToolSettingsFile.isJSONSpace(bytes[after]) { after += 1 }
          if after < bytes.count, bytes[after] == UInt8(ascii: ":") {
            let keyData = Data(bytes[index..<end])
            if (try? JSONDecoder().decode(String.self, from: keyData)) == "schema" {
              var start = after + 1
              while start < bytes.count, ToolSettingsFile.isJSONSpace(bytes[start]) { start += 1 }
              guard ToolSettingsFile.isIntegerToken(bytes, from: start) else { return false }
              found = true
            }
          }
        }
        index = end
        continue
      }
      if byte == UInt8(ascii: "{") || byte == UInt8(ascii: "[") {
        depth += 1
      } else if byte == UInt8(ascii: "}") || byte == UInt8(ascii: "]") {
        depth -= 1
      }
      index += 1
    }
    return found
  }

  /// Decode an absent/null/clean-string field: outer optional nil indicates invalid value.
  private static func optionalCleanString(
    _ value: JSONValue?, maxChars: Int, allowNewline: Bool = false
  ) -> String?? {
    guard let value, value != .null else { return .some(nil) }
    guard case .string(let text) = value,
      isCleanText(text, maxChars: maxChars, allowNewline: allowNewline)
    else { return nil }
    return .some(text)
  }

  /// Decode an absent/null/string JSON field: outer optional nil indicates wrong type.
  private static func optionalString(_ value: JSONValue?) -> String?? {
    guard let value, value != .null else { return .some(nil) }
    guard case .string(let text) = value else { return nil }
    return .some(text)
  }
}
