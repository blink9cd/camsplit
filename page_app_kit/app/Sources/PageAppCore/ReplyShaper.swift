import Foundation

/// What the live layer saw of one backend run, mapped from its process runner's outcome.
public struct OutcomeFacts: Sendable {
  /// The process's exit status.
  public let exit: Int32
  /// Everything it printed to stdout: the envelope, when the backend worked.
  public let stdout: Data
  /// The last lines of its stderr.
  public let stderrTail: String
  /// It ran past its time limit and its process group was killed.
  public let timedOut: Bool
  /// The page stopped it and its process group was killed.
  public let canceled: Bool
  /// The action's time limit, named by a timeout error.
  public let timeoutSeconds: Double
  /// The most stdout the runner keeps, in bytes: stdout this long was cut there, so an
  /// envelope that does not parse is too large rather than missing.
  public let outputCap: Int

  /// An outcome with every part as given; `outputCap` defaults to no cap.
  public init(
    exit: Int32, stdout: Data, stderrTail: String, timedOut: Bool, canceled: Bool,
    timeoutSeconds: Double, outputCap: Int = .max
  ) {
    self.exit = exit
    self.stdout = stdout
    self.stderrTail = stderrTail
    self.timedOut = timedOut
    self.canceled = canceled
    self.timeoutSeconds = timeoutSeconds
    self.outputCap = outputCap
  }
}

/// The reply text's fixed wording.
enum ReplyText {
  /// The `backend` detail when a reply could not be encoded as JSON.
  static let unencodable = "the reply could not be encoded"

  /// The `backend` detail when the backend printed no envelope and nothing to stderr.
  static func noOutput(exit: Int32) -> String {
    "the backend exited with status \(exit) and printed no reply"
  }

  /// The `backend` detail when stdout reached the runner's cap of `cap` bytes, named in
  /// whole MiB when it is a whole number of them.
  static func tooLarge(cap: Int) -> String {
    let size = cap % mebibyte == 0 ? "\(cap / mebibyte) MiB" : "\(cap) bytes"
    return "the reply is larger than \(size), the most the app reads"
  }

  /// Bytes in a MiB.
  private static let mebibyte = 1 << 20
}

/// One rendered page of a PDF document, encoded as a PNG data URL.
public struct RenderedPdfPage: Equatable, Sendable {
  /// 1-based page number in the source document.
  public let page: Int
  /// Rendered image width in pixels.
  public let width: Int
  /// Rendered image height in pixels.
  public let height: Int
  /// PNG data URL (`data:image/png;base64,...`).
  public let dataURL: String

  /// A rendered page with every field as given.
  public init(page: Int, width: Int, height: Int, dataURL: String) {
    self.page = page
    self.width = width
    self.height = height
    self.dataURL = dataURL
  }
}

/// The rendered pages returned by the `render-pdf` native action.
public struct PdfRenderResult: Equatable, Sendable {
  /// Total pages in the source PDF document.
  public let pageCount: Int
  /// Number of pages rendered in `pages`.
  public let renderedPages: Int
  /// Rendered page images, in 1-based page order.
  public let pages: [RenderedPdfPage]

  /// A render result with every field as given.
  public init(pageCount: Int, renderedPages: Int, pages: [RenderedPdfPage]) {
    self.pageCount = pageCount
    self.renderedPages = renderedPages
    self.pages = pages
  }
}

/// A native action's reply body.
public enum NativeReply: Sendable {
  /// `{"path": str | null}`: the panel's choice, or null when it was dismissed.
  case path(String?)
  /// `{}`: the action is done and has nothing to report.
  case done
  /// `{"confirmed": bool}`: whether the person pressed the confirm sheet's confirm button.
  case confirmed(Bool)
  /// `{"id": str, "configured": bool, "mode_ok": bool}`: safe secret metadata only.
  case secretStatus(SecretStatus)
  /// `{"page_count": int, "rendered_pages": int, "pages": [...]}`: rendered PDF page images.
  case pdfPages(PdfRenderResult)
}

/// The fixed menus' items the page hears about; the client's own follow the File items
/// (``AppSettings/menuItems``).
public enum MenuItem: String, CaseIterable, Sendable {
  /// File > New.
  case new
  /// File > Open.
  case open
  /// File > Close.
  case close
  /// App > Settings….
  case settings
  /// App > Preflight / Doctor….
  case doctor

  /// The ids a declared item may not take: the fixed items' and Open Recent's, whose event
  /// already means something to the page.
  public static let reservedIDs: Set<String> = Set(MenuItemSpec.fixedItems)
}

/// A message Swift sends the page unasked.
public enum PageEvent: Sendable {
  /// A menu item was chosen: a fixed one (``MenuItem``) or one the settings declare.
  case menu(item: String, target: String? = nil)
  /// Open Recent named a project folder that is gone.
  case recentMissing(path: String)
  /// File > Open Recent named a project folder that is still there, for the page to open:
  /// a `menu` event whose item is `open-recent`, carrying the folder's path.
  case recentChosen(path: String)
  /// A peer window synced a state snapshot.
  case windowSync(stateJSON: Data)
  /// Native file drop or Dock/Recent open delivering raw filesystem paths.
  case fileDropped(paths: [String], source: FileDropSource)
  /// A dropped file path was rejected because its extension is not accepted.
  case dropRejected(path: String, reason: String)
}

/// The backend envelope's header; decoding it proves stdout is one object with an integer
/// `schema` (a `true` or a `"1"` does not decode as one).
private struct EnvelopeHeader: Decodable {
  let schema: Int
}

