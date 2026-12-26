// The live layer's file access: the watch on the queue, the notifications file, the seen,
// preferences, and tool settings files, the bounded record read, and the item URLs a drop
// hands over.
//
// Excluded from coverage as a real-host seam: each piece only hands a path to the system.
// Their behavior at the file system is proven by the DockLiveTests target.
import DockCore
import Foundation

/// Watches a set of paths and calls `changed` on any change to one of them: a folder's
/// entries, or a file written in place, as the history is appended to.
///
/// A path not there yet is skipped; the next ``watch(_:)`` call picks it up, and a change in
/// the state folder (a queue folder made) brings that call. A watched path deleted or
/// renamed is dropped, and watched again by the next call once it is back.
@MainActor
final class PathWatch {
  /// The events that mean the watched path itself is gone.
  private static let goneEvents: DispatchSource.FileSystemEvent = [.delete, .rename, .revoke]

  private let changed: @MainActor () -> Void
  /// One armed source per watched path.
  private var sources: [String: any DispatchSourceFileSystemObject] = [:]

  /// A watch calling *changed* after each change, watching nothing until ``watch(_:)``.
  init(changed: @escaping @MainActor () -> Void) {
    self.changed = changed
  }

  /// How many paths are watched now; for DockLiveTests.
  var watchedCount: Int { sources.count }

  /// Watch exactly *paths*: arm each one there and not yet watched, and drop the rest.
  func watch(_ paths: [String]) {
    for (path, source) in sources where !paths.contains(path) {
      source.cancel()
      sources[path] = nil
    }
    for path in paths where sources[path] == nil {
      arm(path)
    }
  }

  /// Stop every watch.
  func stop() {
    watch([])
  }

  /// *path* opened for its events only, or -1. `O_NONBLOCK`, since the watch arms on the
  /// main thread and opening a pipe (one named like the history) otherwise waits for a
  /// writer, which would hang the window.
  nonisolated static func openForEvents(_ path: String) -> Int32 {
    open(path, O_EVTONLY | O_CLOEXEC | O_NONBLOCK)
  }

  /// Watch *path*, when it can be opened.
  private func arm(_ path: String) {
    let descriptor = Self.openForEvents(path)
    guard descriptor >= 0 else { return }
    let source = DispatchSource.makeFileSystemObjectSource(
      fileDescriptor: descriptor, eventMask: [.write, .extend, .delete, .rename, .revoke],
      queue: .main)
    source.setEventHandler { [weak self, weak source] in
      let events = source?.data ?? []
      MainActor.assumeIsolated { self?.handle(path, events) }
    }
    source.setCancelHandler { close(descriptor) }
    source.resume()
    sources[path] = source
  }

  /// A change at *path*: drop its watch when the path is gone, then report.
  private func handle(_ path: String, _ events: DispatchSource.FileSystemEvent) {
    if !events.isDisjoint(with: Self.goneEvents) {
      sources[path]?.cancel()
      sources[path] = nil
    }
    changed()
  }
}

/// Writes the notifications file the runner reads before handing a result to the app.
enum NotificationsFileWriter {
  /// The folder's mode when this writer has to make it, as the kit makes its state folder.
  static let folderMode = 0o700

  /// Write `{"allowed": <allowed>}` to *path* atomically (a temporary file, then a rename),
  /// making its folder, private, when it is missing.
  static func write(allowed: Bool, to path: String) throws {
    let folder = (path as NSString).deletingLastPathComponent
    if !FileManager.default.fileExists(atPath: folder) {
      try FileManager.default.createDirectory(
        atPath: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: folderMode])
    }
    try NotificationsFile.data(allowed: allowed).write(to: URL(filePath: path), options: .atomic)
  }
}

/// Reads and writes the seen file, the runs opened, which the Dock badge leaves out.
enum SeenFile {
  /// The file at *path*, read no further than one byte past ``Seen/maxBytes`` and only
  /// when it is a regular file; missing, it starts fresh from *now*, and there but
  /// unreadable, it is ``Seen/unreadable``.
  static func read(path: String, now: Date) -> Seen {
    Seen.read(bytes(path: path), now: now)
  }

