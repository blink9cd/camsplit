import Foundation
import PageAppCore

@testable import PageAppLive

// What every live test shares: a temporary folder of its own, settings naming /bin/sh as the
// interpreter, a recorder for the text the page would receive, and fake panels. Nothing here
// reads or writes outside the temporary folder or a UserDefaults suite of the test's own.

/// A temporary folder, removed when the test ends.
struct LiveScratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("page-app-live-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// A path inside the folder.
  func path(_ name: String) -> String {
    folder.appendingPathComponent(name).path
  }

  /// The folder the bridge writes request files into.
  var requests: URL { folder.appendingPathComponent("requests", isDirectory: true) }
}

/// One backend action for ``liveSettings(python:actions:)``.
struct TestAction {
  let command: [String]
  var timeoutSeconds: Double = 30
  var cancelable = true
}

/// A `/bin/sh -c <script> sh {request}` action: the script sees the request file as `$1`.
func shellAction(_ script: String, timeout: Double = 30, cancelable: Bool = true) -> TestAction {
  TestAction(
    command: ["{python}", "-c", script, "sh", "{request}"], timeoutSeconds: timeout,
    cancelable: cancelable)
}

/// Settings as the install bakes them, with `python` as the interpreter.
func liveSettings(
  python: String = "/bin/sh", actions: [String: TestAction], settingsMenu: Bool = false,
  openFileExtensions: [String] = [], documentKind: String = "folder",
  acceptExtensions: [String] = [], newTitle: String? = nil
) throws -> AppSettings {
  var table: [String: Any] = [:]
  for (name, action) in actions {
    table[name] = [
      "command": action.command, "timeout_seconds": action.timeoutSeconds,
      "cancelable": action.cancelable,
    ]
  }
  var object: [String: Any] = [
    "name": "example-page", "display_name": "Example Page", "python": python, "actions": table,
    "settings_menu": settingsMenu, "open_file_extensions": openFileExtensions,
    "document_kind": documentKind, "accept_extensions": acceptExtensions,
  ]
  if let newTitle { object["new_title"] = newTitle }
  let data = try JSONSerialization.data(withJSONObject: object)
  return try JSONDecoder().decode(AppSettings.self, from: data)
}

/// Every text the bridge handed the page, in order.
@MainActor
final class Received {
  var texts: [String] = []

  /// Each text parsed as a JSON object (an empty object for one that does not parse).
  var objects: [[String: Any]] {
    texts.map { text in
      (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] ?? [:]
    }
  }

  /// The reply to the message `id`, once one arrived.
  func reply(_ id: String) -> [String: Any]? {
    objects.first { $0["id"] as? String == id }
  }

  /// The events (texts with an `event` key) received so far.
  var events: [[String: Any]] {
    objects.filter { $0["event"] != nil }
  }
}

/// Panels that answer at once with preset choices and record what they were asked.
@MainActor
final class FakePanels: NativePanels {
  var folder: String?
  var file: String?
  var destination: String?
  var askedExtensions: [String]?
  var askedDirectories: Bool?
  var askedName: String?
  var revealed: [String] = []
  var confirmAnswer = false
  var askedConfirm: [ConfirmRequest] = []
  var openedFiles: [URL] = []
  var openFileResult = true
  var secretResult: SecretSheetResult = .cancel
  var askedSecrets: [(spec: SecretSpec, state: SecretSheetState)] = []
  var lastRole: WindowRole?

  func chooseFolder(from role: WindowRole, done: @escaping @MainActor (String?) -> Void) {
    lastRole = role
    done(folder)
  }

  func chooseFile(
    extensions: [String], from role: WindowRole, done: @escaping @MainActor (String?) -> Void
  ) {
    chooseFile(extensions: extensions, directories: false, from: role, done: done)
  }

  func chooseFile(
    extensions: [String], directories: Bool, from role: WindowRole,
    done: @escaping @MainActor (String?) -> Void
  ) {
    lastRole = role
    askedExtensions = extensions
    askedDirectories = directories
    done(file)
  }

