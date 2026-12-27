// The window's state: the latest status document, kept fresh, and the Dock badge.
//
// Excluded from coverage as a real-host seam: it runs DockCore's commands through the
// Runner, watches the state folder, and stores what DockCore decodes. Every decision about
// what a status means, or what to run, is DockCore's, and tested there.
import AppKit
import DockCore
import Observation

/// What the track pane shows for the selected run.
enum TrackPane {
  /// The run has no record, or the manifest no tracks section.
  case none
  case rows([TrackRow])
  /// Structured schema-1 record emitted by a global action.
  case global(GlobalRecord)
  /// The pane's whole text: the record could not be shown.
  case unavailable(String)
}

/// A confirmation sheet waiting for an answer.
struct PendingSheet: Identifiable {
  let id = UUID()
  /// The sheet's text, from ``Confirmations``.
  let text: String
  /// The confirming button's title.
  let title: String
  /// What the confirming button does.
  let answer: Answer

  /// What a confirmed sheet runs: a button's intent, a drop's queueing, Clear Checked's
  /// removal of the runs named, or Reset Settings for unreadable `tool-settings.json`.
  enum Answer {
    case intent(Intent)
    case drop(DropRun)
    case forget([String])
    case resetToolSettings
  }
}

/// The latest status, refreshed when the queue's files change and every second while a
/// job runs, and every command the window starts, each held on a task until it ends.
@MainActor
@Observable
final class StatusModel {
  /// History rows asked for, the window's whole Done list.
  static let historyRows = 200
  /// Seconds between refreshes while a job runs or the drainer holds its lock: for the
  /// progress line, and for the read that finds the drainer idle, since releasing the lock
  /// changes no watched path.
  static let runningRefreshSeconds = 1

  let settings: AppSettings
  /// The latest status, or nil before the first is read.
  private(set) var status: StatusDocument?
  /// Why the last status could not be read, or nil.
  private(set) var statusProblem: String?
  /// The last command's problem, or nil.
  var statusLine: String?
  /// The selected job's id. A change clears the status line, which spoke of what was
  /// shown before. Set it through ``select(_:origin:)``, which records how it was set in
  /// ``pane``.
  private(set) var selection: String? {
    didSet {
      guard selection != oldValue else { return }
      statusLine = nil
      // The cover was the last run's: none shows, and no lookup still out may set one,
      // until the new run's rows are read.
      cover = nil
      coverRequest = nil
      clearPictures()
      // Pending until the new run's record says which it has (``loadCover()``).
      picturesPending = true
      loadRecord()
      showPane()
      limitSwap()
      markSelectionSeen()
    }
  }
  /// The selection, how it was last set, and the run the pane followed while it ran: a
  /// hand selection pins the pane, and a followed one follows the queue to the job that
  /// starts next, holding a followed run's mark meanwhile (``QueueFollow``).
  @ObservationIgnored private(set) var pane: PaneSelection = .none
  /// The sheet being shown, or nil.
  var sheet: PendingSheet?
  /// The selected run's tracks.
  var tracks: TrackPane = .none
  /// The running run's cover, when it is selected and the manifest names one.
  var cover: CoverLoader.Cover?
  /// The selected finished row's picture strip, or nil when it shows none
  /// (``loadPictures()``).
  var pictureStrip: PictureStripContent?

  /// What the pane draws: the selected run, or the last one until that is read
  /// (``showPane(late:)``).
  var shown: ShownPane?
  /// Whether the selected run's strip, or its running cover, is still being read.
  @ObservationIgnored var picturesPending = false
  @ObservationIgnored var coverPending = false
  /// The number of the wait for the run selected last (``limitSwap()``).
  @ObservationIgnored var swapWait = 0
  /// How long the pane waits for a selected run (``limitSwap()``).
  @ObservationIgnored let swapLimit: Duration

