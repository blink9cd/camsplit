import Foundation

/// The manifest's `tracks` section, as the status document carries it: where in a run
/// record each track's fields live, as dotted paths, and the tone each outcome is shown in.
public struct TracksSpec: Decodable, Sendable, Equatable {
  /// The record's format field, a dotted path from the record's top.
  public let schemaField: String
  /// The format value this spec reads.
  public let schemaValue: Int
  /// The path of the list of tracks, from the record's top.
  public let listField: String
  /// Each path below is read inside one track.
  public let nameField: String
  public let outcomeField: String
  /// A field that is `null` while the track is not reached.
  public let unreachedField: String
  /// One column per detail.
  public let detailFields: [DetailField]
  /// Paths whose non-empty list marks a track for a look.
  public let lookIfNonempty: [String]
  /// Outcome value to tone: `done`, `quiet`, or `look`.
  public let outcomes: [String: String]
  /// Fields that, holding a given string, replace the shown outcome and set its tone,
  /// ahead of `outcomes` and `lookIfNonempty`; the first that matches wins.
  public let overrides: [OutcomeOverride]
  /// Where a look's gray lines come from, in the order they are shown.
  public let reasons: [ReasonSource]
  /// Outcome value to the one gray line that follows its reasons on a look.
  public let notes: [String: String]
  /// The path in a track of the list of strings saying what the run changed in it.
  public let changesField: String?
  /// The path, from the record's top, of the list of strings about the run as a whole.
  public let runNotesField: String?
  /// The path, from the record's top, of the list of whole-step error strings.
  public let runErrorsField: String?

  enum CodingKeys: String, CodingKey {
    case schema, list, name, outcome, unreached, details, outcomes, overrides, reasons, notes
    case lookIfNonempty = "look_if_nonempty"
    case changesField = "changes"
    case runNotesField = "run_notes"
    case runErrorsField = "run_errors"
  }

  /// The `schema` object: `field` and `equals`.
  struct Schema: Decodable {
    let field: String
    let equals: Int
  }

  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    let schema = try keyed.decode(Schema.self, forKey: .schema)
    schemaField = schema.field
    schemaValue = schema.equals
    listField = try keyed.decode(String.self, forKey: .list)
    nameField = try keyed.decode(String.self, forKey: .name)
    outcomeField = try keyed.decode(String.self, forKey: .outcome)
    unreachedField = try keyed.decode(String.self, forKey: .unreached)
    detailFields = try keyed.decode([DetailField].self, forKey: .details)
    lookIfNonempty = try keyed.decode([String].self, forKey: .lookIfNonempty)
    outcomes = try keyed.decode([String: String].self, forKey: .outcomes)
    // A status from a kit before these keys existed leaves them out: each reads empty.
    overrides = try keyed.decodeIfPresent([OutcomeOverride].self, forKey: .overrides) ?? []
    reasons = try keyed.decodeIfPresent([ReasonSource].self, forKey: .reasons) ?? []
    notes = try keyed.decodeIfPresent([String: String].self, forKey: .notes) ?? [:]
    changesField = try keyed.decodeIfPresent(String.self, forKey: .changesField)
    runNotesField = try keyed.decodeIfPresent(String.self, forKey: .runNotesField)
    runErrorsField = try keyed.decodeIfPresent(String.self, forKey: .runErrorsField)
  }
}

/// One override: when the dotted *path* inside a track holds the string *equals*, the row
/// reads *outcome* in *tone* (`done`, `quiet`, or `look`) and gets no reason lines.
public struct OutcomeOverride: Decodable, Sendable, Equatable {
  public let path: String
  public let equals: String
  public let outcome: String
  public let tone: String
}

/// One source of gray lines: the dotted *path* inside a track, and the *text* each object
/// found there fills, its `{name}` placeholders taken from that object's keys.
public struct ReasonSource: Decodable, Sendable, Equatable {
  public let path: String
  public let text: String
}

/// One detail column: its title and the dotted path of its value inside a track. The
/// manifest writes it as a `[title, path]` pair.
public struct DetailField: Decodable, Sendable, Equatable {
  public let title: String
  public let path: String

  public init(title: String, path: String) {
    self.title = title
    self.path = path
  }

  public init(from decoder: Decoder) throws {
    var pair = try decoder.unkeyedContainer()
    let title = try pair.decode(String.self)
    let path = try pair.decode(String.self)
    // A third part would be a manifest the kit refuses; refuse it here too.
    guard pair.isAtEnd else {
      throw DecodingError.dataCorruptedError(
        in: pair, debugDescription: "a detail is a [title, path] pair")
    }
    self.init(title: title, path: path)
  }
}
