// The bridge between the page and the host: every message the page posts arrives here, and
// every reply and event leaves through `receive`.
//
// Excluded from coverage as a real-host seam: it writes request files, starts processes,
// opens panels, and copies files. Every decision about what is allowed, what runs, and what
// the page is told is PageAppCore's, tested there; this file wires those decisions to the
// host, and PageAppLiveTests proves it at the process and file boundaries with no web view.
import Foundation
import MenubarKitCore
import PageAppCore

/// Which window a message came from or a reply or event goes to.
public enum WindowRole: Equatable, Sendable {
  /// The app's primary document window.
  case main
  /// The separate Settings window.
  case settings

  /// The peer window for cross-window synchronization.
  public var peer: WindowRole {
    switch self {
    case .main: .settings
    case .settings: .main
    }
  }
}

/// Answers the page's messages: backend actions from the baked allowlist through the runner,
/// native actions through the panels and the file system, refusals with a typed error.
@MainActor
public final class BridgeHandler {
  let settings: AppSettings
  let runner: any BackendRunner
  let requests: RequestFiles
  let panels: any NativePanels
  private let recents: RecentFolders
  private let isFilePackage: @MainActor (String) -> Bool
  private let showSettings: (@MainActor () -> Void)?
  let secretsHome: URL
  let homebrewRoots: [String]
  let inheritedPath: String?
  let receive: @MainActor (WindowRole, String) -> Void
  var gate = BusyGate()
  /// The running backend action's handle and spec, or nil when idle.
  var running: (handle: any RunHandle, spec: ActionSpec)?
  /// Identifier of the currently in-flight backend run, cleared when it finishes.
  var activeRunID: UUID?
  /// Called once the stopped run has reported, for ``stopRunning(then:)``.
  var afterStop: [@MainActor () -> Void] = []

  /// Called after the recent folders change, so the Open Recent menu can be rebuilt.
  public var recentsChanged: (@MainActor () -> Void)?

  /// A bridge running `settings`' actions through `runner`, writing request files into
  /// `requests`, asking `panels`, keeping `recents`, optionally showing the Settings window via
  /// `showSettings`, and handing every reply and event text with its target window role to
  /// `receive`.
  public init(
    settings: AppSettings, runner: any BackendRunner, requests: RequestFiles,
    panels: any NativePanels, recents: RecentFolders,
    isFilePackage: (@MainActor (String) -> Bool)? = nil,
    showSettings: (@MainActor () -> Void)? = nil,
    secretsHome: URL = FileManager.default.homeDirectoryForCurrentUser,
    homebrewRoots: [String] = PageAppCore.HomebrewRuntime.defaultRoots,
    inheritedPath: String? = nil,
    receive: @escaping @MainActor (WindowRole, String) -> Void
  ) {
    self.settings = settings
    self.runner = runner
    self.requests = requests
    self.panels = panels
    self.recents = recents
    self.isFilePackage = isFilePackage ?? OpenFile.defaultIsFilePackage
    self.showSettings = showSettings
    self.secretsHome = secretsHome
    self.homebrewRoots = homebrewRoots
    self.inheritedPath = inheritedPath
    self.receive = receive
    // A run cut short by a crash or a force quit leaves its request file behind; no run is
    // in flight while the bridge starts, so every request file there is stale. A folder
    // that is not the user's own is left alone here, and every later write refuses it with
    // that reason, which the page shows as the action's backend error.
    try? requests.removeStale()
  }

  /// Convenience initializer for single-window callers that receive every reply and event
  /// through one closure.
  public convenience init(
    settings: AppSettings, runner: any BackendRunner, requests: RequestFiles,
    panels: any NativePanels, recents: RecentFolders,
    isFilePackage: (@MainActor (String) -> Bool)? = nil,
    showSettings: (@MainActor () -> Void)? = nil,
    secretsHome: URL = FileManager.default.homeDirectoryForCurrentUser,
    homebrewRoots: [String] = PageAppCore.HomebrewRuntime.defaultRoots,
    inheritedPath: String? = nil,
    receive: @escaping @MainActor (String) -> Void
  ) {
    self.init(
      settings: settings, runner: runner, requests: requests, panels: panels, recents: recents,
      isFilePackage: isFilePackage, showSettings: showSettings, secretsHome: secretsHome,
      homebrewRoots: homebrewRoots, inheritedPath: inheritedPath,
      receive: { _, text in receive(text) })
  }

  /// Whether a backend action is running.
  public var isRunning: Bool { running != nil }

  /// Answer one posted message, `body` as WebKit hands it over, from `source`.
  public func handle(_ body: Any, from source: WindowRole = .main) {
    switch decodeMessage(body, settings: settings) {
    case .failure(let error):
      receive(source, shapeError(id: messageID(body), error: error))
    case .success(.backend(let id, let action, let request)):
      runBackend(id: id, action: action, request: request, source: source)
    case .success(.native(let id, let action, let request)):
      switch NativeRequest.decode(action, request: request) {
      case .failure(let error): receive(source, shapeError(id: id, error: error))
      case .success(let native): runNative(id: id, native, source: source)
      }
    }
  }

