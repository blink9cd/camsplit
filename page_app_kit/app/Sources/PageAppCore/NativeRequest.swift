import Foundation

/// A native action's request, typed: the fields the contract names for each action.
public enum NativeRequest: Equatable, Sendable {
  /// Pick a folder.
  case chooseFolder
  /// Pick a file with one of `extensions` (any file when empty).
  case chooseFile(extensions: [String])
  /// Pick either a file with one of `extensions` (any file when empty) or a directory.
  case chooseFileOrDirectory(extensions: [String])
  /// Pick a destination for a copy of `source`, offering `suggestedName`.
  case saveFile(source: String, suggestedName: String)
  /// Show `path` in Finder.
  case reveal(path: String)
  /// Reopen the project at `path`.
  case openRecent(path: String)
  /// Stop the running backend action.
  case cancel
  /// Ask the person to confirm, in a warning sheet with these words.
  case confirm(ConfirmRequest)
  /// Open the file at `path` with its default application.
  case openFile(path: String)
  /// Open the separate Settings window, optionally focusing `target`.
  case openSettings(target: String?)
  /// Sync a validated JSON object state snapshot to the peer window.
  case syncWindow(state: Data)
  /// Open the native secure sheet for the declared secret `id`.
  case openSecretSheet(id: String)
  /// Query status of the declared secret `id` without reading its value.
  case secretStatus(id: String)
  /// Render pages of the PDF at `path` to PNG data URLs.
  case renderPDF(path: String, maxPages: Int, maxWidth: Int)

  /// The default maximum number of pages `render-pdf` renders.
  public static let defaultRenderMaxPages = 5
  /// The highest `max_pages` `render-pdf` accepts.
  public static let maxRenderPages = 10
  /// The default maximum pixel width `render-pdf` renders.
  public static let defaultRenderMaxWidth = 1000
  /// The lowest `max_width` `render-pdf` accepts.
  public static let minRenderWidth = 200
  /// The highest `max_width` `render-pdf` accepts.
  public static let maxRenderWidth = 2000
  /// The keys `render-pdf` accepts.
  private static let renderPDFKeys: Set<String> = ["path", "max_pages", "max_width"]

  /// The longest `open-settings` target accepted, in Unicode scalars.
  static let maxSettingsTarget = 64
  /// The longest `save-file` `suggested_name` accepted, in Unicode scalars.
  static let maxSuggestedName = 255
  /// The largest serialized `sync-window` state object accepted, in UTF-8 bytes.
  /// Set to 256 KiB to leave headroom above clients' 128 KiB project state files.
  static let maxSyncWindowBytes = 262_144

  /// The `native` error detail for a `save-file` `suggested_name` outside its rules.
  static let suggestedNameProblem =
    "the save-file suggested_name must be 1 to 255 characters, with no path separators or control or format characters"
  /// The `native` error detail for malformed `choose-file` extensions.
  static let chooseFileExtensionsProblem =
    "each choose-file extension must match ^[a-z0-9]{1,16}$"

  /// The `native` error detail for a request missing the fields `action` needs.
  static func badRequest(_ action: NativeAction) -> String {
    "the \(action.rawValue) request is missing its fields"
  }

  /// Decode `request`, the bytes ``PageMessage/native(id:action:request:)`` carries, for
  /// `action`. Folder choice and cancel take no fields, so any request object serves.
  public static func decode(_ action: NativeAction, request: Data) -> Result<
    NativeRequest, BridgeError
  > {
    switch action {
    case .chooseFolder: .success(.chooseFolder)
    case .cancel: .success(.cancel)
    case .chooseFile:
      decodeChooseFile(request)
    case .saveFile:
      decodeSaveFile(request)
    case .reveal:
      decodeBody(PathFields.self, for: action, from: request) { .reveal(path: $0.path) }
    case .openRecent:
      decodeBody(PathFields.self, for: action, from: request) { .openRecent(path: $0.path) }
    case .confirm:
      decodeBody(ConfirmRequest.self, for: action, from: request) { .confirm($0) }
    case .openFile:
      decodeBody(PathFields.self, for: action, from: request) { .openFile(path: $0.path) }
    case .openSettings, .syncWindow, .openSecretSheet, .secretStatus, .renderPDF:
      decodeExtended(action, request: request)
    }
  }