  /// The selected run's record, for what the pane shows of it beside its tracks; the last
  /// run's until the selected one's is read, and nil for a run with none.
  var recordRead: ReadRecord?
  /// Each item's generation of Done list thumbnail, bumped as a job of it finishes, so the
  /// rows on show ask for theirs again (``evictFinished(previous:current:)``).
  var thumbnailEpochs = ItemGenerations()

  @ObservationIgnored let runner: Runner
  @ObservationIgnored let covers = CoverLoader()
  @ObservationIgnored let pictures = PictureLoader()
  @ObservationIgnored let thumbnails = RowThumbnails()
  /// What the picture strip last loaded (``loadPictures()``), so an unchanged strip is not
  /// read again on each status read.
  @ObservationIgnored var loadedPictures: String?
  /// The ``loadedRecord`` whose rows ``tracks`` holds, so the strip is read only once the
  /// selected run's own rows are.
  @ObservationIgnored var tracksRecord: String?
  /// The cover lookup asked for last, or nil when no cover shows; only its answer is shown.
  @ObservationIgnored var coverRequest: CoverRequest?
  @ObservationIgnored let notifier = Notifier()
  /// Opens the window; set by the window when it first appears.
  @ObservationIgnored var openWindow: (() -> Void)?
  /// Opens the Settings window; set by the window when it first appears.
  @ObservationIgnored var openSettings: (() -> Void)?
  /// Opens a file picker for a `pick_file` action, optionally starting inside a folder;
  /// replaced in tests to avoid blocking on a modal panel.
  @ObservationIgnored var pickFile: @MainActor (FilePickSpec, String?) -> URL? =
    StatusModel.openFilePicker
  /// The key of the tool setting the Settings window should go to, asked for by the
  /// notice's button or a held drop; its group takes it and clears it.
  var settingsFocus: String?
  /// The id of the secret whose entry sheet the Settings window should open, asked for by
  /// a global record's `open-secret` button; ``SecretsSettingsGroup`` takes it and clears it.
  var secretFocus: String?
  /// Whether a held drop asked for the Settings window before any window had appeared to
  /// open it; the window opens it on appearing (``openPendingSettings()``).
  var settingsOpenPending = false
  @ObservationIgnored private var watch: PathWatch?
  @ObservationIgnored private var ticker: Task<Void, Never>?
  /// Every task running a command, until it ends.
  @ObservationIgnored private var tasks: [UUID: Task<Void, Never>] = [:]
  @ObservationIgnored private var refreshing = false
  @ObservationIgnored private var refreshAgain = false
  /// Whether the notifier was handed the notifications file.
  @ObservationIgnored private var notifierStarted = false
  /// What the track pane last read (``recordKey(_:path:)``), so an unchanged record is not
  /// read again.
  @ObservationIgnored var loadedRecord: String?
  /// The job a drop or a window action queued, to select once it shows up; dropped when
  /// its command ends without having queued it (``PendingJob/afterCommand(_:own:)``).
  @ObservationIgnored var pendingJob: PendingJob?
  /// The runs opened, read from the state folder with the first status; nil before then.
  /// Observed, so a Done row's mark (``RunRow/needsCheck``) clears as its run is seen.
  var seen: Seen?
  /// The watches for the window coming into view (``watchWindowShown()``).
  @ObservationIgnored private var windowShownWatches: [NSObjectProtocol] = []
  /// The Settings window's choices, read with the first status; nil before then.
  var preferences: AppPreferences?
  /// The tool settings' values, read with the first status when the manifest declares
  /// any; nil before then, when unreadable, and for an app declaring none.
  var toolValues: [String: SettingValue]?
  /// Whether `tool-settings.json` was unreadable on the last load, so repeated status
  /// refreshes do not log or overwrite the status line every second.
  var toolSettingsUnreadable = false
  /// The daily age-out while the app runs (``startDailyAgeOut()``), canceled in ``stop()``.
  @ObservationIgnored var ageOutTicker: Task<Void, Never>?
  /// Configured/missing status for each manifest-declared secret id; never holds values.
  var secretStatus: [String: Bool] = [:]
  /// Current boolean value for each manifest-declared TOML switch id.
  var tomlSwitchValues: [String: Bool] = [:]
  /// Last error saving a TOML switch, or nil.
  var tomlSwitchError: String?
  /// Pre-launch finished rows hidden until the user restores old history.
  var sessionHistory: SessionHistory
  /// Base home directory for TOML switch files; replaced in tests to stay inside scratch.
  @ObservationIgnored var tomlSwitchHome: String = NSHomeDirectory()

