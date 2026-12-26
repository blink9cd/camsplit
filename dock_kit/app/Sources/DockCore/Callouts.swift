import Foundation

/// How a callout is drawn.
public enum CalloutTone: String, Sendable, Equatable {
  /// An item to review.
  case review
  /// A quiet hint.
  case info
}

/// One of an action's `callouts`, as the status document carries it: a line shown on the
/// action's finished rows whose value *field* exceeds *above*.
public struct CalloutSpec: Decodable, Sendable, Equatable {
  /// A summary group or sum of the declaring action.
  public let field: String
  public let above: Int
  public let tone: CalloutTone
  /// The line, its placeholders filled by ``Callouts``.
  public let text: String
  /// The line shown when *text* names a field the run's record lacks.
  public let fallbackText: String?
  /// The name of the action that settles the item.
  public let action: String?

  enum CodingKeys: String, CodingKey {
    case field, above, tone, text, action
    case fallbackText = "fallback_text"
  }

  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    field = try keyed.decode(String.self, forKey: .field)
    above = try keyed.decodeIfPresent(Int.self, forKey: .above) ?? 0
    // A later kit's tone must not cost the whole status: it reads as the quiet one, which
    // claims nothing the row's count does not.
    tone = CalloutTone(rawValue: try keyed.decode(String.self, forKey: .tone)) ?? .info
    text = try keyed.decode(String.self, forKey: .text)
    fallbackText = try keyed.decodeIfPresent(String.self, forKey: .fallbackText)
    action = try keyed.decodeIfPresent(String.self, forKey: .action)
  }
}

/// A callout as the pane shows it.
public struct ShownCallout: Equatable, Sendable {
  public let tone: CalloutTone
  /// The filled line, no placeholder left in it.
  public let text: String
  /// The name of the action that settles it, or nil when no button does.
  public let action: String?
}

/// Which callouts a row shows, and their lines.
public enum Callouts {
  /// The callouts of *specs* whose field is a whole number above its bound in *values*, in
  /// order, each filled from *values* and *record*'s top-level fields. One whose text and
  /// fallback both name something neither holds is left out, never shown unfilled.
  public static func evaluate(
    specs: [CalloutSpec], values: [String: String], record: JSONValue?
  ) -> [ShownCallout] {
    specs.compactMap { spec in
      guard let count = values[spec.field].flatMap({ Int($0) }), count > spec.above else {
        return nil
      }
      let text =
        fill(spec.text, values: values, record: record)
        ?? spec.fallbackText.flatMap { fill($0, values: values, record: nil) }
      return text.map { ShownCallout(tone: spec.tone, text: $0, action: spec.action) }
    }
  }

  /// Whole-step error lines from a run record as `.review` callouts with no action button.
  public static func forRunErrors(_ errors: [String]) -> [ShownCallout] {
    errors.map { ShownCallout(tone: .review, text: $0, action: nil) }
  }

  /// *template* filled as the kit fills a summary's, or nil when a placeholder cannot be:
  /// `{name}` from *values*, else from *record*; `{name:singular|plural}` the word for
  /// that value; and a doubled brace a literal one. One pass over the template's own text,
  /// so a value that itself holds braces is shown as it is.
  static func fill(_ template: String, values: [String: String], record: JSONValue?) -> String? {
    var filled = ""
    var end = template.startIndex
    // The last alternative is a brace that opens or closes no placeholder.
    for match in template.matches(of: #/\{\{|\}\}|\{([^{}:]+)(?::([^{}]*))?\}|[{}]/#) {
      filled += template[end..<match.range.lowerBound]
      end = match.range.upperBound
      let (whole, name, words) = match.output
      if whole == "{{" || whole == "}}" {
        filled += whole.prefix(1)
        continue
      }
      guard let name = name.map(String.init) else { return nil }
      let text =
        if let words, !words.isEmpty {
          values[name].flatMap { word(for: $0, of: words) }
        } else {
          values[name] ?? recorded(name, in: record)
        }
      guard let text else { return nil }
      filled += text
    }
    return filled + template[end...]
  }

  /// The singular of *words* (`singular|plural`) when *value* is the number 1, else the
  /// plural; nil when *words* is not two words.
  static func word(for value: String, of words: Substring) -> String? {
    let pair = words.split(separator: "|", omittingEmptySubsequences: false)
    guard pair.count == 2, !pair.contains(where: \.isEmpty) else { return nil }
    return String(Int(value) == 1 ? pair[0] : pair[1])
  }

  /// The string, number, or flag *record* holds under the plain key *name* at its top, as
  /// text; nil for anything else.
  static func recorded(_ name: String, in record: JSONValue?) -> String? {
    guard case .object(let fields)? = record, let value = fields[name] else { return nil }
    switch value {
    case .string, .number, .bool: return value.shown
    case .null, .array, .object: return nil
    }
  }
}