  /// Tell `target` that the menu item `item` (a fixed item's id or a declared one's) was
  /// chosen, optionally carrying `menuTarget` (e.g. a declared `doctor_action`).
  public func postMenu(
    _ item: String, target menuTarget: String? = nil, to target: WindowRole = .main
  ) {
    receive(target, shapeEvent(.menu(item: item, target: menuTarget)))
  }

  /// File > Open Recent chose `path`: tell the page to open it, or, when the document is gone
  /// or no longer valid, drop it from the list and tell the page that instead.
  public func chooseRecent(_ path: String) {
    guard isValidRecent(path) else {
      dropMissing(path)
      return
    }
    if settings.documentKind == "file" {
      receive(.main, shapeEvent(.fileDropped(paths: [path], source: .recent)))
    } else {
      noteRecent(path)
      receive(.main, shapeEvent(.recentChosen(path: path)))
    }
  }

  /// Handle raw filesystem paths dropped onto the window or opened via Dock/Finder.
  public func handleFileDrop(_ paths: [String], source: FileDropSource) {
    let decision = filterDroppedPaths(paths, acceptExtensions: settings.acceptExtensions)
    for rejected in decision.rejected {
      receive(.main, shapeEvent(.dropRejected(path: rejected.path, reason: rejected.reason)))
    }
    var valid: [String] = []
    for path in decision.accepted {
      if Self.isValidDocument(path, kind: "file") {
        valid.append(path)
      } else {
        receive(.main, shapeEvent(.dropRejected(path: path, reason: "not a regular file")))
      }
    }
    guard !valid.isEmpty else { return }
    receive(.main, shapeEvent(.fileDropped(paths: valid, source: source)))
  }

  /// Stop the running backend action, whether or not the page may: the app is quitting.
  ///
  /// The kill happens on the runner's thread, so `then` is called only once the run has
  /// reported (at once when nothing runs): a quitting app waits for it rather than exiting
  /// and leaving the process group behind.
  public func stopRunning(then: (@MainActor () -> Void)? = nil) {
    guard let running else {
      then?()
      return
    }
    if let then { afterStop.append(then) }
    running.handle.cancel()
  }

  // MARK: - Native actions

  /// Answer one native action from `source`.
  private func runNative(id: String, _ request: NativeRequest, source: WindowRole) {
    switch request {
    case .chooseFolder:
      panels.chooseFolder(from: source) { [weak self] in self?.replyPath(id: id, $0, to: source) }
    case .chooseFile(let extensions):
      panels.chooseFile(extensions: extensions, from: source) { [weak self] in
        self?.replyPath(id: id, $0, to: source)
      }
    case .chooseFileOrDirectory(let extensions):
      panels.chooseFile(extensions: extensions, directories: true, from: source) { [weak self] in
        self?.replyPath(id: id, $0, to: source)
      }
    case .saveFile(let sourcePath, let suggestedName):
      saveFile(id: id, source: sourcePath, suggestedName: suggestedName, from: source)
    case .reveal(let path):
      reveal(id: id, path: path, to: source)
    case .openRecent(let path):
      openRecent(id: id, path: path, to: source)
    case .cancel:
      cancel(id: id, to: source)
    case .confirm(let words):
      // Like every native action, outside the busy gate: it may be asked while a run goes on.
      panels.confirm(words, from: source) { [weak self] in
        self?.receive(source, shapeNativeReply(id: id, reply: .confirmed($0)))
      }
    case .openFile, .openSettings, .syncWindow, .openSecretSheet, .secretStatus, .renderPDF:
      runExtendedNative(id: id, request, source: source)
    }
  }

  private func replyPath(id: String, _ path: String?, to target: WindowRole) {
    receive(target, shapeNativeReply(id: id, reply: .path(path)))
  }

  private func replyDone(id: String, to target: WindowRole) {
    receive(target, shapeNativeReply(id: id, reply: .done))
  }

  func replyNative(id: String, _ detail: String, to target: WindowRole) {
    receive(target, shapeError(id: id, error: .native(detail)))
  }

  /// Ask where to save a copy of `source`, a regular file, then copy it there: the copy is
  /// made beside the destination and renamed into place, so what was there is replaced only
  /// once the whole copy exists (``SaveCopy``).
  private func saveFile(
    id: String, source: String, suggestedName: String, from role: WindowRole
  ) {
    if let problem = SaveCopy.sourceProblem(source) {
      return replyNative(id: id, problem, to: role)
    }
    panels.chooseDestination(suggestedName: suggestedName, from: role) { [weak self] destination in
      guard let self else { return }
      guard let destination else { return replyPath(id: id, nil, to: role) }
      do throws(SaveCopy.Failure) {
        try SaveCopy.copy(source, to: destination)
        replyPath(id: id, destination, to: role)
      } catch {
        replyNative(id: id, error.description, to: role)
      }
    }
  }