  func chooseDestination(
    suggestedName: String, from role: WindowRole, done: @escaping @MainActor (String?) -> Void
  ) {
    lastRole = role
    askedName = suggestedName
    done(destination)
  }

  func reveal(_ path: String) {
    revealed.append(path)
  }

  func confirm(
    _ request: ConfirmRequest, from role: WindowRole, done: @escaping @MainActor (Bool) -> Void
  ) {
    lastRole = role
    askedConfirm.append(request)
    done(confirmAnswer)
  }

  func openFile(at url: URL) -> Bool {
    openedFiles.append(url)
    return openFileResult
  }

  func enterSecret(
    _ spec: SecretSpec, configured: Bool, from role: WindowRole,
    done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    enterSecret(
      spec, state: SecretSheetState(configured: configured), from: role, done: done)
  }

  func enterSecret(
    _ spec: SecretSpec, state: SecretSheetState, from role: WindowRole,
    done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    lastRole = role
    askedSecrets.append((spec: spec, state: state))
    done(secretResult)
  }
}

/// A recent-folders store over a UserDefaults suite of its own, removed by `discard()`.
@MainActor
func scratchRecents() -> (RecentFolders, () -> Void) {
  let suite = "page-app-live-\(UUID().uuidString)"
  let defaults = UserDefaults(suiteName: suite) ?? .standard
  let discard = { defaults.removePersistentDomain(forName: suite) }
  return (RecentFolders(defaults: defaults), discard)
}

/// A bridge over `settings`, the live runner, `scratch`'s request folder, and the given
/// panels and recents, with a recorder of what it sends the page.
@MainActor
func liveBridge(
  _ settings: AppSettings, scratch: borrowing LiveScratch, panels: FakePanels = FakePanels(),
  recents: RecentFolders? = nil, isFilePackage: (@MainActor (String) -> Bool)? = nil,
  secretsHome: URL? = nil
) -> (BridgeHandler, Received) {
  let received = Received()
  // A suite of its own that these callers never write, so no preferences file is made.
  let store =
    recents
    ?? RecentFolders(
      defaults: UserDefaults(suiteName: "page-app-live-\(UUID().uuidString)") ?? .standard)
  let home = secretsHome ?? scratch.folder
  let bridge =
    if let isFilePackage {
      BridgeHandler(
        settings: settings, runner: LiveBackendRunner(),
        requests: RequestFiles(folder: scratch.requests), panels: panels, recents: store,
        isFilePackage: isFilePackage, secretsHome: home, receive: { received.texts.append($0) })
    } else {
      BridgeHandler(
        settings: settings, runner: LiveBackendRunner(),
        requests: RequestFiles(folder: scratch.requests), panels: panels, recents: store,
        secretsHome: home, receive: { received.texts.append($0) })
    }
  return (bridge, received)
}

/// A message as WebKit hands it to the handler.
func message(_ id: String, _ action: String, _ request: [String: Any] = [:]) -> [String: Any] {
  ["id": id, "action": action, "request": request]
}

/// Whether `condition` holds within `seconds`, polled every 50 ms on the main actor, which
/// lets the runner's main-actor report run in between.
@MainActor
func eventually(within seconds: Double = 10, _ condition: () -> Bool) async -> Bool {
  let deadline = ProcessInfo.processInfo.systemUptime + seconds
  while ProcessInfo.processInfo.systemUptime < deadline {
    if condition() { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return condition()
}

/// The error object of `reply`, or an empty object.
func errorOf(_ reply: [String: Any]?) -> [String: Any] {
  reply?["error"] as? [String: Any] ?? [:]
}

/// The reply body of `reply`, or an empty object.
func bodyOf(_ reply: [String: Any]?) -> [String: Any] {
  reply?["reply"] as? [String: Any] ?? [:]
}
