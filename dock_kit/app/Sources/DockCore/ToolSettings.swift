import Foundation

/// What kind of control a declared tool setting is, and so what its value may be.
public enum SettingKind: String, Decodable, Sendable {
  /// On or off: a flag when on, nothing when off.
  case switchKind = "switch"
  /// One of a fixed list of words.
  case choice
  /// A number, with optional bounds.
  case number
  /// An absolute folder path.
  case folder
  /// A regular file path (leading `~` expanded).
  case file
  /// One line of text, with an optional full-match pattern.
  case text
}

/// One tool setting a manifest declares, as the kit bakes it into `dock-app.json`: the
/// manifest's own key spellings, each optional key present only when the manifest set it.
/// Its `args` are the kit's to turn into argv, so this side does not read them.
public struct SettingSpec: Decodable, Equatable, Sendable {
  /// The value's key in `tool-settings.json`.
  public let key: String
  /// The form's label.
  public let label: String
  /// The title of the group the form lists it under.
  public let group: String
  public let kind: SettingKind
  /// A choice's words.
  public let choices: [String]?
  /// A number's inclusive bounds.
  public let min: Double?
  public let max: Double?
  /// Whether a number must be whole; nil reads as false.
  public let integer: Bool?
  /// A text's full-match regular expression, as the manifest wrote it.
  public let pattern: String?
  /// The gray text a blank field shows; display only, never a value.
  public let defaultHint: String?
  /// Whether a blank value fails the job; nil reads as false.
  public let required: Bool?

  enum CodingKeys: String, CodingKey {
    case key, label, group, kind, choices, min, max, integer, pattern, required
    case defaultHint = "default_hint"
  }
}

/// A stored tool setting's value: a switch's on or off, a number, or text (a choice, a
/// folder, or a text field). Blank is no value at all, or empty text.
public enum SettingValue: Codable, Equatable, Sendable {
  // swiftlint:disable:next identifier_name - the plan's interface names it `on`, as a switch reads
  case on(Bool)
  case number(Double)
  case text(String)

  /// A JSON boolean, number, or string; anything else is a decoding error.
  public init(from decoder: Decoder) throws {
    let container = try decoder.singleValueContainer()
    if let flag = try? container.decode(Bool.self) {
      self = .on(flag)
    } else if let number = try? container.decode(Double.self) {
      self = .number(number)
    } else {
      self = .text(try container.decode(String.self))
    }
  }

  /// A whole number as a JSON integer, so the kit reads back the number it would write.
  public func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .on(let flag): try container.encode(flag)
    case .number(let number):
      if number == number.rounded(), abs(number) < JSONValue.wholeLimit {
        try container.encode(Int64(number))
      } else {
        try container.encode(number)
      }
    case .text(let text): try container.encode(text)
    }
  }

  /// Whether the number is finite; every switch and text value is.
  var isFinite: Bool {
    guard case .number(let number) = self else { return true }
    return number.isFinite
  }
}

/// The outcome of reading `tool-settings.json`: distinguished so an unreadable or corrupt
/// file is never mistaken for an absent one and silently overwritten on the next edit.
public enum ToolSettingsRead: Equatable, Sendable {
  /// The file was absent (empty dictionary) or held valid values.
  case loaded([String: SettingValue])
  /// A file stood at the path, but was unreadable, oversized, or not the values file's shape.
  case unreadable
}

/// A failure encoding `tool-settings.json` before writing it to disk.
public enum ToolSettingsWriteError: Error, LocalizedError, Equatable, Sendable {
  /// The encoded JSON exceeded ``ToolSettingsFile/maxBytes``.
  case tooLarge(bytes: Int, limit: Int)

  public var errorDescription: String? {
    switch self {
    case .tooLarge(_, let limit):
      return "the settings file would be over \(limit) bytes"
    }
  }
}

/// The values file, `tool-settings.json` in the app's state folder: the declared settings'
/// values, read by the kit's drainer before each job. It is `{"schema": 1, "values":
/// {...}}` and nothing else, keys sorted, ASCII only, so either side reads what the other
/// wrote.
public enum ToolSettingsFile {
  /// The file's name in the state folder.
  public static let fileName = "tool-settings.json"
  /// Message shown when `tool-settings.json` cannot be read, directing to in-app recovery.
  public static let unreadableMessage =
    "The tool settings file could not be read. Reset Settings to start fresh."
  /// The largest file read or written; a bigger one is not one the app wrote.
  public static let maxBytes = 64 * 1024
  /// The file's one schema.
  static let schema = 1
  /// The file's only top-level keys.
  static let topKeys: Set<String> = ["schema", "values"]

  /// The values the file *data* holds, distinguishing an absent file (`nil` -> `.loaded([:])`)
  /// from one that is oversized or malformed (`.unreadable`). A null value is blank and left out.
  public static func load(_ data: Data?) -> ToolSettingsRead {
    guard let data else { return .loaded([:]) }
    guard data.count <= maxBytes,
      case .object(let top)? = try? JSONDecoder().decode(JSONValue.self, from: data),
      Set(top.keys) == topKeys,
      let header = try? JSONDecoder().decode(SchemaHeader.self, from: data),
      header.schema == schema,
      case .object(let fields)? = top["values"],
      hasIntegerSchema(data)
    else { return .unreadable }
    var values: [String: SettingValue] = [:]
    for (key, field) in fields {
      switch field {
      case .null: continue
      case .bool(let flag): values[key] = .on(flag)
      case .number(let number): values[key] = .number(number)
      case .string(let text): values[key] = .text(text)
      case .array, .object: return .unreadable
      }
    }
    return .loaded(values)
  }

