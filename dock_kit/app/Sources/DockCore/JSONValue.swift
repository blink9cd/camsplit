import Foundation

/// Any JSON value, decoded whole, so a run record of any shape can be read field by field
/// through the dotted paths a manifest names, never through a type that names its fields.
public indirect enum JSONValue: Decodable, Equatable, Sendable {
  case null
  case bool(Bool)
  case number(Double)
  case string(String)
  case array([JSONValue])
  case object([String: JSONValue])

  /// Each JSON kind in turn; a JSON text is always one of them.
  public init(from decoder: Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      self = .null
    } else if let flag = try? container.decode(Bool.self) {
      self = .bool(flag)
    } else if let number = try? container.decode(Double.self) {
      self = .number(number)
    } else if let text = try? container.decode(String.self) {
      self = .string(text)
    } else if let items = try? container.decode([JSONValue].self) {
      self = .array(items)
    } else {
      self = .object(try container.decode([String: JSONValue].self))
    }
  }

  /// The value at a dotted path (`after.check.flags`), or nil when any step along it is
  /// missing or is not an object. A present `null` is `.null`, never nil.
  public func value(at path: String) -> JSONValue? {
    var current = self
    for part in path.split(separator: ".", omittingEmptySubsequences: false) {
      guard case .object(let fields) = current, let next = fields[String(part)] else {
        return nil
      }
      current = next
    }
    return current
  }

  /// The value as one line of text, for a cell or a message: a string as itself, a whole
  /// number without a fraction, and anything else in its JSON form.
  public var shown: String {
    switch self {
    case .null: return "null"
    case .bool(let flag): return flag ? "true" : "false"
    case .number(let number): return Self.shown(number)
    case .string(let text): return text
    case .array(let items): return "[" + items.map(\.shown).joined(separator: ", ") + "]"
    case .object(let fields):
      let pairs = fields.sorted { $0.key < $1.key }.map { "\($0.key): \($0.value.shown)" }
      return "{" + pairs.joined(separator: ", ") + "}"
    }
  }

  /// The largest magnitude a whole number is shown without a fraction: beyond it a Double no
  /// longer holds every whole number exactly.
  static let wholeLimit = 9_007_199_254_740_992.0

  /// A number as text: `2`, not `2.0`, while it is whole and exact.
  static func shown(_ number: Double) -> String {
    if number == number.rounded(), abs(number) < wholeLimit {
      return String(Int64(number))
    }
    return String(number)
  }
}