  /// Decode window, secret, and PDF native actions, keeping `decode`'s cyclomatic complexity
  /// bounded.
  private static func decodeExtended(
    _ action: NativeAction, request: Data
  ) -> Result<NativeRequest, BridgeError> {
    switch action {
    case .openSettings:
      decodeOpenSettings(request)
    case .syncWindow:
      decodeSyncWindow(request)
    case .openSecretSheet:
      decodeSecretID(request, action: .openSecretSheet) { .openSecretSheet(id: $0) }
    case .secretStatus:
      decodeSecretID(request, action: .secretStatus) { .secretStatus(id: $0) }
    default:
      decodeRenderPDF(request)
    }
  }

  /// Decode `request` into a `Decodable` payload and map it to a `NativeRequest`.
  private static func decodeBody<T: Decodable>(
    _ type: T.Type, for action: NativeAction, from request: Data,
    map: (T) -> NativeRequest
  ) -> Result<NativeRequest, BridgeError> {
    do {
      return .success(map(try JSONDecoder().decode(type, from: request)))
    } catch let outside as ConfirmRequest.OutsideLimits {
      return .failure(.native(outside.problem))
    } catch {
      return .failure(.native(badRequest(action)))
    }
  }

  /// Decode `choose-file`: optional `extensions` (each matching `^[a-z0-9]{1,16}$`) and
  /// optional `directories` flag.
  private static func decodeChooseFile(_ request: Data) -> Result<NativeRequest, BridgeError> {
    guard let fields = try? JSONDecoder().decode(FileFields.self, from: request) else {
      return .failure(.native(badRequest(.chooseFile)))
    }
    let exts = fields.extensions ?? []
    guard exts.allSatisfy({ AppSettings.isWellFormedExtension(".\($0)") }) else {
      return .failure(.native(chooseFileExtensionsProblem))
    }
    return .success(
      fields.directories == true
        ? .chooseFileOrDirectory(extensions: exts)
        : .chooseFile(extensions: exts))
  }

  /// Decode `save-file`: `source` and sanitized `suggested_name` (1 to 255 scalars, no path
  /// separators or Cc/Cf characters).
  private static func decodeSaveFile(_ request: Data) -> Result<NativeRequest, BridgeError> {
    guard let fields = try? JSONDecoder().decode(SaveFields.self, from: request) else {
      return .failure(.native(badRequest(.saveFile)))
    }
    guard isValidSuggestedName(fields.suggestedName) else {
      return .failure(.native(suggestedNameProblem))
    }
    return .success(.saveFile(source: fields.source, suggestedName: fields.suggestedName))
  }

  /// Whether `name` is a safe suggested filename for `save-file`.
  private static func isValidSuggestedName(_ name: String) -> Bool {
    guard name != ".", name != ".." else { return false }
    guard (1...maxSuggestedName).contains(name.utf8.count) else { return false }
    let scalars = name.unicodeScalars
    return !scalars.contains { $0 == "/" || $0 == "\\" || isControlOrFormat($0) }
  }

