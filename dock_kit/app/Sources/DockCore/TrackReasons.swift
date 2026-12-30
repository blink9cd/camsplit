import Foundation

/// The gray lines under a row worth a look: why it was flagged, why it failed, or what its
/// outcome means, each worded by the manifest's `reasons` and `notes`, never in code. And
/// the lines the record itself words: what a run changed in a track, and its own notes.
public enum TrackReasons {
  /// The most lines a row shows; past it the last line counts the rest.
  public static let maxLines = 5

  /// The lines for one track: each reason source in spec order, then the outcome's note;
  /// past ``maxLines``, the last line reads `and <n> more`.
  public static func lines(track: JSONValue, outcome: String, spec: TracksSpec) -> [String] {
    var lines = spec.reasons.flatMap { source in
      let target: JSONValue? = source.path.isEmpty ? track : track.value(at: source.path)
      return objects(at: target).map { fill(source.text, from: $0) }
    }
    if let note = spec.notes[outcome] { lines.append(note) }
    return capped(lines)
  }

  /// What the run changed in *track*, as the list at *path* words it, capped as
  /// ``lines(track:outcome:spec:)`` is; none without a path.
  static func changes(track: JSONValue, path: String?) -> [String] {
    capped(path.map { recorded(track.value(at: $0)) } ?? [])
  }

  /// Each entry of the list *value* as a line, by ``shown(_:)``, so an entry that is no
  /// text is never hidden; none for anything but a list.
  static func recorded(_ value: JSONValue?) -> [String] {
    guard case .array(let entries)? = value else { return [] }
    return entries.map { shown($0) }
  }

  /// *lines*, or past ``maxLines`` the first of them and `and <n> more`.
  static func capped(_ lines: [String]) -> [String] {
    guard lines.count > maxLines else { return lines }
    let shown = maxLines - 1
    return Array(lines.prefix(shown)) + ["and \(lines.count - shown) more"]
  }

  /// What a reason path reaches, as the values that each give one line: an object gives
  /// itself, a list each of its entries, and anything else, a missing field included, none.
  /// A list entry that is not an object still gives its line, every placeholder in it
  /// unavailable, so a flag of a shape the manifest did not expect is never hidden.
  static func objects(at value: JSONValue?) -> [JSONValue] {
    guard let value else { return [] }
    switch value {
    case .object: return [value]
    case .array(let items): return items
    default: return []
    }
  }

  /// *template* with each `{name}` filled from that key of *object*: a string as itself, a
  /// number or flag as text, and anything else, a missing key included, `unavailable`. Doubled
  /// literal braces `{{` and `}}` unescape to `{` and `}` in a single pass. Text in braces
  /// that is not a plain lowercase name stays as written.
  static func fill(_ template: String, from object: JSONValue) -> String {
    template.replacing(#/\{\{|\}\}|\{([a-z_][a-z0-9_]*)\}/#) { match in
      if match.output.0 == "{{" { return "{" }
      if match.output.0 == "}}" { return "}" }
      guard let name = match.output.1 else {  // coverage: ignore: 3rd alt binds group 1
        return String(match.output.0)
      }
      return shown(object.value(at: String(name)))
    }
  }

  /// One placeholder's text.
  static func shown(_ value: JSONValue?) -> String {
    guard let value else { return TrackRecord.unavailable }
    switch value {
    case .string(let text): return text
    case .number, .bool: return value.shown
    default: return TrackRecord.unavailable
    }
  }
}
