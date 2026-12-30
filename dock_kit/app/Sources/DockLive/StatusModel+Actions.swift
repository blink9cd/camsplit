// What the window, the Dock icon, and the notifications ask the model to do.
//
// Excluded from coverage as a real-host seam: each step hands DockCore's argv to the Runner
// or DockCore's answer to AppKit. What arrives, what it means, and what runs are DockCore's
// (`IncomingURL`, `NotificationReply`, `Intent`, `Commands`), tested there.
import AppKit
import DockCore
import UniformTypeIdentifiers

extension StatusModel {
  /// The status line after a drop holding nothing the tool takes: what it does take.
  var ignoredText: String { settings.accepts.refusal(displayName: settings.displayName) }
  /// The status line after a drop that arrived before any status could be read.
  static let unreadText = "The queue's status could not be read, so nothing was queued."

  /// URLs from a drop, the open panel, or an open-documents event, each folder in directory
  /// form first, since DockCore reads no files.
  func receive(_ urls: [URL]) {
    act(on: IncomingURL.classify(urls.map(ItemURLs.directoryForm), settings: settings))
  }

  /// URLs from a URL Apple event: a hand-off or a show request, never items
  /// (``IncomingURL/classifyURLEvent(_:settings:)``), so a file URL sent this way queues
  /// nothing.
  func receiveURLEvent(_ urls: [URL]) {
    act(on: IncomingURL.classifyURLEvent(urls, settings: settings))
  }

  /// Act on what arrived. Items and a show request bring the window forward; a finished
  /// job's hand-off only posts its notification.
  private func act(on incoming: IncomingURL) {
    switch incoming {
    case .items(let items):
      enqueue(items)
      bringForward()
    case .finished(let jobID): announce(jobID)
    case .show(let jobID): showQueued(jobID)
    case .ignored: statusLine = ignoredText
    }
  }

  /// The Quick Action's request to show the job *jobID* it queued: read a fresh status,
  /// so the job is listed, then bring the window forward, selecting the job as a drop
  /// selects its own (``DropSelection``): not while it only waits behind a running job,
  /// which stays in the main pane, since that pane shows the live run.
  func showQueued(_ jobID: String) {
    hold { [weak self] in
      guard let self else { return }
      await readStatus()
      guard let status, !DropSelection.selects(jobID, in: status) else {
        show(jobID)
        return
      }
      bringForward()
    }
  }

  /// Queue *items* for the `run` action and drain, first through its sheet when `run` has a
  /// confirmation. With no status read yet, one is read first, since the confirmation is
  /// the manifest's and only the status carries it; when none can be read, nothing is
  /// queued, so a confirmation is never skipped. While a tool setting fails its check
  /// (``settingNotice``), nothing is queued and the Settings window opens at it instead.
  func enqueue(_ items: [URL]) {
    hold { [weak self] in
      guard let self else { return }
      if status == nil { await readStatus() }
      guard let status else {
        statusLine = Self.unreadText
        return
      }
      if toolSettingsUnreadable {
        openSettingsForUnreadableToolSettings()
        return
      }
      if let notice = settingNotice {
        openSettingsWindow(at: notice)
        return
      }
      let drop = DropRun(items: items, actions: status.actions)
      guard let text = drop.confirmation else {
        queue(drop)
        return
      }
      sheet = PendingSheet(text: text, title: drop.title, answer: .drop(drop))
    }
  }

  /// Queue *drop* and drain, selecting its first item's new job once it shows up, unless
  /// it only waits behind a running job (``PendingJob/resolve(in:)``); that job is followed
  /// once it starts, unless a hand selection pins the pane (``QueueFollow``).
  func queue(_ drop: DropRun) {
    let follow = drop.items.first.flatMap(ItemURLs.canonicalPath).map {
      PendingJob(item: $0, listed: allRows, followsQueued: false)
    }
    run(drop.argv(settings), timeoutSeconds: nil, title: drop.title, following: follow)
  }

  /// Post the notification for the finished job *jobID*, read from a fresh status. Each
  /// hop is logged, so a result that never showed can be traced to the step that lost it.
  func announce(_ jobID: String) {
    hold { [weak self] in
      guard let self else { return }
      await readStatus()
      if let statusProblem {
        // The status read failed: what follows reads the last good status, if any.
        Log.handoff.error(
          "Status read failed for \(jobID, privacy: .public): \(statusProblem, privacy: .private)")
      }
      guard let status, let note = Announcement.make(jobID: jobID, status: status) else {
        Log.handoff.error(
          "No announcement for \(jobID, privacy: .public): status read \(self.status != nil)")
        statusLine = "A run finished, but it isn't in the Done list yet."
        return
      }
      Log.handoff.info(
        "Announcing \(jobID, privacy: .public) as \(note.categoryID, privacy: .public)")
      await notifier.post(note)
    }
  }

