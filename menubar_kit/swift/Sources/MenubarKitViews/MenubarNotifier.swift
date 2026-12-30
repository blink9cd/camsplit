// Native notifications: permission sync, alert-notice reading, posting, and click routing.
//
// Excluded from coverage as a real-host seam: MenubarNotifier delegates to
// UNUserNotificationCenter, while AlertNoticeReader and NotificationsPermissionWriter
// cross the file-system boundary and are proven live by MenubarKitViewsSmokeTests.
// Pure encoding, parsing, and URL matching live in MenubarKitCore (`AlertNotice`,
// `NotificationsPermissionFile`, `AlertURL`), tested to 100% coverage there.
import Darwin
import Foundation
import MenubarKitCore
@preconcurrency import UserNotifications
import os

/// Reads a regular, user-owned alert-notice file without following symlinks and within a
/// strict byte cap.
public enum AlertNoticeReader {
  /// How much one `read(2)` call takes.
  private static let chunkSize = 4096

  /// Read `path` when it is a regular file owned by the current user and at most `limit`
  /// bytes, or return `nil` on any refusal or I/O error.
  public static func read(_ path: String, limit: Int = AlertNotice.maxBytes) -> Data? {
    guard limit >= 0 else { return nil }
    let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return nil }
    defer { _ = Darwin.close(descriptor) }

    var info = stat()
    guard Darwin.fstat(descriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_uid == Darwin.getuid(),
      info.st_size <= limit
    else { return nil }

    return readAll(descriptor, limit: limit)
  }

  /// Read every byte from `descriptor`, returning `nil` on I/O error or past `limit`.
  fileprivate static func readAll(_ descriptor: Int32, limit: Int) -> Data? {
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: chunkSize)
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
}

/// Atomic `0600` writer for `app-notifications.json`.
public enum NotificationsPermissionWriter {
  /// Folder mode when creating a missing parent directory.
  private static let folderMode = 0o700

