// Notifications: the permission, the file that tells the runner about it, and posting.
//
// Excluded from coverage as a real-host seam: it only hands DockCore's announcement to
// UNUserNotificationCenter and a click back to the model. What a notification says and
// what a click does are DockCore's (`Announcement`, `NotificationReply`), tested there.
import Darwin
import DockCore
import Foundation
@preconcurrency import UserNotifications

/// Posts each finished job's notification and passes each click to `onReply`.
///
/// The permission is asked for at launch, the app's first use of it, and the answer is
/// written to the status document's notifications file then and whenever it changes: the
/// runner hands a result to the app only when that file allows it, and posts its own
/// notification otherwise, so a refused permission never leaves a result unannounced.
/// Notifications switched off are therefore a state, ``allowed``, which the window shows
/// as a note (``NotificationNote``), never a problem on the status line.
@MainActor
@Observable
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
  /// Whether the app may post: nil until the permission is known, then the answer last
  /// read. Observed, so the window's note follows a change made in System Settings.
  private(set) var allowed: Bool?

  /// The center, or nil for an executable outside a bundle, where it is unavailable.
  @ObservationIgnored private let center: UNUserNotificationCenter?
  /// The notifications file, once the first status names it.
  @ObservationIgnored private var file: String?
  /// The answer last written, so an unchanged one is not written again.
  @ObservationIgnored private var written: Bool?
  /// Whether `start()` has already begun, so repeated calls are ignored.
  @ObservationIgnored private var starting = false
  /// Whether `start()` has finished authorization and permission sync.
  @ObservationIgnored private var started = false
  /// Announcements received before `start()` finished setup, drained once ready.
  @ObservationIgnored private var pendingNotes: [Announcement] = []
  /// Every category registered so far, by id: registering replaces the whole set.
  @ObservationIgnored private var categories: [String: UNNotificationCategory] = [:]

  /// Called with a response's identifier and its notification's job id.
  @ObservationIgnored var onReply: (@MainActor (String, String?) -> Void)?
  /// Called with a problem for the window's status line.
  @ObservationIgnored var onProblem: (@MainActor (String) -> Void)?

  override init() {
    center = Bundle.main.bundleIdentifier == nil ? nil : UNUserNotificationCenter.current()
    super.init()
    center?.delegate = self
  }

  /// Record *notificationsFile* synchronously so cold-launch events see it immediately.
  func configure(notificationsFile: String) {
    guard file == nil else { return }
    file = notificationsFile
  }

  /// Ask for permission once, write the answer to the configured notifications file, and
  /// drain any announcements queued while startup was in flight.
  func start() async {
    guard file != nil, !starting else { return }
    starting = true
    if let center { await request(on: center) }
    await syncPermission()
    started = true
    let queued = pendingNotes
    pendingNotes = []
    for note in queued {
      await postNow(note)
    }
  }

  /// Ask *center* for ``NotificationNote/requested``. A refusal is the owner's choice and
  /// becomes ``allowed`` `false`; only another error is a problem.
  private func request(on center: UNUserNotificationCenter) async {
    do {
      let granted = try await center.requestAuthorization(options: NotificationNote.requested)
      Log.handoff.info("Notification permission answered: granted \(granted, privacy: .public)")
      if !granted { allowed = false }
    } catch let error as UNError where error.code == .notificationsNotAllowed {
      Log.handoff.info(
        "Notification permission refused: UNError \(error.code.rawValue, privacy: .public)")
      allowed = false
    } catch {
      let code = (error as NSError).code
      Log.handoff.error("Notification permission request failed: code \(code, privacy: .public)")
      onProblem?("Notifications could not be set up: \(error.localizedDescription)")
    }
  }

  /// Read the permission into ``allowed``, and write it to the notifications file when it
  /// changed since the last write. With no notification center, the answer is no, so the
  /// runner posts its own; while the owner has not yet answered, the file says no too.
  func syncPermission() async {
    guard let file else { return }
    var answer: Bool? = false
    if let center {
      switch await center.notificationSettings().authorizationStatus {
      case .authorized, .provisional: answer = true
      case .notDetermined: answer = nil
      default: answer = false
      }
    }
    if answer != allowed {
      // The Bool itself, or "not determined": never Swift's "Optional(true)".
      let shown = answer.map { String($0) } ?? "not determined"
      Log.handoff.info("Notification permission is now \(shown, privacy: .public)")
      allowed = answer
    }
    write(answer ?? false, to: file)
  }

  /// Whether *file* is a regular, user-owned `0600` file whose bytes match the encoded
  /// *answer* payload, opened without following symlinks.
  private static func hasExpectedPermission(_ answer: Bool, at file: String) -> Bool {
    let expected = NotificationsFile.data(allowed: answer)
    let descriptor = Darwin.open(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return false }
    defer { _ = Darwin.close(descriptor) }
    var info = stat()
    guard Darwin.fstat(descriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_uid == Darwin.getuid(),
      (info.st_mode & 0o777) == 0o600,
      info.st_size == expected.count
    else { return false }
    return readAll(descriptor, limit: expected.count) == expected
  }

  /// Read every byte from *descriptor*, returning nil on I/O error or past *limit*.
  private static func readAll(_ descriptor: Int32, limit: Int) -> Data? {
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: 256)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count < 0 {
        if errno == EINTR { continue }
        return nil
      }
      if count == 0 { return kept }
      kept.append(contentsOf: buffer[0..<count])
      if kept.count > limit { return nil }
    }
  }

  /// Write *answer* to *file*, unless *file* is already a regular, user-owned `0600` file
  /// with the exact encoded payload.
  private func write(_ answer: Bool, to file: String) {
    if answer == written, Self.hasExpectedPermission(answer, at: file) {
      return
    }
    do {
      try NotificationsFileWriter.write(allowed: answer, to: file)
      written = answer
    } catch {
      Log.handoff.error(
        "The notifications file could not be written: \(error.localizedDescription, privacy: .private)"
      )
      onProblem?("The notifications file could not be written: \(error.localizedDescription)")
    }
  }

  /// Post *note*, with one button per action it offers. If startup authorization has not
  /// finished yet, queue *note* to be posted as soon as `start()` completes.
  func post(_ note: Announcement) async {
    guard started else {
      if let index = pendingNotes.firstIndex(where: { $0.jobID == note.jobID }) {
        pendingNotes[index] = note
      } else {
        pendingNotes.append(note)
      }
      Log.handoff.info(
        "Notification queued until startup finishes: \(note.jobID, privacy: .public)")
      return
    }
    await postNow(note)
  }

  /// Deliver *note* directly to the notification center once startup has completed.
  private func postNow(_ note: Announcement) async {
    guard let center else {
      Log.handoff.info("No notification center outside a bundle: \(note.jobID, privacy: .public)")
      return
    }
    register(note, on: center)
    let content = UNMutableNotificationContent()
    content.title = note.title
    content.body = note.body
    content.sound = .default
    content.categoryIdentifier = note.categoryID
    content.userInfo = [Announcement.jobIDKey: note.jobID]
    // The job id as the request's id: a job handed over twice is shown once.
    let request = UNNotificationRequest(identifier: note.jobID, content: content, trigger: nil)
    do {
      try await center.add(request)
      Log.handoff.info(
        "Notification added: \(note.jobID, privacy: .public), \(note.categoryID, privacy: .public)")
    } catch {
      let code = (error as NSError).code
      Log.handoff.error(
        "Notification not added: \(note.jobID, privacy: .public), code \(code, privacy: .public)")
      onProblem?("The notification could not be posted: \(error.localizedDescription)")
    }
  }

  /// Register *note*'s category, when new. A button whose action asks first brings the
  /// app forward, where its sheet is shown; one that does not runs in the background.
  private func register(_ note: Announcement, on center: UNUserNotificationCenter) {
    guard categories[note.categoryID] == nil else { return }
    let buttons = note.actions.map { info in
      UNNotificationAction(
        identifier: Announcement.identifier(ofAction: info.name), title: info.label,
        options: (info.confirm == nil && info.pickFile == nil) ? [] : [.foreground])
    }
    categories[note.categoryID] = UNNotificationCategory(
      identifier: note.categoryID, actions: buttons, intentIdentifiers: [])
    center.setNotificationCategories(Set(categories.values))
  }

  /// A click on a notification or one of its buttons.
  nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
  ) async {
    let identifier = response.actionIdentifier
    let jobID = response.notification.request.content.userInfo[Announcement.jobIDKey] as? String
    await MainActor.run { onReply?(identifier, jobID) }
  }

  /// Show the banner while the app is in front too.
  nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification
  ) async -> UNNotificationPresentationOptions {
    [.banner, .list, .sound]
  }
}