  /// A click on a notification, or on one of its buttons, read against a fresh status.
  func reply(identifier: String, jobID: String?) {
    hold { [weak self] in
      guard let self else { return }
      await readStatus()
      switch NotificationReply.classify(identifier: identifier, jobID: jobID, status: status) {
      case .open(let job):
        show(job)
      case .confirm(let job, let intent):
        show(job)
        if let status, let detail = RunDetails.detail(jobID: job, in: status) {
          request(intent, on: detail)
        }
      case .perform(let intent):
        perform(intent)
      case .nothing:
        break
      }
    }
  }

  /// A button on *detail*: if *intent* is a `pick_file` action with no file chosen yet,
  /// asks for one first; then its sheet when it has one, else at once. Running the item
  /// again is held as a drop is while a tool setting fails its check (``enqueue(_:)``).
  func request(_ intent: Intent, on detail: RunDetail) {
    if case .action(let info, _, _) = intent, info.name == ActionInfo.run {
      if toolSettingsUnreadable {
        openSettingsForUnreadableToolSettings()
        return
      }
      if let notice = settingNotice {
        openSettingsWindow(at: notice)
        return
      }
    }
    let resolved: Intent
    if case .action(let info, let item, nil) = intent, let pick = info.pickFile {
      guard let url = pickFile(pick, pick.inItem ? item : nil) else { return }
      if pick.inItem {
        guard let chosenPath = ItemURLs.canonicalPath(url),
          let folderPath = ItemURLs.canonicalPath(URL(filePath: item)),
          RecordPath.isInside(chosenPath, folder: folderPath)
        else {
          statusLine = "Choose a file inside \(detail.row.title)."
          return
        }
        resolved = .action(info, item: item, file: chosenPath)
      } else {
        resolved = .action(info, item: item, file: url.path(percentEncoded: false))
      }
    } else {
      resolved = intent
    }
    guard let text = detail.confirmation(for: resolved) else {
      perform(resolved)
      return
    }
    sheet = PendingSheet(text: text, title: resolved.title, answer: .intent(resolved))
  }

  /// A global action button from the toolbar: opens Settings if required tool settings
  /// fail validation (unless `requiresSetting` is false), else asks its confirmation
  /// sheet (when declared) or queues it now.
  func requestGlobal(_ action: ActionInfo) {
    if action.requiresSetting {
      if toolSettingsUnreadable {
        openSettingsForUnreadableToolSettings()
        return
      }
      if let notice = settingNotice {
        openSettingsWindow(at: notice)
        return
      }
    }
    let intent = Intent.globalAction(action)
    guard let text = Confirmations.action(action, itemName: "") else {
      perform(intent)
      return
    }
    sheet = PendingSheet(text: text, title: action.label, answer: .intent(intent))
  }

  /// Execute an allowlisted inline fix action from a global-action record row.
  func performGlobalRecordAction(_ action: GlobalRecordAction) {
    guard let resolved = action.resolve(in: status, secrets: settings.secrets) else { return }
    switch resolved {
    case .openSettings(let key):
      settingsFocus = key
      openSettings?()
      NSApp.activate()
    case .resetSettings:
      askResetToolSettings()
    case .runGlobal(let info):
      requestGlobal(info)
    case .openSecret(let secretID):
      secretFocus = secretID
      openSettings?()
      NSApp.activate()
    case .reveal(let path):
      guard FileManager.default.fileExists(atPath: path) else {
        let name = (path as NSString).lastPathComponent
        statusLine = "Could not reveal \(name): file or folder does not exist."
        return
      }
      NSWorkspace.shared.activateFileViewerSelecting([URL(filePath: path)])
    }
  }

  /// Run what a confirmed sheet asked for.
  func perform(_ answer: PendingSheet.Answer) {
    switch answer {
    case .intent(let intent): perform(intent)
    case .drop(let drop): queue(drop)
    case .forget(let jobIDs): forget(jobIDs)
    case .resetToolSettings: resetToolSettings()
    }
  }

  /// Run *intent* now. An action selects the job it queues once that shows up, even when
  /// it waits behind a running job, so the window follows it rather than staying on the
  /// run it was started from.
  func perform(_ intent: Intent) {
    let follow = intent.queuedItem.map {
      PendingJob(item: $0, listed: allRows, followsQueued: true)
    }
    run(
      intent.argv(settings), timeoutSeconds: intent.timeoutSeconds, title: intent.title,
      following: follow)
  }