  /// Write `{"allowed": <allowed>}` to `path` atomically with mode `0600`.
  public static func write(allowed: Bool, to path: String) throws {
    let targetURL = URL(fileURLWithPath: path)
    let folder = targetURL.deletingLastPathComponent().path
    if !FileManager.default.fileExists(atPath: folder) {
      try FileManager.default.createDirectory(
        atPath: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: folderMode]
      )
    }
    let payload = NotificationsPermissionFile.encode(allowed: allowed)
    let template = "\(folder)/.app-notifications.XXXXXX"
    var buffer = Array(template.utf8CString)
    let descriptor = mkstemp(&buffer)
    guard descriptor >= 0 else {
      throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    let tempPath: String = buffer.withUnsafeBufferPointer { ptr in
      guard let base = ptr.baseAddress else { return "" }
      return String(cString: base)
    }
    var writeError = writeAll(payload, to: descriptor)
    if writeError == nil, Darwin.fchmod(descriptor, S_IRUSR | S_IWUSR) != 0 {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if writeError == nil, Darwin.fsync(descriptor) != 0 {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if Darwin.close(descriptor) != 0, writeError == nil {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if let writeError {
      _ = Darwin.unlink(tempPath)
      throw writeError
    }
    if Darwin.rename(tempPath, path) != 0 {
      let code = Int(errno)
      _ = Darwin.unlink(tempPath)
      throw NSError(domain: NSPOSIXErrorDomain, code: code)
    }
  }

  /// Write every byte of `payload` to `descriptor`, retrying on `EINTR`.
  private static func writeAll(_ payload: Data, to descriptor: Int32) -> Error? {
    payload.withUnsafeBytes { raw in
      guard let base = raw.baseAddress else { return nil }
      var remaining = raw.count
      var offset = 0
      while remaining > 0 {
        let written = Darwin.write(descriptor, base.advanced(by: offset), remaining)
        if written < 0 {
          if errno == EINTR { continue }
          return NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
        }
        offset += written
        remaining -= written
      }
      return nil
    }
  }
}

/// Posts alert notices via `UNUserNotificationCenter`, syncs permission state atomically
/// to `app-notifications.json`, and routes clicks to the app's open handler.
@MainActor
public final class MenubarNotifier: NSObject, UNUserNotificationCenterDelegate {
  /// The notification options requested on first launch.
  private static let requestedOptions: UNAuthorizationOptions = [.alert, .sound]

  /// The log for notification hand-off events.
  private let log: Logger
  /// The center, or nil when running outside an app bundle where it is unavailable.
  private let center: UNUserNotificationCenter?
  /// The path to `app-notifications.json`, once configured.
  private var permissionFile: String?
  /// The path to `alert-notice.json`, once configured.
  private var noticeFile: String?
  /// The last written permission boolean, to avoid redundant disk writes.
  private var lastWrittenAllowed: Bool?
  /// Notice identifiers currently being posted, so concurrent calls do not double-post.
  private var inFlightIDs: Set<String> = []
  /// The last notice identifier successfully posted, to avoid duplicate banners.
  private var lastSucceededID: String?
  /// Whether `start()` has already begun, so repeated calls are ignored.
  private var starting = false
  /// Whether `start()` has finished initial authorization and permission sync.
  private var started = false
  /// Whether `postLatestNotice()` was called before `start()` finished setup.
  private var pendingNotice = false
  /// Monotonic counter incremented on each `reconfigure` so stale async completions do not write or cache.
  private var generation = 0

  /// Called on the main actor when the user clicks a posted notification.
  public var onOpen: (@MainActor () -> Void)?
  /// Called on the main actor after a notice is successfully posted.
  public var onPosted: (@MainActor () -> Void)?

  /// Create a notifier for `bundleID`; skips `UNUserNotificationCenter.current()` when
  /// running outside an app bundle.
  public init(bundleID: String) {
    log = Logger(subsystem: bundleID, category: "notifications")
    center = Bundle.main.bundleIdentifier == nil ? nil : UNUserNotificationCenter.current()
    super.init()
    center?.delegate = self
  }

  /// Configure state paths synchronously so cold-launch URL events see them immediately.
  public func configure(permissionFile: String, noticeFile: String) {
    guard self.permissionFile == nil else { return }
    self.permissionFile = permissionFile
    self.noticeFile = noticeFile
  }

  /// Configure both `app-notifications.json` and `alert-notice.json` inside
  /// `stateDirectory`.
  public func configure(stateDirectory: String) {
    configure(
      permissionFile: NotificationsPermissionFile.path(in: stateDirectory),
      noticeFile: AlertNotice.path(in: stateDirectory)
    )
  }

  /// Rebind state paths after the state directory changes, clearing cached permission and
  /// notice deduplication state so the new directory is synced fresh.
  public func reconfigure(permissionFile: String, noticeFile: String) {
    generation += 1
    self.permissionFile = permissionFile
    self.noticeFile = noticeFile
    self.lastWrittenAllowed = nil
    self.lastSucceededID = nil
  }

  /// Rebind both `app-notifications.json` and `alert-notice.json` inside
  /// `stateDirectory`.
  public func reconfigure(stateDirectory: String) {
    reconfigure(
      permissionFile: NotificationsPermissionFile.path(in: stateDirectory),
      noticeFile: AlertNotice.path(in: stateDirectory)
    )
  }

  /// Request authorization once, sync `app-notifications.json`, and drain any alert
  /// received while startup was in flight.
  public func start() async {
    guard permissionFile != nil, noticeFile != nil, !starting else { return }
    starting = true
    if let center {
      await requestAuthorization(on: center)
    }
    await syncPermission()
    started = true
    if pendingNotice {
      pendingNotice = false
      await postLatestNotice()
    }
  }

  /// Query the live notification authorization status and write `app-notifications.json`
  /// atomically when the effective boolean changed.
  public func syncPermission() async {
    guard let permissionFile else { return }
    let gen = generation
    var allowed = false
    if let center {
      let status = await center.notificationSettings().authorizationStatus
      allowed = (status == .authorized || status == .provisional)
    }
    guard gen == generation else { return }
    writePermission(allowed, to: permissionFile)
  }

  /// Read `alert-notice.json` and post it as a native notification when valid and new.
  public func postLatestNotice() async {
    guard let center, let noticeFile else { return }
    guard started else {
      pendingNotice = true
      return
    }
    guard let data = AlertNoticeReader.read(noticeFile, limit: AlertNotice.maxBytes),
      let notice = AlertNotice.parse(data)
    else {
      log.error("Alert notice could not be read or parsed")
      return
    }
    guard notice.id != lastSucceededID, !inFlightIDs.contains(notice.id) else { return }
    inFlightIDs.insert(notice.id)
    defer { inFlightIDs.remove(notice.id) }
    let content = UNMutableNotificationContent()
    content.title = notice.title
    content.body = notice.message
    content.sound = .default
    let request = UNNotificationRequest(identifier: notice.id, content: content, trigger: nil)
    let gen = generation
    do {
      try await center.add(request)
      guard gen == generation else { return }
      lastSucceededID = notice.id
      log.notice("Posted alert notification \(notice.id, privacy: .public)")
      onPosted?()
    } catch {
      let code = (error as NSError).code
      log.error("Failed to post alert notification: code \(code, privacy: .public)")
    }
  }

  /// Request `[.alert, .sound]` authorization once; refusal is a normal user choice.
  private func requestAuthorization(on center: UNUserNotificationCenter) async {
    do {
      let granted = try await center.requestAuthorization(options: Self.requestedOptions)
      log.notice("Notification authorization answered: granted \(granted, privacy: .public)")
    } catch {
      let code = (error as NSError).code
      log.error("Notification authorization failed: code \(code, privacy: .public)")
    }
  }

  /// Whether `path` is a regular, user-owned `0600` file whose bytes match the encoded
  /// `allowed` payload, opened without following symlinks.
  private static func hasExpectedPermission(_ allowed: Bool, at path: String) -> Bool {
    let expected = NotificationsPermissionFile.encode(allowed: allowed)
    let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return false }
    defer { _ = Darwin.close(descriptor) }
    var info = stat()
    guard Darwin.fstat(descriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_uid == Darwin.getuid(),
      (info.st_mode & 0o777) == 0o600,
      info.st_size == expected.count
    else { return false }
    return AlertNoticeReader.readAll(descriptor, limit: expected.count) == expected
  }

  /// Atomically write `allowed` (`0600`) to `path` unless `path` is already a regular,
  /// user-owned `0600` file with the exact encoded payload.
  private func writePermission(_ allowed: Bool, to path: String) {
    if allowed == lastWrittenAllowed, Self.hasExpectedPermission(allowed, at: path) {
      return
    }
    do {
      try NotificationsPermissionWriter.write(allowed: allowed, to: path)
      lastWrittenAllowed = allowed
    } catch {
      log.error(
        "Failed to write notification permission file: \(error.localizedDescription, privacy: .private)"
      )
    }
  }

  /// Show the banner and play the sound even while the app is active.
  public nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification
  ) async -> UNNotificationPresentationOptions {
    [.banner, .list, .sound]
  }

  /// Invoke `onOpen` on the main actor when the user clicks the notification.
  public nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
  ) async {
    await MainActor.run { onOpen?() }
  }
}