  /// Decode `open-settings`: optional `target` (null or string, <= 64 scalars, no Cc or Cf),
  /// and no unknown keys.
  private static func decodeOpenSettings(_ request: Data) -> Result<NativeRequest, BridgeError> {
    guard let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any] else {
      return .failure(.native(badRequest(.openSettings)))
    }
    guard object.keys.allSatisfy({ $0 == "target" }) else {
      return .failure(.native("the open-settings request holds an unknown key"))
    }
    guard let rawTarget = object["target"], !(rawTarget is NSNull) else {
      return .success(.openSettings(target: nil))
    }
    guard let target = rawTarget as? String else {
      return .failure(.native("the open-settings target must be a string or null"))
    }
    let scalars = target.unicodeScalars
    guard scalars.count <= maxSettingsTarget, !scalars.contains(where: isControlOrFormat) else {
      return .failure(
        .native(
          "the open-settings target must be at most 64 characters, with no control or format characters"
        ))
    }
    return .success(.openSettings(target: target))
  }

  /// Decode `sync-window`: required JSON object `state` (<= 262,144 UTF-8 bytes serialized),
  /// and no unknown keys.
  private static func decodeSyncWindow(_ request: Data) -> Result<NativeRequest, BridgeError> {
    guard let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any] else {
      return .failure(.native(badRequest(.syncWindow)))
    }
    guard object.keys.allSatisfy({ $0 == "state" }) else {
      return .failure(.native("the sync-window request holds an unknown key"))
    }
    guard let state = object["state"] as? [String: Any],
      let stateData = try? JSONSerialization.data(withJSONObject: state, options: jsonWriting)
    else {
      return .failure(.native(badRequest(.syncWindow)))
    }
    guard stateData.count <= maxSyncWindowBytes else {
      return .failure(.native("the sync-window state is larger than \(maxSyncWindowBytes) bytes"))
    }
    return .success(.syncWindow(state: stateData))
  }

  /// Decode `open-secret-sheet` / `secret-status`: required non-empty `id` and no unknown keys.
  private static func decodeSecretID(
    _ request: Data, action: NativeAction, map: (String) -> NativeRequest
  ) -> Result<NativeRequest, BridgeError> {
    guard let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any],
      object.keys.allSatisfy({ $0 == "id" }),
      let id = object["id"] as? String, !id.isEmpty
    else {
      return .failure(.native(badRequest(action)))
    }
    return .success(map(id))
  }

  /// Decode `render-pdf`: required non-empty `path` (no Cc/Cf), optional integer `max_pages`
  /// (`1...10`, default 5) and `max_width` (`200...2000`, default 1000), and no unknown keys.
  private static func decodeRenderPDF(_ request: Data) -> Result<NativeRequest, BridgeError> {
    guard let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any] else {
      return .failure(.native(badRequest(.renderPDF)))
    }
    guard object.keys.allSatisfy({ renderPDFKeys.contains($0) }) else {
      return .failure(.native("the render-pdf request holds an unknown key"))
    }
    guard let path = object["path"] as? String, !path.isEmpty,
      !path.unicodeScalars.contains(where: isControlOrFormat)
    else {
      return .failure(
        .native(
          "the render-pdf path must be a non-empty string with no control or format characters"))
    }
    let maxPagesResult = decodeOptionalInt(
      object, key: "max_pages", default: defaultRenderMaxPages, range: 1...maxRenderPages)
    switch maxPagesResult {
    case .failure(let error):
      return .failure(error)
    case .success(let maxPages):
      return decodeOptionalInt(
        object, key: "max_width", default: defaultRenderMaxWidth,
        range: minRenderWidth...maxRenderWidth
      ).map { .renderPDF(path: path, maxPages: maxPages, maxWidth: $0) }
    }
  }

  /// Decode an optional integer field in `range`, rejecting booleans, floats, and non-numbers.
  private static func decodeOptionalInt(
    _ object: [String: Any], key: String, default defaultValue: Int, range: ClosedRange<Int>
  ) -> Result<Int, BridgeError> {
    guard let raw = object[key] else { return .success(defaultValue) }
    guard let value = strictInt(raw), range.contains(value) else {
      return .failure(
        .native(
          "the render-pdf \(key) must be an integer from \(range.lowerBound) to \(range.upperBound)"
        ))
    }
    return .success(value)
  }

  /// Extract an exact integer from a `JSONSerialization` value, refusing booleans and floats.
  private static func strictInt(_ raw: Any) -> Int? {
    guard let number = raw as? NSNumber else { return nil }
    guard CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
    guard !CFNumberIsFloatType(number) else { return nil }
    return number.intValue
  }
}

/// `choose-file`'s fields.
private struct FileFields: Decodable {
  let extensions: [String]?
  let directories: Bool?
}