  init(
    settings: AppSettings,
    swapLimit: Duration = StatusModel.swapLimit,
    showPriorHistory: Bool = false
  ) {
    self.settings = settings
    self.swapLimit = swapLimit
    self.sessionHistory = SessionHistory(showingPrior: showPriorHistory)
    runner = Runner(
      environment: ChildEnvironment.make(
        inherited: ProcessInfo.processInfo.environment, settings: settings))
    refreshTomlSwitches()
  }

  /// Every job the status lists without session-history filtering.
  var allRows: [RunRow] { status.map { Rows.rows($0, seen: seen) } ?? [] }

  /// Visible jobs: running, waiting, and finished rows not hidden by ``sessionHistory``.
  var rows: [RunRow] { sessionHistory.visibleRows(allRows) }

  /// The Done list: visible finished runs only, each marked while it needs a check.
  var doneRows: [RunRow] {
    sessionHistory.visibleRows(status.map { Rows.done($0, seen: seen) } ?? [])
  }

  /// Footer toggle label for restoring or hiding pre-launch history, or nil when none exists.
  var restoreHistoryLabel: String? { sessionHistory.restoreLabel(in: allRows) }

  /// The strip above the Done list: the running job and the waiting line.
  var strip: Strip { Strip.make(status) }

  /// The selected job's detail, or nil.
  var detail: RunDetail? {
    guard let status, let selection else { return nil }
    return RunDetails.detail(jobID: selection, in: status)
  }

  /// Whether the selected job is the one running now.
  var selectionIsRunning: Bool {
    selection != nil && status?.running?.jobID == selection
  }

  /// Why the selected run has no track list, or nil when it has one or is waiting.
  var noTrackListText: String? {
    guard let detail, detail.recordPath == nil else { return nil }
    return NoTrackList.text(record: detail.record, isRunning: selectionIsRunning)
  }

  /// The note under the window while the app may not post notifications, or nil.
  var notificationNote: String? {
    NotificationNote.text(allowed: notifier.allowed, displayName: settings.displayName)
  }

  /// Start watching and ticking, and read the first status.
  func start() {
    watch = PathWatch { [weak self] in self?.refresh() }
    notifier.onProblem = { [weak self] in self?.statusLine = $0 }
    notifier.onReply = { [weak self] in self?.reply(identifier: $0, jobID: $1) }
    windowShownWatches = watchWindowShown()
    ticker = Task { [weak self] in
      // A canceled sleep throws, which ends the loop when `stop` cancels the ticker.
      while (try? await Task.sleep(for: .seconds(Self.runningRefreshSeconds))) != nil {
        if let status = self?.status, status.running != nil || status.draining {
          self?.refresh()
        }
      }
    }
    refresh()
  }

  /// Stop watching and ticking. A running command is left to finish: the tool's drainer
  /// goes on with the queue without the window.
  func stop() {
    ticker?.cancel()
    ageOutTicker?.cancel()
    watch?.stop()
    windowShownWatches.forEach(NotificationCenter.default.removeObserver)
    windowShownWatches = []
  }

  /// Clear any active status-bar error or notice text.
  func dismissStatusBar() {
    statusProblem = nil
    statusLine = nil
  }

  /// Run *work* on a task held until it ends, so no command is ever left unawaited.
  func hold(_ work: @escaping @MainActor () async -> Void) {
    let id = UUID()
    tasks[id] = Task { [weak self] in
      await work()
      self?.tasks[id] = nil
    }
  }