  /// The file's bytes as ``read(path:now:)`` reads them: nil only when `lstat` finds
  /// nothing at *path* (`ENOENT`); empty when something is there that cannot be read (a
  /// folder, a dangling link, no permission) or when `lstat` itself fails otherwise, so an
  /// unreadable file or folder is never taken for missing.
  static func bytes(path: String) -> Data? {
    if let data = RecordFile.readNoFollow(path: path, maxBytes: Seen.maxBytes) { return data }
    var info = stat()
    return lstat(path, &info) != 0 && errno == ENOENT ? nil : Data()
  }

  /// Write *seen* to *path* atomically (a temporary file, then a rename), making its
  /// folder, private, when it is missing, as the notifications file is written.
  static func write(_ seen: Seen, to path: String) throws {
    try StateFile.write(seen.data, to: path)
  }
}

/// Reads and writes the Settings window's file, `app-settings.json`, as the seen file is.
enum PreferencesFile {
  /// The file at *path*, read no further than one byte past ``AppPreferences/maxBytes`` and
  /// only when it is a regular file and no link; missing or unreadable, the defaults.
  static func read(path: String) -> AppPreferences {
    AppPreferences.read(RecordFile.readNoFollow(path: path, maxBytes: AppPreferences.maxBytes))
  }

  /// Write *preferences* to *path* atomically, making its folder, private, when missing.
  static func write(_ preferences: AppPreferences, to path: String) throws {
    try StateFile.write(preferences.data, to: path)
  }
}

/// Reads and writes the tool settings file, `tool-settings.json`, which the kit's drainer
/// reads before each job, as the preferences file is.
enum ToolSettingsStore {
  /// The file at *path*, distinguishing an absent file (`.loaded([:])`) from one that is a
  /// link, not a regular file, oversized, or malformed (`.unreadable`).
  static func load(path: String) -> ToolSettingsRead {
    ToolSettingsFile.load(bytes(path: path))
  }

  /// The values in the file at *path*, read no further than one byte past
  /// ``ToolSettingsFile/maxBytes`` and only when it is a regular file and no link; none when
  /// it is missing, linked, oversized, or not the file's shape.
  static func read(path: String) -> [String: SettingValue] {
    guard case .loaded(let values) = load(path: path) else { return [:] }
    return values
  }

  /// The file's bytes: nil only when `lstat` finds nothing at *path* (`ENOENT`); empty when
  /// something is there that cannot be read (a link, a folder, no permission).
  static func bytes(path: String) -> Data? {
    if let data = RecordFile.readNoFollow(path: path, maxBytes: ToolSettingsFile.maxBytes) {
      return data
    }
    var info = stat()
    return lstat(path, &info) != 0 && errno == ENOENT ? nil : Data()
  }

  /// Write *values* to *path* atomically, making its folder, private, when missing. Only
  /// the keys *specs* declare are written (``ToolSettingsFile/known(_:declared:)``), and
  /// payloads past ``ToolSettingsFile/maxBytes`` are refused before touching disk.
  static func write(
    _ values: [String: SettingValue], declared specs: [SettingSpec], to path: String
  ) throws {
    let known = ToolSettingsFile.known(values, declared: specs)
    let encoded = try ToolSettingsFile.checkedData(known)
    try StateFile.write(encoded, to: path, mode: fileMode)
  }

  /// Move any existing entry at *path* (file, symlink, or directory) aside to a sibling
  /// backup name and write empty defaults atomically at mode `0600`.
  ///
  /// Uses `rename(2)` so symbolic links are moved aside rather than followed. Returns the
  /// backup path when an entry was moved aside, or nil when nothing stood at *path*.
  static func moveAsideAndReset(
    path: String, declared specs: [SettingSpec], stamp: String? = nil
  ) throws -> String? {
    var info = stat()
    var backupPath: String?
    if lstat(path, &info) == 0 {
      let folder = (path as NSString).deletingLastPathComponent
      let name = (path as NSString).lastPathComponent
      let stampText = stamp ?? backupStamp()
      let suffix = String(UUID().uuidString.prefix(8)).lowercased()
      let candidate = (folder as NSString).appendingPathComponent(
        ToolSettingsFile.backupFileName(fileName: name, stamp: stampText, suffix: suffix))
      guard rename(path, candidate) == 0 else {
        throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
      }
      backupPath = candidate
    }
    try write([:], declared: specs, to: path)
    return backupPath
  }