/// `save-file`'s fields.
private struct SaveFields: Decodable {
  let source: String
  let suggestedName: String

  enum CodingKeys: String, CodingKey {
    case source
    case suggestedName = "suggested_name"
  }
}

/// `reveal`'s, `open-recent`'s, and `open-file`'s field.
private struct PathFields: Decodable {
  let path: String
}

/// `confirm`'s words: the sheet's title, its message, and the confirm button's label, each
/// within its limit. Lengths count Unicode scalars, as the kit's Python half counts
/// characters, so both halves agree on where a limit falls.
public struct ConfirmRequest: Decodable, Equatable, Sendable {
  /// The sheet's bold first line.
  public let title: String
  /// The sheet's body; the one field that may break across lines.
  public let message: String
  /// The confirm button's label; Cancel is the other button, and the default.
  public let confirm: String

  /// The longest title, message, and button label accepted.
  static let maxTitle = 120
  static let maxMessage = 2000
  static let maxConfirm = 40

  /// The `native` error detail for each field outside its limit.
  static let titleProblem =
    "the confirm title must be 1 to 120 characters, with no control or format characters"
  static let messageProblem =
    "the confirm message must be 1 to 2000 characters, no control or format character but newline"
  static let confirmProblem =
    "the confirm button must be 1 to 40 characters, with no control or format characters"

  /// The error decoding throws for words outside a limit: `problem` is the `native` error
  /// detail naming the first field outside it.
  struct OutsideLimits: Error {
    let problem: String
  }

  enum CodingKeys: String, CodingKey {
    case title
    case message
    case confirm
  }

  /// The words as given; decoding holds them to their limits.
  public init(title: String, message: String, confirm: String) {
    self.title = title
    self.message = message
    self.confirm = confirm
  }

  /// Decode the words, throwing ``OutsideLimits`` for the first field outside its limit, so
  /// no decoded request, and so no sheet, ever holds words the contract refuses.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    title = try container.decode(String.self, forKey: .title)
    message = try container.decode(String.self, forKey: .message)
    confirm = try container.decode(String.self, forKey: .confirm)
    if let problem = problem() { throw OutsideLimits(problem: problem) }
  }

  /// The `native` error detail for the first field outside its limit, or nil.
  func problem() -> String? {
    if !Self.fits(title, max: Self.maxTitle) { return Self.titleProblem }
    if !Self.fits(message, max: Self.maxMessage, allowing: "\n") { return Self.messageProblem }
    if !Self.fits(confirm, max: Self.maxConfirm) { return Self.confirmProblem }
    return nil
  }

  /// Whether `text` is 1 to `max` scalars with no control or format character but `allowing`.
  private static func fits(_ text: String, max: Int, allowing: Unicode.Scalar? = nil) -> Bool {
    let scalars = text.unicodeScalars
    return (1...max).contains(scalars.count)
      && !scalars.contains { $0 != allowing && isControlOrFormat($0) }
  }
}

/// The keys that answer the confirm sheet's Cancel: Return, the keypad's Enter, and Escape.
enum ConfirmSheetKey {
  /// Return, keypad Enter, and Escape, as macOS's virtual key codes.
  static let cancelCodes: Set<UInt16> = [36, 76, 53]
}

/// Whether a key press on the confirm sheet answers Cancel: one of
/// ``ConfirmSheetKey/cancelCodes`` with no Command, Option, Control, or Shift held. A
/// modified press goes on to AppKit, which leaves the sheet up.
public func confirmSheetCancels(keyCode: UInt16, modified: Bool) -> Bool {
  !modified && ConfirmSheetKey.cancelCodes.contains(keyCode)
}

/// Whether `scalar` is a control or a format character (Unicode category Cc or Cf), as a
/// label or title must not hold: a tab, a line break, an escape, or any other C0 or C1 code;
/// or a zero-width character, a bidirectional mark, embedding, override or isolate, each of
/// which can hide or reorder the words a reader sees.
func isControlOrFormat(_ scalar: Unicode.Scalar) -> Bool {
  let category = scalar.properties.generalCategory
  return category == .control || category == .format
}