  /// Run *argv* on a held task, then read the status. The status line is DockCore's
  /// ``StatusLineRule``: the command's own failure, cleared by a clean exit, and never a
  /// line another writer (the hand-off, the notifier) put there while the command ran.
  ///
  /// *following* is the job the command queues, selected once a status read lists it. The
  /// read after the command ends is the last chance: a wait it did not settle is for a job
  /// the command never queued, and is dropped (``PendingJob/afterCommand(_:own:)``).
  ///
  /// A *background* command, one the app ran by itself, reports only its own failure and
  /// never clears the line (``StatusLineRule/afterBackground(_:doing:lineNow:)``).
  func run(
    _ argv: [String], timeoutSeconds: Double?, title: String, following: PendingJob?,
    background: Bool = false
  ) {
    let lineAtStart = statusLine
    if let following { pendingJob = following }
    hold { [weak self] in
      guard let self else { return }
      let outcome = await runner.run(argv, timeoutSeconds: timeoutSeconds)
      statusLine =
        background
        ? StatusLineRule.afterBackground(outcome, doing: title, lineNow: statusLine)
        : StatusLineRule.after(
          outcome, doing: title, failuresReported: Commands.reportsFailuresElsewhere(argv),
          lineAtStart: lineAtStart, lineNow: statusLine)
      // Awaited here, not folded into `refresh`, so the wait is judged on a read that
      // started after the command ended.
      await readStatus()
      pendingJob = PendingJob.afterCommand(pendingJob, own: following)
    }
  }

  /// Bring the window forward on the job *jobID*, a followed selection: the app chose it.
  func show(_ jobID: String) {
    select(jobID, origin: .followed)
    bringForward()
  }

  /// Bring the window and the app to the front. An open window is ordered front as it is;
  /// the scene is asked to open one only when none is, since opening an open window
  /// blanks and redraws it (``WindowFront``).
  ///
  /// A hidden app (Command-H) is unhidden first: while it is hidden every window reads as
  /// not visible, which ``WindowFront`` would take for no window open. Unhiding puts its
  /// windows back on screen before their state is read.
  ///
  /// Each call logs one line (``WindowFront/logLine(_:appWasHidden:decision:)``) under the
  /// `window` category, to diagnose the blank and redraw at a Dock drop (N3).
  func bringForward() {
    let wasHidden = NSApp.isHidden
    if wasHidden { NSApp.unhide(nil) }
    let windows = NSApp.windows
    let states = windows.map {
      WindowFront.Window(
        identifier: $0.identifier?.rawValue, isVisible: $0.isVisible,
        isMiniaturized: $0.isMiniaturized)
    }
    let decision = WindowFront.decide(states, sceneID: MainWindow.id)
    let line = WindowFront.logLine(states, appWasHidden: wasHidden, decision: decision)
    Log.window.notice("\(line, privacy: .public)")
    switch decision {
    case .open:
      openWindow?()
    case .front(let index, let deminiaturize):
      if deminiaturize { windows[index].deminiaturize(nil) }
      windows[index].makeKeyAndOrderFront(nil)
    }
    NSApp.activate()
  }

  /// Show *detail*'s item in the Finder.
  func reveal(_ detail: RunDetail) {
    guard !detail.item.isEmpty else { return }
    NSWorkspace.shared.activateFileViewerSelecting([URL(filePath: detail.item)])
  }

  /// Open a modal single-file panel configured from *spec* (starting in *directory* when
  /// provided), returning the chosen URL or nil when canceled.
  static func openFilePicker(_ spec: FilePickSpec, directory: String?) -> URL? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    panel.message = spec.prompt
    if let directory {
      panel.directoryURL = URL(fileURLWithPath: directory, isDirectory: true)
    }
    let types = spec.extensions.compactMap { UTType(filenameExtension: $0) }
    if !types.isEmpty { panel.allowedContentTypes = types }
    guard panel.runModal() == .OK else { return nil }
    return panel.url
  }

  /// The open panel, limited to the kinds the tool takes; what is chosen is received as a
  /// drop is.
  func choose() {
    let panel = NSOpenPanel()
    let filter = PanelFilter(accepts: settings.accepts)
    panel.delegate = filter
    panel.canChooseDirectories = settings.accepts.folders
    panel.canChooseFiles = !settings.accepts.extensions.isEmpty
    panel.allowsMultipleSelection = true
    // The panel holds its delegate weakly, so the filter is kept alive for the whole run.
    let answer = withExtendedLifetime(filter) { panel.runModal() }
    guard answer == .OK else { return }
    receive(panel.urls)
  }
}

/// Enables in the open panel only what the tool takes, and every folder, so the panel can
/// still be browsed when folders themselves are not items.
final class PanelFilter: NSObject, NSOpenSavePanelDelegate {
  private let accepts: Accepts

  init(accepts: Accepts) {
    self.accepts = accepts
  }

  func panel(_ sender: Any, shouldEnable url: URL) -> Bool {
    let item = ItemURLs.directoryForm(url)
    return item.hasDirectoryPath || accepts.takes(item)
  }
}