  /// Compact UTC timestamp for corrupt settings backup names.
  private static func backupStamp() -> String {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withYear, .withMonth, .withDay, .withTime, .withTimeZone]
    return formatter.string(from: .now)
  }

  /// The file's mode: the manifest's doc promises the values file is private.
  static let fileMode = 0o600
}

/// Writes one of the app's own files in the state folder.
enum StateFile {
  /// Write *data* to *path* atomically (a temporary file, then a rename), making its
  /// folder, private, when it is missing, as the notifications file is written.
  static func write(_ data: Data, to path: String) throws {
    let folder = (path as NSString).deletingLastPathComponent
    if !FileManager.default.fileExists(atPath: folder) {
      try FileManager.default.createDirectory(
        atPath: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: NotificationsFileWriter.folderMode])
    }
    try data.write(to: URL(filePath: path), options: .atomic)
  }

  /// Write *data* to *path* as ``write(_:to:)`` does, the file made with *mode* from the
  /// start: a temporary file beside it, created exclusively with that mode by `open`
  /// before a byte is written, then a rename over the path, so the data is never in a file
  /// readable more widely.
  static func write(_ data: Data, to path: String, mode: Int) throws {
    let folder = (path as NSString).deletingLastPathComponent
    if !FileManager.default.fileExists(atPath: folder) {
      try FileManager.default.createDirectory(
        atPath: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: NotificationsFileWriter.folderMode])
    }
    let name = ".\((path as NSString).lastPathComponent).\(UUID().uuidString).tmp"
    let temporary = (folder as NSString).appendingPathComponent(name)
    let descriptor = open(temporary, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode_t(mode))
    guard descriptor >= 0 else { throw lastError() }
    do {
      let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
      defer { close(descriptor) }
      try handle.write(contentsOf: data)
      guard fsync(descriptor) == 0 else { throw lastError() }
      guard rename(temporary, path) == 0 else { throw lastError() }
    } catch {
      try? FileManager.default.removeItem(atPath: temporary)
      throw error
    }
  }

  /// The failure `errno` names now.
  private static func lastError() -> POSIXError {
    POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
  }
}

/// Reads a run record without trusting it.
enum RecordFile {
  /// At most *maxBytes* plus one bytes of the regular file at *path*, so an oversized record
  /// is known without reading it whole; nil when it is missing or not a regular file. It is
  /// opened without blocking, so a pipe standing at the path cannot hang the read.
  static func read(path: String, maxBytes: Int) -> Data? {
    open(path, flags: 0, maxBytes: maxBytes)
  }

  /// Like ``read(path:maxBytes:)``, refusing a symbolic link (`O_NOFOLLOW`) at *path*.
  static func readNoFollow(path: String, maxBytes: Int) -> Data? {
    open(path, flags: O_NOFOLLOW, maxBytes: maxBytes)
  }

  /// The record at *path*, read as ``read(path:maxBytes:)`` does, but only when it stays
  /// inside the folder *item* once every link in both is resolved; nil otherwise. The
  /// history's own check on a record's path is only lexical, so a link inside the item
  /// could otherwise steer the read anywhere. The resolved path is opened without following
  /// any link (``containedFlags``), so one swapped in after the check is refused too.
  static func read(path: String, inside item: String, maxBytes: Int) -> Data? {
    guard let resolved = ItemURLs.canonicalPath(URL(filePath: path)),
      let folder = ItemURLs.canonicalPath(URL(filePath: item)),
      RecordPath.isInside(resolved, folder: folder)
    else { return nil }
    return open(resolved, flags: containedFlags, maxBytes: maxBytes)
  }

  /// How a path already resolved is opened: refusing a link at any part of it, a folder's
  /// included, where `O_NOFOLLOW` looks at the last part alone.
  static let containedFlags = O_NOFOLLOW_ANY

