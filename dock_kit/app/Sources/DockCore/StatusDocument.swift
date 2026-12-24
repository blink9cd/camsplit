import Foundation

/// The status document, format 1, as the tool's dock entry prints it with
/// `--mode status --format json`. Keys this layer does not know are ignored, so a later
/// kit can add one without breaking an installed app.
public struct StatusDocument: Decodable, Sendable {
  /// The document's format; always 1 once decoded through ``StatusDecode``.
  public let format: Int
  /// The manifest's `name`.
  public let name: String
  /// The window's title, when the manifest has an `app` section.
  public let displayName: String?
  /// The window's fixed help line, when the manifest has an `app` section.
  public let helpLine: String?
  /// `choose_label` as printed: the Choose button's title, when the manifest names one;
  /// read ``chooseLabel(for:)``.
  private let chooseLabelPrinted: String?
  /// The tool's state folder, absolute.
  public let stateDir: String
  /// The history file, absolute: the file the window watches.
  public let historyFile: String
  /// Where the app records whether it may post notifications.
  public let notificationsFile: String
  /// Whether a drainer holds the queue.
  public let draining: Bool
  /// The jobs waiting, oldest first.
  public let waiting: [WaitingJob]
  /// The job being run, or nil.
  public let running: RunningJob?
  /// The newest finished jobs, newest first.
  public let history: [HistoryRecord]
  /// History lines that were not records, a torn last line included.
  public let skippedHistoryLines: Int
  /// Every record the history file holds, past ``history``'s rows too; nil from a kit
  /// before it was printed.
  public let historyTotal: Int?
  /// `cleared_items` as printed, nil from a kit before it was; read ``clearedItems``.
  private let clearedItemsPrinted: [String]?
  /// The manifest's actions, `run` first, in button order.
  public let actions: [ActionInfo]
  /// Where a run record keeps its tracks, when the manifest says.
  public let tracks: TracksSpec?
  /// Where an item's cover is found, when the manifest says; nil from a kit before covers.
  public let cover: CoverSpec?
  /// Where a run record names its before and after images, when the manifest says.
  public let media: MediaSpec?

  enum CodingKeys: String, CodingKey {
    case format, name, draining, waiting, running, history, actions, tracks, cover, media
    case displayName = "display_name"
    case helpLine = "help_line"
    case chooseLabelPrinted = "choose_label"
    case stateDir = "state_dir"
    case historyFile = "history_file"
    case notificationsFile = "notifications_file"
    case skippedHistoryLines = "skipped_history_lines"
    case historyTotal = "history_total"
    case clearedItemsPrinted = "cleared_items"
  }

  /// The Choose button's title when no manifest names one.
  public static let defaultChooseLabel = "Choose Folder\u{2026}"

  /// The Choose button's title for *status*: its manifest's when it names one, else
  /// ``defaultChooseLabel``, which a window shows too before its first status read.
  public static func chooseLabel(for status: StatusDocument?) -> String {
    status?.chooseLabelPrinted ?? defaultChooseLabel
  }

  /// The items whose newest run Clear Checked or the age-out removed, with no run of them
  /// since: the tool's actions act on an item's newest saved run, so none of
  /// their remaining rows offers one (``Rows/newestJobs(_:)``).
  public var clearedItems: [String] { clearedItemsPrinted ?? [] }

  /// Whether ``history`` lists every record the file holds; true from a kit that does not
  /// say, which listed at most the rows asked for and never more.
  public var listsWholeHistory: Bool {
    historyTotal.map { $0 <= history.count } ?? true
  }

  /// The manifest's global actions (no dropped item), in button order.
  public var globalActions: [ActionInfo] {
    actions.filter(\.isGlobal)
  }
}

/// One job in `pending/`.
public struct WaitingJob: Decodable, Sendable {
  public let jobID: String
  /// The item, an absolute path.
  public let item: String
  /// The action's name.
  public let action: String

  enum CodingKeys: String, CodingKey {
    case item, action
    case jobID = "job_id"
  }
}

/// The job a drainer is running.
public struct RunningJob: Decodable, Sendable {
  public let jobID: String
  public let item: String
  public let action: String
  /// When it started, ISO UTC.
  public let started: String
  /// The rendered progress text, or nil before the tool's first progress line.
  public let progress: String?
  /// The progress pattern's named groups behind ``progress``, each as text; nil before the
  /// first progress line, or from a kit before a running job carried them.
  public let progressValues: [String: String]?
  /// How long the action's stop waits after its signal before it kills, or nil when the
  /// status does not say (a kit from before Stop had a grace).
  public let graceSeconds: Double?
  /// The run's record file, relative to the item, once the tool has named it; nil before
  /// then, or from a kit before a running job carried one.
  public let record: String?
  /// The absolute folder ``record`` is relative to, when an action reads its record under
  /// a folder setting; nil for the item, or from a kit before record bases.
  public let recordBase: String?