  /// Read the status again; calls while one read runs fold into one more read after it.
  func refresh() {
    guard !refreshing else {
      refreshAgain = true
      return
    }
    refreshing = true
    hold { [weak self] in
      guard let self else { return }
      repeat {
        refreshAgain = false
        await readStatus()
      } while refreshAgain
      refreshing = false
    }
  }

  /// Run the status command once and apply what it prints.
  func readStatus() async {
    let argv = Commands.status(settings, rows: Self.historyRows)
    let outcome = await runner.run(argv, timeoutSeconds: Commands.boundSeconds)
    guard case .exited(0, let output, _) = outcome else {
      statusProblem = outcome.statusLine(
        doing: "Status", failuresReported: Commands.reportsFailuresElsewhere(argv))
      return
    }
    switch StatusDecode.decode(output) {
    case .success(let document):
      apply(document)
    case .failure(let failure):
      statusProblem = failure.description
    }
  }

  /// Select *jobID*, recording *origin*: `.hand` for a click on a Done row or on the strip's
  /// running job, which pins the pane; `.followed` for every selection the app makes.
  func select(_ jobID: String?, origin: SelectionOrigin) {
    choose(.chosen(jobID, origin: origin, in: status))
  }

  /// Make *choice* the selection. ``pane`` is set first, so the selection's own change
  /// marks against it. An unchanged id changes nothing else, but its new origin may let
  /// the run be marked: a click on the row already shown, or a notification opening it.
  private func choose(_ choice: PaneSelection) {
    let unchanged = choice.id == selection
    pane = choice
    selection = choice.id
    if unchanged { markSelectionSeen() }
  }

  /// Toggle whether pre-launch finished history rows are shown in the Done list.
  func togglePriorHistory() {
    sessionHistory.showingPrior.toggle()
    guard let status else { return }
    settleSelection(previous: status, document: status)
    loadRecord()
    loadPictures()
    showPane()
  }

  /// Store *document*, follow its files, set the badge, settle the selection, and mark it
  /// seen once it is a finished run the window shows.
  private func apply(_ document: StatusDocument) {
    let previous = status
    sessionHistory.seedIfNeeded(from: document)
    status = document
    statusProblem = nil
    evictFinished(previous: previous, current: document)
    watch?.watch(WatchPaths.paths(document))
    loadSeen(document)
    loadPreferences(document)
    loadToolSettings(document)
    refreshSecretStatus()
    refreshTomlSwitches()
    setBadge()
    if !notifierStarted {
      notifierStarted = true
      notifier.configure(notificationsFile: document.notificationsFile)
      hold { [weak self] in
        await self?.notifier.start()
        self?.setBadge()
      }
    }
    settleSelection(previous: previous, document: document)
    loadRecord()
    loadPictures()
    showPane()
    // A run selected while it ran is seen once this read lists it as finished, and, when
    // the pane followed it there, the drainer is idle (``QueueFollow/holdsMark(_:in:)``).
    markSelectionSeen()
  }

  /// Settle the wait for a drop's or an action's job against *document*, then move the
  /// selection in the order DockCore sets (``QueueFollow/settle(_:previous:status:picked:)``),
  /// *previous* the read before it.
  private func settleSelection(previous: StatusDocument?, document: StatusDocument) {
    var picked: String?
    switch pendingJob?.resolve(in: document) {
    case .select(let job):
      pendingJob = nil
      picked = job
    case .leave:
      pendingJob = nil
    case .notYet, nil:
      break
    }
    let settled = sessionHistory.visibleSelection(
      QueueFollow.settle(pane, previous: previous, status: document, picked: picked),
      in: document)
    if settled != pane { choose(settled) }
  }

  /// Set the Dock badge from the latest status and the runs seen (``Badge``). Set again
  /// once the notification permission settles, since macOS shows a notifying app's badge
  /// only once it may badge, and after each run is marked seen.
  func setBadge() {
    NSApp.dockTile.badgeLabel = Badge.label(status, seen: seen ?? .fresh(now: .now))
    NSApp.dockTile.display()
  }
}
