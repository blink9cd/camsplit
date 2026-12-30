import Foundation

/// The actions answered in Swift, never by the backend. Their names are reserved: settings
/// naming one as a backend action are refused (``AppSettings``).
public enum NativeAction: String, CaseIterable, Sendable {
  /// A folder panel; replies `{"path": str | null}`.
  case chooseFolder = "choose-folder"
  /// A file panel, limited to the request's `extensions`; replies `{"path": str | null}`.
  case chooseFile = "choose-file"
  /// A save panel; Swift copies the request's `source` to the chosen destination.
  case saveFile = "save-file"
  /// Show the request's `path` in Finder.
  case reveal
  /// Reopen a recent project at the request's `path`.
  case openRecent = "open-recent"
  /// Stop the running backend action; always accepted.
  case cancel
  /// A warning sheet asking the person to confirm; replies `{"confirmed": bool}`. Like every
  /// native action it never passes through the busy gate.
  case confirm
  /// Open a regular, non-executable file of an allowed extension with its default app.
  case openFile = "open-file"
  /// Open the separate Settings window, optionally naming a target section.
  case openSettings = "open-settings"
  /// Sync a state snapshot to the peer window.
  case syncWindow = "sync-window"
  /// Open the native secure sheet for a declared secret; replies `{id, configured, mode_ok}`.
  case openSecretSheet = "open-secret-sheet"
  /// Query configured/mode status of a declared secret without reading its value.
  case secretStatus = "secret-status"
  /// Render pages of a local PDF file to PNG data URLs via PDFKit.
  case renderPDF = "render-pdf"
}

/// One message the page posted, once it passed every check.
public enum PageMessage: Sendable {
  /// A backend action from the baked allowlist; `request` is the request object as JSON
  /// bytes, ready to be written to the request file.
  case backend(id: String, action: String, request: Data)
  /// A native action; `request` is the request object as JSON bytes, for
  /// ``NativeRequest/decode(_:request:)``.
  case native(id: String, action: NativeAction, request: Data)
}

/// Every way the bridge refuses or fails, each with the `kind` string the page receives.
public enum BridgeError: Error, Equatable, Sendable {
  /// A backend action is already running; holds its name.
  case busy(String)
  /// The action is neither native nor in the baked allowlist; holds the name posted.
  case unknownAction(String)
  /// The message broke the contract (shape, id, size); holds why.
  case badMessage(String)
  /// The run passed its time limit and was killed; holds the limit in seconds.
  case timeout(Double)
  /// The page stopped the run.
  case canceled
  /// The backend did not print its envelope; holds the stderr tail, or a note naming the
  /// exit status when it printed nothing there.
  case backend(String)
  /// A native action failed; holds why.
  case native(String)

  /// The contract's error kind.
  public var kind: String {
    switch self {
    case .busy: "busy"
    case .unknownAction: "unknown-action"
    case .badMessage: "bad-message"
    case .timeout: "timeout"
    case .canceled: "canceled"
    case .backend: "backend"
    case .native: "native"
    }
  }

  /// The line the page shows beside the kind.
  public var detail: String {
    switch self {
    case .busy(let action): "\(action) is running"
    case .unknownAction(let action): "no action named \(action)"
    case .timeout(let seconds): "stopped after its \(String(format: "%g", seconds))-second timeout"
    case .canceled: "stopped"
    case .badMessage(let why), .backend(let why), .native(let why): why
    }
  }
}

/// The message contract's limits and the reasons a message is refused.
enum MessageRule {
  /// The largest encoded message accepted, 4 MiB.
  static let maxBytes = 4_194_304
  /// The longest id accepted; an id is 1 to this many of `A-Z`, `a-z`, `0-9`, and `-`.
  static let maxIDLength = 64
  /// Why a body that is not a JSON object is refused.
  static let notAnObject = "the message is not a JSON object"
  /// Why an oversize message is refused.
  static let oversize = "the message is larger than 4 MiB"
  /// Why a missing or malformed id is refused.
  static let badID = "the id must be 1 to 64 letters, digits, or hyphens"
  /// Why a missing or non-string action is refused.
  static let badAction = "the action must be a string"
  /// Why a missing or non-object request is refused.
  static let badRequest = "the request must be a JSON object"
}

/// The options every JSON text the core writes uses: compact, keys sorted so the text is
/// deterministic, and `/` left as is, as the page's own `JSON.stringify` writes it.
let jsonWriting: JSONSerialization.WritingOptions = [.sortedKeys, .withoutEscapingSlashes]