  private func reveal(id: String, path: String, to target: WindowRole) {
    guard FileManager.default.fileExists(atPath: path) else {
      replyNative(id: id, "\(path) is gone", to: target)
      return
    }
    panels.reveal(path)
    replyDone(id: id, to: target)
  }

  /// The page opened the document at `path`: keep it first in Open Recent, or, when the
  /// document is gone or no longer valid, drop it and tell the page.
  private func openRecent(id: String, path: String, to target: WindowRole) {
    if isValidRecent(path) {
      noteRecent(path)
    } else {
      dropMissing(path, to: target)
    }
    replyDone(id: id, to: target)
  }

  /// Stop the running action when the page may; nothing running is no failure.
  private func cancel(id: String, to target: WindowRole) {
    guard let running else { return replyDone(id: id, to: target) }
    guard running.spec.cancelable else {
      replyNative(id: id, "\(gate.running ?? "the action") cannot be stopped", to: target)
      return
    }
    running.handle.cancel()
    replyDone(id: id, to: target)
  }

  /// Record `path` in Open Recent and notify observers only when the list changed.
  private func noteRecent(_ path: String) {
    let before = recents.paths
    recents.note(path)
    if recents.paths != before {
      recentsChanged?()
    }
  }

  private func dropMissing(_ path: String, to target: WindowRole = .main) {
    let before = recents.paths
    recents.drop(path)
    if recents.paths != before {
      recentsChanged?()
    }
    receive(target, shapeEvent(.recentMissing(path: path)))
  }

  /// Whether `path` exists as the expected document kind and, in file mode, matches
  /// `acceptExtensions`.
  private func isValidRecent(_ path: String) -> Bool {
    guard Self.isValidDocument(path, kind: settings.documentKind) else { return false }
    if settings.documentKind == "file" {
      return !filterDroppedPaths([path], acceptExtensions: settings.acceptExtensions).accepted
        .isEmpty
    }
    return true
  }

  /// Whether `path` is a folder that exists.
  static func isFolder(_ path: String) -> Bool {
    var isDirectory: ObjCBool = false
    return FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory)
      && isDirectory.boolValue
  }

  /// Whether `path` exists as the expected document kind (`"file"` or `"folder"`).
  static func isValidDocument(_ path: String, kind: String) -> Bool {
    var status = stat()
    guard stat(path, &status) == 0 else { return false }
    let fileType = status.st_mode & S_IFMT
    return kind == "file" ? fileType == S_IFREG : fileType == S_IFDIR
  }
}

extension BridgeHandler {
  /// Dispatch file, settings-window, sync, and secret native actions.
  private func runExtendedNative(id: String, _ request: NativeRequest, source: WindowRole) {
    switch request {
    case .openFile(let path):
      openFile(id: id, path: path, to: source)
    case .openSettings(let target):
      showSettings?()
      receive(.settings, shapeEvent(.menu(item: MenuItem.settings.rawValue, target: target)))
      replyDone(id: id, to: source)
    case .syncWindow(let state):
      receive(source.peer, shapeEvent(.windowSync(stateJSON: state)))
      replyDone(id: id, to: source)
    case .openSecretSheet(let secretID):
      openSecretSheet(id: id, secretID: secretID, from: source)
    case .secretStatus(let secretID):
      secretStatus(id: id, secretID: secretID, to: source)
    case .renderPDF(let path, let maxPages, let maxWidth):
      renderPDF(id: id, path: path, maxPages: maxPages, maxWidth: maxWidth, to: source)
    default:
      break
    }
  }

  /// Render pages of a local PDF off the main actor and reply with PNG data URLs.
  private func renderPDF(
    id: String, path: String, maxPages: Int, maxWidth: Int, to target: WindowRole
  ) {
    Task.detached(priority: .userInitiated) { [weak self] in
      let rendered = PdfRenderer.render(path: path, maxPages: maxPages, maxWidth: maxWidth)
      await MainActor.run {
        guard let self else { return }
        switch rendered {
        case .success(let result):
          self.receive(target, shapeNativeReply(id: id, reply: .pdfPages(result)))
        case .failure(let error):
          self.replyNative(id: id, error.description, to: target)
        }
      }
    }
  }

  /// Open a regular, non-executable file of an allowed extension with its default application.
  private func openFile(id: String, path: String, to target: WindowRole) {
    let resolved = OpenFile.resolveForOpen(
      path, allowedExtensions: settings.openFileExtensions, isFilePackage: isFilePackage)
    switch resolved {
    case .failure(let problem):
      replyNative(id: id, problem.description, to: target)
    case .success(let url):
      guard panels.openFile(at: url) else {
        replyNative(id: id, "could not open \(path)", to: target)
        return
      }
      replyDone(id: id, to: target)
    }
  }
}