  /// The values the file *data* holds; none when it is absent, over the cap, or not the
  /// file's shape. A null value is blank and left out.
  public static func read(_ data: Data?) -> [String: SettingValue] {
    guard case .loaded(let values) = load(data) else { return [:] }
    return values
  }

  /// The file holding *values*, keys sorted, ASCII only, ending in a newline, verified to
  /// stay within ``maxBytes``; throws ``ToolSettingsWriteError/tooLarge(bytes:limit:)`` when
  /// over the cap.
  public static func checkedData(_ values: [String: SettingValue]) throws -> Data {
    let encoded = data(values)
    guard encoded.count <= maxBytes else {
      throw ToolSettingsWriteError.tooLarge(bytes: encoded.count, limit: maxBytes)
    }
    return encoded
  }

  /// The file holding *values*, keys sorted, ASCII only, ending in a newline. A number
  /// that is not finite has no JSON form, and no check passes it, so it is left out.
  /// Dropping the keys no setting declares is the caller's (``known(_:declared:)``).
  public static func data(_ values: [String: SettingValue]) -> Data {
    let document = Document(schema: schema, values: values.filter { $0.value.isFinite })
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    // Every value left is a finite number, a bool, or a string, each of which encodes, and
    // the encoder writes UTF-8.
    let encoded = (try? encoder.encode(document)) ?? Data()  // coverage: ignore: never fails
    let text = String(bytes: encoded, encoding: .utf8) ?? ""  // coverage: ignore: always UTF-8
    return Data((asciiOnly(text) + "\n").utf8)
  }

  /// *values* with only the keys *specs* declare.
  public static func known(
    _ values: [String: SettingValue], declared specs: [SettingSpec]
  ) -> [String: SettingValue] {
    let keys = Set(specs.map(\.key))
    return values.filter { keys.contains($0.key) }
  }

  /// The file's URL in the state folder *stateDir*.
  public static func path(stateDir: URL) -> URL {
    stateDir.appending(path: fileName, directoryHint: .notDirectory)
  }

  /// Sibling backup file name used when moving an unreadable settings file aside.
  public static func backupFileName(
    fileName: String = fileName, stamp: String, suffix: String
  ) -> String {
    "\(fileName).corrupt-\(stamp)-\(suffix)"
  }

  /// *json* with every scalar past ASCII written as its UTF-16 `\u` escapes, as the kit
  /// writes it. Such a scalar only ever stands inside a JSON string, where the escape
  /// means the same text.
  static func asciiOnly(_ json: String) -> String {
    var out = ""
    for scalar in json.unicodeScalars {
      guard scalar.isASCII else {
        for unit in String(scalar).utf16 { out += String(format: "\\u%04x", unit) }
        continue
      }
      out.unicodeScalars.append(scalar)
    }
    return out
  }

  /// Decodes `schema` strictly as an integer, refusing `1.5` and `true`.
  struct SchemaHeader: Decodable {
    let schema: Int
  }

  /// Whether every top-level `"schema"` token in *data* consists solely of ASCII digits
  /// (refusing `1.0`, `1e0`, and duplicate non-integer `"schema"` entries).
  static func hasIntegerSchema(_ data: Data) -> Bool {
    let bytes = Array(data)
    var index = 0
    var depth = 0
    var found = false
    while index < bytes.count {
      let byte = bytes[index]
      if byte == UInt8(ascii: "\"") {
        let end = skipString(bytes, from: index)
        if depth == 1, let isInt = checkSchemaValue(bytes: bytes, keyStart: index, keyEnd: end) {
          guard isInt else { return false }
          found = true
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

  /// If the string token `bytes[keyStart..<keyEnd]` is a `"schema"` key followed by `:`,
  /// return whether its value token is a plain integer; otherwise return nil.
  private static func checkSchemaValue(bytes: [UInt8], keyStart: Int, keyEnd: Int) -> Bool? {
    var after = keyEnd
    while after < bytes.count, isJSONSpace(bytes[after]) { after += 1 }
    guard after < bytes.count, bytes[after] == UInt8(ascii: ":") else { return nil }
    let keyData = Data(bytes[keyStart..<keyEnd])
    guard (try? JSONDecoder().decode(String.self, from: keyData)) == "schema" else { return nil }
    var start = after + 1
    while start < bytes.count, isJSONSpace(bytes[start]) { start += 1 }
    return isIntegerToken(bytes, from: start)
  }

  /// The index after the closing quote of the JSON string starting at *openQuote*.
  static func skipString(_ bytes: [UInt8], from openQuote: Int) -> Int {
    var index = openQuote + 1
    while index < bytes.count {
      if bytes[index] == UInt8(ascii: "\\") {
        index += 2
        continue
      }
      if bytes[index] == UInt8(ascii: "\"") { return index + 1 }
      index += 1
    }
    return bytes.count
  }

  /// Whether *byte* is JSON whitespace (space, tab, LF, CR).
  static func isJSONSpace(_ byte: UInt8) -> Bool {
    byte == 0x20 || byte == 0x09 || byte == 0x0A || byte == 0x0D
  }

  /// Whether the JSON token at *start* consists solely of ASCII digits.
  static func isIntegerToken(_ bytes: [UInt8], from start: Int) -> Bool {
    var index = start
    while index < bytes.count {
      let byte = bytes[index]
      if byte == UInt8(ascii: ",") || byte == UInt8(ascii: "}") || isJSONSpace(byte) {
        break
      }
      if byte < UInt8(ascii: "0") || byte > UInt8(ascii: "9") { return false }
      index += 1
    }
    return index > start
  }

  /// The file's shape, for the encoder.
  struct Document: Encodable {
    let schema: Int
    let values: [String: SettingValue]
  }
}
