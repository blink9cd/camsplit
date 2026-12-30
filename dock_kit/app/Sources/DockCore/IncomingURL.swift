import Foundation

/// What a batch of URLs handed to the app means: items to queue, a finished job to
/// announce, a queued job to show, or nothing it acts on.
public enum IncomingURL: Equatable, Sendable {
  /// Dropped files and folders the settings accept, in the order given.
  case items([URL])
  /// The runner's `<scheme>://finished/<job id>` hand-off.
  case finished(jobID: String)
  /// The Quick Action's `<scheme>://show/<job id>`: select that job and bring the window
  /// forward. It carries no path, so it never queues anything.
  case show(jobID: String)
  /// Anything else.
  case ignored

  /// The host of a hand-off URL.
  public static let finishedHost = "finished"

  /// The URL a URL Apple event's direct object carries as *text*, for ``classify(_:settings:)``;
  /// none when the event has no text or the text is not a URL as written. Characters a URL
  /// may not hold are refused rather than percent-encoded.
  public static func urls(fromEventText text: String?) -> [URL] {
    guard let text, let url = URL(string: text, encodingInvalidCharacters: false) else {
      return []
    }
    return [url]
  }

  /// The file URLs an open-documents Apple event's direct object carries, one text per list
  /// item (its `typeFileURL` coercion), for ``classify(_:settings:)``. Each text is read as
  /// ``urls(fromEventText:)`` reads one; a text that is not a `file:` URL is dropped, and the
  /// order is kept.
  public static func urls(fromFileURLTexts texts: [String?]) -> [URL] {
    texts.flatMap { urls(fromEventText: $0) }.filter(\.isFileURL)
  }

  /// Accepted file URLs win; else the first well-formed hand-off or show URL; else nothing.
  /// A file URL the settings do not accept is dropped, never queued.
  public static func classify(_ urls: [URL], settings: AppSettings) -> IncomingURL {
    let items = urls.filter { $0.isFileURL && settings.accepts.takes($0) }
    if !items.isEmpty { return .items(items) }
    for url in urls {
      if let jobID = finishedJob(url, scheme: settings.scheme) {
        return .finished(jobID: jobID)
      }
      if let jobID = shownJob(url, scheme: settings.scheme) { return .show(jobID: jobID) }
    }
    return .ignored
  }

  /// What a URL Apple event's *urls* mean: only ever a hand-off, a show request, or
  /// nothing, never items. Items arrive by a drop, the open panel, or an open-documents
  /// event; a `file:` URL sent as a URL event (by any process, `open <file URL>` among
  /// them) is ignored, so it can never queue a run.
  public static func classifyURLEvent(_ urls: [URL], settings: AppSettings) -> IncomingURL {
    classify(urls.filter { !$0.isFileURL }, settings: settings)
  }

  /// The job id a hand-off URL names, or nil unless it is exactly
  /// `<scheme>://finished/<job id>`: no user, port, query, or fragment, and an id that
  /// matches the job id rule as written, never after percent-decoding.
  static func finishedJob(_ url: URL, scheme: String) -> String? {
    handOffJob(url, host: finishedHost, scheme: scheme)
  }

  /// The host of the Quick Action's request to show a run it queued.
  public static let showHost = "show"

  /// The job id a show URL names, or nil unless it is exactly `<scheme>://show/<job id>`,
  /// read by the same rules as a hand-off. It only ever selects a run, so it carries no
  /// path and queues nothing.
  static func shownJob(_ url: URL, scheme: String) -> String? {
    handOffJob(url, host: showHost, scheme: scheme)
  }

  /// The job id *url* names under *host*, or nil unless it is exactly
  /// `<scheme>://<host>/<job id>` with no user, port, query, or fragment.
  static func handOffJob(_ url: URL, host: String, scheme: String) -> String? {
    guard url.scheme?.lowercased() == scheme.lowercased(),
      url.host(percentEncoded: true) == host,
      url.user == nil, url.password == nil, url.port == nil, url.query == nil, url.fragment == nil
    else { return nil }
    let path = url.path(percentEncoded: true)
    guard path.hasPrefix("/") else { return nil }
    let jobID = String(path.dropFirst())
    return JobID.isValid(jobID) ? jobID : nil
  }
}

/// The kit's job id rule, `^[0-9]{20}-[0-9a-f]{8}$`: ASCII digits only, never `\d`.
public enum JobID {
  /// The count of digits before the hyphen.
  static let digits = 20
  /// The count of hex digits after it.
  static let hexDigits = 8

  /// Whether *text* is a job id. Checked byte by byte: a regular expression's `\d` would
  /// also take digits from other scripts.
  public static func isValid(_ text: String) -> Bool {
    let bytes = Array(text.utf8)
    guard bytes.count == digits + 1 + hexDigits, bytes[digits] == UInt8(ascii: "-") else {
      return false
    }
    let isDigit = { (byte: UInt8) in (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte) }
    let isHex = { (byte: UInt8) in
      isDigit(byte) || (UInt8(ascii: "a")...UInt8(ascii: "f")).contains(byte)
    }
    return bytes[..<digits].allSatisfy(isDigit) && bytes[(digits + 1)...].allSatisfy(isHex)
  }
}