  enum CodingKeys: String, CodingKey {
    case item, action, started, progress, record
    case jobID = "job_id"
    case progressValues = "progress_values"
    case graceSeconds = "grace_seconds"
    case recordBase = "record_base"
  }
}

/// One finished job, as the history keeps it. A line written before actions, values, and
/// records existed reads as a `run` with no values and no record.
public struct HistoryRecord: Decodable, Sendable {
  public let jobID: String
  public let item: String
  public let action: String
  public let exitCode: Int
  /// The one-line summary.
  public let summary: String
  public let started: String
  public let ended: String
  /// The summary's groups and sums, as text.
  public let values: [String: String]
  /// The run's record file, relative to the item or to ``recordBase``, or nil.
  public let record: String?
  /// The absolute folder ``record`` is relative to, when an action reads its record under
  /// a folder setting; nil for the item, or from a line written before record bases.
  public let recordBase: String?

  enum CodingKeys: String, CodingKey {
    case item, action, summary, started, ended, values, record
    case jobID = "job_id"
    case exitCode = "exit_code"
    case recordBase = "record_base"
  }

  init(
    jobID: String, item: String, action: String, exitCode: Int, summary: String,
    started: String, ended: String, values: [String: String], record: String?,
    recordBase: String? = nil
  ) {
    self.jobID = jobID
    self.item = item
    self.action = action
    self.exitCode = exitCode
    self.summary = summary
    self.started = started
    self.ended = ended
    self.values = values
    self.record = record
    self.recordBase = recordBase
  }

  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    self.init(
      jobID: try keyed.decode(String.self, forKey: .jobID),
      item: try keyed.decode(String.self, forKey: .item),
      action: try keyed.decodeIfPresent(String.self, forKey: .action) ?? ActionInfo.run,
      exitCode: try keyed.decode(Int.self, forKey: .exitCode),
      summary: try keyed.decode(String.self, forKey: .summary),
      started: try keyed.decode(String.self, forKey: .started),
      ended: try keyed.decode(String.self, forKey: .ended),
      values: try keyed.decodeIfPresent([String: String].self, forKey: .values) ?? [:],
      record: try keyed.decodeIfPresent(String.self, forKey: .record),
      recordBase: try keyed.decodeIfPresent(String.self, forKey: .recordBase))
  }
}

/// Whether an action runs on a dropped item or globally with no item.
public enum ActionScope: String, Decodable, Sendable, Equatable {
  case item
  case global
}

/// One of the manifest's actions, as much of it as the window needs.
public struct ActionInfo: Decodable, Sendable, Equatable {
  /// The action a drop runs; every manifest has it.
  public static let run = "run"
  public let name: String
  /// The button's text.
  public let label: String
  /// The text shown before it runs; its one field is `{item_name}`.
  public let confirm: String?
  /// When it is offered after a run, or nil for always.
  public let offerWhen: OfferWhen?
  /// How this action's own run record is read, when it keeps one the manifest's top-level
  /// `tracks` does not read; nil, or absent from a kit before the field, for that one.
  public let tracks: TracksSpec?
  /// The SF Symbol on its pane button; nil, or absent from a kit before the
  /// field, for the default (``PaneButton/actionSymbol``).
  public let symbol: String?
  /// The actions on whose finished rows it is offered; `[run]` when the kit does not say.
  public let offeredOn: [String]
  /// The pictures its finished rows show, each over another action's button; none when
  /// the kit does not say.
  public let pictures: [PictureInfo]
  /// Where this action's own run record names its images; nil for the manifest's
  /// top-level `media`.
  public let media: MediaSpec?
  /// The lines its finished rows may show about what is left to review; none when the
  /// kit does not say.
  public let callouts: [CalloutSpec]
  /// Whether this action runs on a dropped item (`.item`) or globally (`.global`).
  public let scope: ActionScope

  /// The title of the button that runs a finished item again, on ``run`` alone; nil, or
  /// absent from a kit before the field, for no such button.
  public let againLabel: String?

  /// Whether this action runs globally without a dropped item.
  public var isGlobal: Bool { scope == .global }

  enum CodingKeys: String, CodingKey {
    case name, label, confirm, tracks, symbol, pictures, media, callouts, scope
    case offerWhen = "offer_when"
    case offeredOn = "offered_on"
    case againLabel = "again_label"
  }

  /// An action as a test or a caller builds it; the decoder fills the same fields.
  init(
    name: String, label: String, confirm: String?, offerWhen: OfferWhen?,
    tracks: TracksSpec? = nil, symbol: String? = nil, offeredOn: [String] = [ActionInfo.run],
    pictures: [PictureInfo] = [], media: MediaSpec? = nil, callouts: [CalloutSpec] = [],
    scope: ActionScope = .item, againLabel: String? = nil
  ) {
    self.name = name
    self.label = label
    self.confirm = confirm
    self.offerWhen = offerWhen
    self.tracks = tracks
    self.symbol = symbol
    self.offeredOn = offeredOn
    self.pictures = pictures
    self.media = media
    self.callouts = callouts
    self.scope = scope
    self.againLabel = againLabel
  }

