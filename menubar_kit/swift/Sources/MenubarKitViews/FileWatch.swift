// Noticing when a watched file changes, so a tray follows it without polling.
//
// Excluded from coverage as a real-host seam: it only hands a folder to a dispatch source
// and re-arms it. Its behavior at the file-system boundary, an atomic replace and a
// replaced folder, is proven by the MenubarKitViewsSmokeTests target.
import Foundation

/// Watches the folder holding one file and calls `changed` when the folder's entries change.
///
/// The folder, not the file: the file's writer replaces it atomically (a temporary file,
/// then a rename), so a watch on the file itself would hold the old inode and never see the
/// new one. When the folder itself is deleted, renamed or unmounted, the watch re-arms on
/// whatever folder then stands at the path, retrying every `retrySeconds` while none does.
///
/// Call `stop()` before releasing a watch: there is no `deinit`, so the armed source and
/// its folder descriptor stay open, and a pending retry stays scheduled, until `stop()`.
@MainActor
public final class FileWatch {
  /// Seconds between attempts to watch a folder that is not there.
  nonisolated public static let retrySeconds: Double = 30
  /// The events that mean the watched folder itself is gone from the path.
  private static let goneEvents: DispatchSource.FileSystemEvent = [.delete, .rename, .revoke]

  private let folder: String
  private let retryDelay: Double
  private let changed: @MainActor () -> Void
  /// The armed source, while watching.
  private var source: (any DispatchSourceFileSystemObject)?
  /// The pending retry, while the folder is missing.
  private var retry: DispatchWorkItem?
  /// Whether `start` was called and `stop` was not since.
  private var running = false
  /// The inode of the folder being watched, while one is; for MenubarKitViewsSmokeTests.
  private(set) var watchedInode: UInt64?

  /// A watch on the folder holding `file`, calling `changed` after each change, retrying a
  /// missing folder every `retrySeconds`.
  public init(
    file: String, retrySeconds: Double = FileWatch.retrySeconds,
    changed: @escaping @MainActor () -> Void
  ) {
    folder = (file as NSString).deletingLastPathComponent
    retryDelay = retrySeconds
    self.changed = changed
  }

  /// Start watching. Starting again changes nothing.
  public func start() {
    guard !running else { return }
    running = true
    arm(announce: false)
  }

  /// Stop watching and cancel any retry.
  public func stop() {
    running = false
    disarm()
    retry?.cancel()
    retry = nil
  }

  /// Watch the folder now at the path, or retry later when there is none. With `announce`,
  /// a successful arm calls `changed`, since the file in a new folder may differ.
  private func arm(announce: Bool) {
    guard running else { return }
    let descriptor = open(folder, O_EVTONLY | O_CLOEXEC)
    guard descriptor >= 0 else {
      scheduleRetry()
      return
    }
    var info = stat()
    watchedInode = fstat(descriptor, &info) == 0 ? UInt64(info.st_ino) : nil
    let source = DispatchSource.makeFileSystemObjectSource(
      fileDescriptor: descriptor, eventMask: [.write, .delete, .rename, .revoke], queue: .main)
    source.setEventHandler { [weak self, weak source] in
      let events = source?.data ?? []
      MainActor.assumeIsolated { self?.handle(events) }
    }
    source.setCancelHandler { close(descriptor) }
    source.resume()
    self.source = source
    if announce { changed() }
  }

  /// A change in the folder: read the file afresh, and re-arm when the folder is gone.
  private func handle(_ events: DispatchSource.FileSystemEvent) {
    if !events.isDisjoint(with: Self.goneEvents) {
      disarm()
      // Not announced: the read just below covers the folder now at the path.
      arm(announce: false)
    }
    changed()
  }

  /// Try to arm again after `retryDelay`.
  private func scheduleRetry() {
    retry?.cancel()
    let work = DispatchWorkItem { [weak self] in
      MainActor.assumeIsolated { self?.arm(announce: true) }
    }
    retry = work
    DispatchQueue.main.asyncAfter(deadline: .now() + retryDelay, execute: work)
  }

  /// Stop the armed source, which closes its descriptor.
  private func disarm() {
    source?.cancel()
    source = nil
    watchedInode = nil
  }
}
