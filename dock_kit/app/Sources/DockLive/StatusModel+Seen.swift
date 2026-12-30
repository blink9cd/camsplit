// The runs the owner has opened, which the Dock badge leaves out.
//
// Excluded from coverage as a real-host seam: it reads and writes the seen file and asks
// AppKit whether the window is on screen. Which runs count, and what marking one does, are
// DockCore's (`Badge`, `Seen`, `WindowFront.isShowing`), tested there.
import AppKit
import DockCore

extension StatusModel {
  /// Read the seen file from *document*'s state folder, once. A missing file starts fresh
  /// from now and is written at once, so its `since` holds from this launch on and runs
  /// that ended before it never show as a backlog. A file there but unreadable or over the
  /// cap is ``Seen/unreadable`` (no run opened) and is written over at once, so every
  /// unread run keeps its mark and none counts as checked. One whose `since` is later than
  /// now (a clock stepped back) keeps its runs opened, and is written back at once with the
  /// epoch as its `since` (``Seen/read(_:now:)``).
  func loadSeen(_ document: StatusDocument) {
    guard seen == nil else { return }
    let path = Seen.path(stateDir: document.stateDir)
    let data = SeenFile.bytes(path: path)
    let loaded = Seen.read(data, now: .now)
    seen = loaded
    if data != loaded.data { writeSeen(loaded, to: path) }
  }

  /// Mark the selected run seen when it is finished and the owner can see the window, then
  /// set the badge again. Called when the selection changes, after each status read (so a
  /// run selected while it ran counts once it finishes), and whenever the window may have
  /// come into view (``watchWindowShown()``), so a run selected while the window was
  /// closed, minimized, covered, or behind another app counts once it is shown. Marking is
  /// idempotent, so the overlapping calls write nothing twice. A run the pane followed while
  /// it ran is not marked while the drainer may still start the next job
  /// (``QueueFollow/holdsMark(_:in:)``): every caller obeys that, here.
  func markSelectionSeen() {
    guard let status, let current = seen, windowIsShowing,
      !QueueFollow.holdsMark(pane, in: status)
    else { return }
    let next = current.marking(selection, in: status)
    guard next != current else { return }
    seen = next
    writeSeen(next, to: Seen.path(stateDir: status.stateDir))
    setBadge()
  }

  /// Whether the owner can see the window: the app active, and the window key, visible,
  /// uncovered, and not minimized (``WindowFront/isShowing(_:sceneID:appIsActive:)``).
  private var windowIsShowing: Bool {
    let states = NSApp.windows.map {
      WindowFront.Window(
        identifier: $0.identifier?.rawValue, isVisible: $0.isVisible,
        isMiniaturized: $0.isMiniaturized, isKey: $0.isKeyWindow,
        isUnoccluded: $0.occlusionState.contains(.visible))
    }
    return WindowFront.isShowing(states, sceneID: MainWindow.id, appIsActive: NSApp.isActive)
  }

  /// Write *seen* to *path*. A failed write is logged and put on the status line; the
  /// badge still follows the copy held here until the app quits.
  private func writeSeen(_ seen: Seen, to path: String) {
    do {
      try SeenFile.write(seen, to: path)
    } catch {
      Log.handoff.error(
        "The seen file could not be written: \(error.localizedDescription, privacy: .private)")
      statusLine = "Which runs you've opened could not be saved: \(error.localizedDescription)"
    }
  }

  /// The notifications after which the window may have come into view. AppKit's order
  /// varies (a window can become key before the app is active, or be restored from the Dock
  /// after it), so each one asks again rather than any one being trusted to come last.
  private static let shownNotifications: [Notification.Name] = [
    NSWindow.didBecomeKeyNotification,
    NSWindow.didDeminiaturizeNotification,
    NSWindow.didChangeOcclusionStateNotification,
    NSApplication.didBecomeActiveNotification,
  ]

  /// Watch for the window coming into view, each time marking the selected run seen. The
  /// observers are removed in ``stop()``.
  func watchWindowShown() -> [NSObjectProtocol] {
    Self.shownNotifications.map { name in
      NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) {
        [weak self] _ in
        MainActor.assumeIsolated { self?.markSelectionSeen() }
      }
    }
  }

  /// Settle the wait for a drop's or an action's job against *document*, then move the
  /// selection in the order DockCore sets (``QueueFollow/settle(_:previous:status:picked:)``),
  /// *previous* the read before it.
  func settleSelection(previous: StatusDocument?, document: StatusDocument) {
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