  /// Every key a kit before it printed may be absent or null, and reads as its default.
  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    self.init(
      name: try keyed.decode(String.self, forKey: .name),
      label: try keyed.decode(String.self, forKey: .label),
      confirm: try keyed.decodeIfPresent(String.self, forKey: .confirm),
      offerWhen: try keyed.decodeIfPresent(OfferWhen.self, forKey: .offerWhen),
      tracks: try keyed.decodeIfPresent(TracksSpec.self, forKey: .tracks),
      symbol: try keyed.decodeIfPresent(String.self, forKey: .symbol),
      offeredOn: try keyed.decodeIfPresent([String].self, forKey: .offeredOn) ?? [ActionInfo.run],
      pictures: try keyed.decodeIfPresent([PictureInfo].self, forKey: .pictures) ?? [],
      media: try keyed.decodeIfPresent(MediaSpec.self, forKey: .media),
      callouts: try keyed.decodeIfPresent([CalloutSpec].self, forKey: .callouts) ?? [],
      scope: try keyed.decodeIfPresent(ActionScope.self, forKey: .scope) ?? .item,
      againLabel: try keyed.decodeIfPresent(String.self, forKey: .againLabel))
  }
}

/// An action's offer rule: offered after a run whose value `field` exceeds `above`.
public struct OfferWhen: Decodable, Sendable, Equatable {
  public let field: String
  public let above: Int
  /// What its grayed button says on hover when the rule fails; nil, or absent
  /// from a kit before the field, for the default (``PaneReason/notOffered``).
  public let reason: String?
  /// The causes of a failed rule, each with its own hover text, first holding wins
  /// (``Offer/grayedReason(_:after:)``); none when the kit does not say.
  public let because: [OfferBecause]

  enum CodingKeys: String, CodingKey {
    case field, above, reason, because
  }

  /// A rule as a test builds it; the decoder fills the same fields.
  init(field: String, above: Int, reason: String? = nil, because: [OfferBecause] = []) {
    self.field = field
    self.above = above
    self.reason = reason
    self.because = because
  }

  /// `reason` and `because` may be absent or null, from a kit before either.
  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    self.init(
      field: try keyed.decode(String.self, forKey: .field),
      above: try keyed.decode(Int.self, forKey: .above),
      reason: try keyed.decodeIfPresent(String.self, forKey: .reason),
      because: try keyed.decodeIfPresent([OfferBecause].self, forKey: .because) ?? [])
  }
}

/// One cause of a failed offer rule: when the row's value `field` exceeds `above`, the
/// grayed button says `reason`.
public struct OfferBecause: Decodable, Sendable, Equatable {
  public let field: String
  public let above: Int
  public let reason: String
}

/// Why a status document was not read.
public enum DecodeFailure: Error, Equatable, Sendable, CustomStringConvertible {
  /// Not JSON, or JSON that is not an object.
  case notJSON
  /// `format` is missing or is not 1.
  case unsupportedFormat
  /// A format 1 document with a field missing or of the wrong type, named by its path.
  case malformed(field: String)

  public var description: String {
    switch self {
    case .notJSON: return "the status is not JSON"
    case .unsupportedFormat: return "the status is not format 1"
    case .malformed(let field): return "the status has a bad \(field)"
    }
  }
}

/// Reads a status document, refusing any format but 1.
public enum StatusDecode {
  /// The one format this app reads.
  public static let format = 1

  /// The document in *data*, or why it could not be read.
  public static func decode(_ data: Data) -> Result<StatusDocument, DecodeFailure> {
    let decoder = JSONDecoder()
    guard case .object(let fields)? = try? decoder.decode(JSONValue.self, from: data) else {
      return .failure(.notJSON)
    }
    guard fields["format"] == .number(Double(format)) else {
      return .failure(.unsupportedFormat)
    }
    do {
      return .success(try decoder.decode(StatusDocument.self, from: data))
    } catch let error as DecodingError {
      return .failure(.malformed(field: fieldPath(of: error)))
    } catch {  // coverage: ignore: JSONDecoder throws only DecodingError
      return .failure(.malformed(field: ""))
    }
  }

  /// The dotted path of the field a decoding error names: `waiting.1.action`.
  static func fieldPath(of error: DecodingError) -> String {
    let path: [CodingKey]
    switch error {
    case .keyNotFound(let key, let context): path = context.codingPath + [key]
    case .typeMismatch(_, let context), .valueNotFound(_, let context),
      .dataCorrupted(let context):
      path = context.codingPath
    @unknown default: path = []  // coverage: ignore: no other case exists today
    }
    return path.map { $0.intValue.map(String.init) ?? $0.stringValue }.joined(separator: ".")
  }
}