  /// The record of the run *detail* shows, read as ``read(path:inside:maxBytes:)`` does
  /// under the folder its row names (``RunDetail/recordFolder``): its record base when it
  /// has one, else its item. Nil when the run has no record.
  static func read(_ detail: RunDetail, maxBytes: Int) -> Data? {
    guard let path = detail.recordPath, let folder = detail.recordFolder else { return nil }
    return read(path: path, inside: folder, maxBytes: maxBytes)
  }

  /// At most *maxBytes* plus one bytes of the regular file at *path*, opened with *flags*
  /// added, or nil.
  static func open(_ path: String, flags: Int32, maxBytes: Int) -> Data? {
    let descriptor = Darwin.open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | flags)
    guard descriptor >= 0 else { return nil }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    var info = stat()
    guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return nil }
    // Nil for an empty file and for a failed read alike: both read as no record at all.
    return (try? handle.read(upToCount: maxBytes + 1)) ?? Data()
  }
}

/// Reads an item's cover without trusting its folder: a cover is never a link, never
/// anything but a regular file, and never outside the item once every link is resolved.
enum CoverFile {
  /// The folder holding *item*'s cover: *item* itself for a folder, or its parent folder
  /// when *item* is a regular file (such as a single dropped track).
  static func folder(for item: String) -> String {
    var isDirectory: ObjCBool = false
    guard FileManager.default.fileExists(atPath: item, isDirectory: &isDirectory),
      !isDirectory.boolValue
    else { return item }
    return (item as NSString).deletingLastPathComponent
  }

  /// The names in the folder *item*, or none when it cannot be listed (a file item).
  static func names(in item: String) -> [String] {
    (try? FileManager.default.contentsOfDirectory(atPath: item)) ?? []
  }

  /// At most *maxBytes* plus one bytes of the file *name* directly in *item*, or nil when
  /// it is a link (opened with `O_NOFOLLOW`), not a regular file (`fstat`), or outside the
  /// item once resolved (`realpath`).
  static func read(name: String, inside item: String, maxBytes: Int) -> Data? {
    guard let folder = ItemURLs.canonicalPath(URL(filePath: item)) else { return nil }
    let path = (folder as NSString).appendingPathComponent(name)
    guard isInside(path, folder: folder) else { return nil }
    return RecordFile.open(path, flags: O_NOFOLLOW, maxBytes: maxBytes)
  }

  /// The size in bytes of *path* when it is a regular file and no link (`lstat`), inside
  /// *item* once resolved; nil otherwise. The check before a track's embedded picture is
  /// read by a framework that opens the file itself.
  static func plainFileSize(_ path: String, inside item: String) -> Int? {
    guard let folder = ItemURLs.canonicalPath(URL(filePath: item)), isInside(path, folder: folder)
    else { return nil }
    var info = stat()
    guard lstat(path, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return nil }
    return Int(info.st_size)
  }

  /// Whether *path*, every link resolved, lies inside the resolved *folder*.
  private static func isInside(_ path: String, folder: String) -> Bool {
    guard let resolved = ItemURLs.canonicalPath(URL(filePath: path)) else { return false }
    return RecordPath.isInside(resolved, folder: folder)
  }
}

/// The item URLs a drop, the open panel, or an open-documents event hands over.
enum ItemURLs {
  /// *url* in directory form when it names a folder, since DockCore reads no files and
  /// knows a folder only that way; a file, or a URL that is not a file URL, as given.
  static func directoryForm(_ url: URL) -> URL {
    guard url.isFileURL,
      (try? url.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true
    else { return url }
    return URL(filePath: url.path(percentEncoded: false), directoryHint: .isDirectory)
  }

  /// *url*'s path with every link resolved, as the kit records an item, or nil when it
  /// is not there. `realpath`, not Foundation's resolver, which drops `/private`.
  static func canonicalPath(_ url: URL) -> String? {
    guard let resolved = realpath(url.path(percentEncoded: false), nil) else { return nil }
    defer { free(resolved) }
    return String(cString: resolved)
  }
}