/// The envelope schema this core passes through.
let envelopeSchema = 1

/// `object` as compact JSON text for the message `id` answers (nil for an event, or for a
/// message with no usable id).
///
/// Every caller here builds its object from strings, booleans, null, and parsed JSON, so the
/// fallback only guards against a future caller's mistake. It is still a reply the page can
/// match, never silence or a crash, since either would leave the page waiting forever.
func encodeJSON(_ object: Any, id: String?) -> String {
  guard JSONSerialization.isValidJSONObject(object),
    let data = try? JSONSerialization.data(withJSONObject: object, options: jsonWriting),
    let text = String(bytes: data, encoding: .utf8)
  else { return unencodableReply(id: id) }
  return text
}

/// The `backend` error sent when a reply cannot be encoded, written by hand so it cannot
/// fail. The id goes in only when well formed: its characters (`A-Z`, `a-z`, `0-9`, `-`)
/// need no escaping, so quoting it is the whole of its encoding.
func unencodableReply(id: String?) -> String {
  let idText = id.flatMap { isWellFormedID($0) ? "\"\($0)\"" : nil } ?? "null"
  return #"{"error":{"detail":"\#(ReplyText.unencodable)","kind":"backend"},"id":"#
    + idText + #","ok":false}"#
}

/// The id as JSON: the string, or null for a message with no usable id.
private func idValue(_ id: String?) -> Any {
  id ?? NSNull()
}

/// The reply to one backend run, as the text for `pageApp.receive`.
///
/// A cancel wins over a timeout (both kill the group, and the page asked for the stop), and
/// either wins over whatever stdout held. Otherwise stdout passes through as `reply` only if
/// it is one JSON object with `schema` 1, whatever the exit status: a backend's near miss
/// and refusal travel inside the envelope's own `exit`. Anything else is a `backend` error:
/// "the reply is larger than" the cap when stdout reached the runner's cap (it was cut
/// there, so it could not parse), else the stderr tail.
public func shapeReply(id: String, outcome: OutcomeFacts) -> String {
  if outcome.canceled { return shapeError(id: id, error: .canceled) }
  if outcome.timedOut { return shapeError(id: id, error: .timeout(outcome.timeoutSeconds)) }
  guard let header = try? JSONDecoder().decode(EnvelopeHeader.self, from: outcome.stdout),
    header.schema == envelopeSchema,
    let envelope = try? JSONSerialization.jsonObject(with: outcome.stdout) as? [String: Any]
  else {
    if outcome.stdout.count >= outcome.outputCap {
      return shapeError(id: id, error: .backend(ReplyText.tooLarge(cap: outcome.outputCap)))
    }
    let tail = outcome.stderrTail.trimmingCharacters(in: .whitespacesAndNewlines)
    let detail = tail.isEmpty ? ReplyText.noOutput(exit: outcome.exit) : tail
    return shapeError(id: id, error: .backend(detail))
  }
  return encodeJSON(["id": id, "ok": true, "reply": envelope], id: id)
}

/// A failure reply, `{"id", "ok": false, "error": {"kind", "detail"}}`. `id` is nil for a
/// message whose own id was unusable (``messageID(_:)``), and is then sent as null.
public func shapeError(id: String?, error: BridgeError) -> String {
  let reply: [String: Any] = [
    "id": idValue(id), "ok": false, "error": ["kind": error.kind, "detail": error.detail],
  ]
  return encodeJSON(reply, id: id)
}

/// A native action's success reply, `{"id", "ok": true, "reply": {...}}`.
public func shapeNativeReply(id: String, reply: NativeReply) -> String {
  let body: [String: Any] =
    switch reply {
    case .path(let path): ["path": path ?? NSNull()]
    case .done: [:]
    case .confirmed(let confirmed): ["confirmed": confirmed]
    case .secretStatus(let status):
      ["id": status.id, "configured": status.configured, "mode_ok": status.modeOK]
    case .pdfPages(let result):
      [
        "page_count": result.pageCount,
        "rendered_pages": result.renderedPages,
        "pages": result.pages.map {
          [
            "page": $0.page, "width": $0.width, "height": $0.height, "data_url": $0.dataURL,
          ] as [String: Any]
        },
      ]
    }
  return encodeJSON(["id": id, "ok": true, "reply": body], id: id)
}

/// An unasked event, as the text for `pageApp.receive`.
public func shapeEvent(_ event: PageEvent) -> String {
  switch event {
  case .menu(let item, let target):
    var payload: [String: Any] = ["event": "menu", "item": item]
    if let target { payload["target"] = target }
    return encodeJSON(payload, id: nil)
  case .recentMissing(let path):
    return encodeJSON(["event": "recent-missing", "path": path], id: nil)
  case .recentChosen(let path):
    return encodeJSON(["event": "menu", "item": "open-recent", "path": path], id: nil)
  case .windowSync(let stateJSON):
    guard let state = try? JSONSerialization.jsonObject(with: stateJSON) as? [String: Any] else {
      return unencodableReply(id: nil)
    }
    return encodeJSON(["event": "window-sync", "state": state], id: nil)
  case .fileDropped(let paths, let source):
    return encodeJSON(
      [
        "event": "file-dropped", "paths": paths, "source": source.rawValue, "type": "fileDropped",
      ], id: nil)
  case .dropRejected(let path, let reason):
    return encodeJSON(
      [
        "event": "drop-rejected", "path": path, "reason": reason, "type": "dropRejected",
      ], id: nil)
  }
}