/// The bytes `object` takes as JSON text, or nil when it is not something JSON can hold.
func encodedSize(_ object: Any) -> Int? {
  guard JSONSerialization.isValidJSONObject(object) else { return nil }
  return (try? JSONSerialization.data(withJSONObject: object, options: jsonWriting))?.count
}

/// Whether `id` matches `^[A-Za-z0-9-]{1,64}$`, checked as ASCII so no other script's digits
/// or letters pass.
func isWellFormedID(_ id: String) -> Bool {
  let scalars = id.unicodeScalars
  return (1...MessageRule.maxIDLength).contains(scalars.count)
    && scalars.allSatisfy { scalar in
      switch scalar {
      case "A"..."Z", "a"..."z", "0"..."9", "-": true
      default: false
      }
    }
}

/// The message's id when it is well formed, else nil: the id a refusal is answered with.
public func messageID(_ body: Any) -> String? {
  guard let id = (body as? [String: Any])?["id"] as? String, isWellFormedID(id) else {
    return nil
  }
  return id
}

/// Check one posted message against the contract and the baked allowlist.
///
/// `body` is what WebKit hands the message handler, a Foundation object graph. In order: it
/// must be a JSON object of at most ``MessageRule/maxBytes`` encoded, with a well-formed `id`,
/// a string `action`, and an object `request`; then the action must be native or in
/// `settings.actions`. A refusal does not say which id it answers: ``messageID(_:)`` does.
public func decodeMessage(
  _ body: Any, settings: AppSettings
) -> Result<PageMessage, BridgeError> {
  guard let object = body as? [String: Any], let size = encodedSize(object) else {
    return .failure(.badMessage(MessageRule.notAnObject))
  }
  guard size <= MessageRule.maxBytes else { return .failure(.badMessage(MessageRule.oversize)) }
  guard let id = messageID(object) else { return .failure(.badMessage(MessageRule.badID)) }
  guard let action = object["action"] as? String else {
    return .failure(.badMessage(MessageRule.badAction))
  }
  guard let request = object["request"] as? [String: Any],
    let requestData = try? JSONSerialization.data(withJSONObject: request, options: jsonWriting)
  else { return .failure(.badMessage(MessageRule.badRequest)) }
  if let native = NativeAction(rawValue: action) {
    if (native == .openSettings || native == .syncWindow) && !settings.settingsMenu {
      return .failure(.native("\(action) requires settings_menu to be enabled"))
    }
    return .success(.native(id: id, action: native, request: requestData))
  }
  guard settings.actions[action] != nil else { return .failure(.unknownAction(action)) }
  return .success(.backend(id: id, action: action, request: requestData))
}

/// Where a native file drop or open event originated.
public enum FileDropSource: String, Sendable {
  /// Dropped onto the app window via AppKit `NSDraggingDestination`.
  case window
  /// Opened via Dock icon drop, Finder Open With, or Finder Quick Action.
  case dock
  /// Selected from `File > Open Recent`.
  case recent
}

/// One dropped path rejected because its extension is not allowed.
public struct RejectedDrop: Equatable, Sendable {
  public let path: String
  public let reason: String

  public init(path: String, reason: String) {
    self.path = path
    self.reason = reason
  }
}

/// Partitioned result of validating dropped filesystem paths against `acceptExtensions`.
public struct FileDropDecision: Equatable, Sendable {
  public let accepted: [String]
  public let rejected: [RejectedDrop]

  public init(accepted: [String], rejected: [RejectedDrop]) {
    self.accepted = accepted
    self.rejected = rejected
  }
}

/// Partition raw filesystem `paths` into accepted and rejected entries using `acceptExtensions`.
///
/// Paths travel as strings only (never reading file bytes), so large files (> 4 MiB) pass
/// cleanly without hitting the bridge message cap. Matching is ASCII case-insensitive on the
/// path's extension.
public func filterDroppedPaths(
  _ paths: [String], acceptExtensions: [String]
) -> FileDropDecision {
  let allowed = Set(acceptExtensions.map { $0.lowercased() })
  var accepted: [String] = []
  var rejected: [RejectedDrop] = []
  for path in paths {
    let rawExt = URL(fileURLWithPath: path).pathExtension.lowercased()
    let ext = rawExt.isEmpty ? "" : ".\(rawExt)"
    if !ext.isEmpty && allowed.contains(ext) {
      accepted.append(path)
    } else {
      let label = ext.isEmpty ? "(no extension)" : ext
      rejected.append(RejectedDrop(path: path, reason: "unsupported file type \(label)"))
    }
  }
  return FileDropDecision(accepted: accepted, rejected: rejected)
}
