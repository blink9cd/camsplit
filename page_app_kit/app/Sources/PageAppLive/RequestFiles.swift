// The request files a backend action reads: one per run, private to the user, removed after.
//
// Excluded from coverage as a real-host seam: it creates a folder and a file and removes the
// file. PageAppLiveTests proves the file's mode, its place, and its removal.
import Foundation

/// The folder a run's request is written into, and the files in it.
///
/// Each file is created with `O_EXCL` and mode 0600, so it is new and readable by the user
/// alone, and the folder is made 0700 when missing. The request travels to the backend as a
/// path in argv, never as text in an argument another program parses.
///
/// The folder must be a real directory the user owns: a link, a file, or another user's
/// folder in its place is refused, and nothing is written or removed there. It is checked
/// with `lstat` and then opened with `O_NOFOLLOW`, and the open folder must be the one
/// checked, so every request file is created and removed relative to that open folder,
/// never through a path a swap could redirect.
public struct RequestFiles: Sendable {
  /// The folder holding request files.
  public let folder: URL

  /// Request files in `folder`.
  public init(folder: URL) {
    self.folder = folder
  }

  /// `~/Library/Application Support/<name>-page-app/requests`, derived from the user's own
  /// Application Support folder, or nil when the system names none.
  public static func defaultFolder(name: String) -> URL? {
    FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
      .appendingPathComponent("\(name)-page-app", isDirectory: true)
      .appendingPathComponent("requests", isDirectory: true)
  }

  /// Why a request file could not be written.
  public struct WriteError: Error, CustomStringConvertible {
    /// What failed, with the system's reason.
    public let description: String
  }

  /// Write `data` to a new 0600 file in the folder, making the folder (0700) first if it is
  /// missing; the file's URL, or why it could not be written.
  public func write(_ data: Data) throws(WriteError) -> URL {
    do {
      try FileManager.default.createDirectory(
        at: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: Self.folderMode])
    } catch {
      throw WriteError(description: "the request folder could not be made: \(error)")
    }
    let directory = try openOwnFolder()
    defer { close(directory) }
    let name = "\(UUID().uuidString).json"
    let descriptor = openat(
      directory, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, Self.fileMode)
    guard descriptor >= 0 else {
      throw WriteError(description: "the request file could not be made: \(Self.reason())")
    }
    defer { close(descriptor) }
    guard Self.writeAll(descriptor, data) else {
      // Read the reason before the removal can overwrite errno.
      let reason = Self.reason()
      unlinkat(directory, name, 0)
      throw WriteError(description: "the request file could not be written: \(reason)")
    }
    return folder.appendingPathComponent(name)
  }

  /// The folder, opened, once it is proven a real directory the user owns; the caller
  /// closes the descriptor. `lstat` judges the path itself (a link is a link, not its
  /// target), and the descriptor, opened with `O_NOFOLLOW`, must be that same directory.
  func openOwnFolder() throws(WriteError) -> Int32 {
    var checked = stat()
    guard lstat(folder.path, &checked) == 0 else {
      throw WriteError(description: "the request folder could not be examined: \(Self.reason())")
    }
    guard Self.isOwnDirectory(checked) else { throw refused() }
    let directory = open(folder.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard directory >= 0 else {
      throw WriteError(description: "the request folder could not be opened: \(Self.reason())")
    }
    var opened = stat()
    guard fstat(directory, &opened) == 0, Self.isOwnDirectory(opened),
      opened.st_dev == checked.st_dev, opened.st_ino == checked.st_ino
    else {
      close(directory)
      throw refused()
    }
    return directory
  }

  /// Whether `info` describes a directory (not a link to one) owned by the running user.
  static func isOwnDirectory(_ info: stat) -> Bool {
    info.st_mode & S_IFMT == S_IFDIR && info.st_uid == getuid()
  }

  /// The refusal for a folder that is not the user's own directory.
  private func refused() -> WriteError {
    WriteError(
      description: "the request folder \(folder.path) is not a folder of this user's own (a "
        + "link, a file, or another user's folder): refused, and nothing in it was touched")
  }

  /// The signature of `write(2)`, the seam ``writeAll(_:_:write:)`` writes through.
  typealias WriteCall = (Int32, UnsafeRawPointer, Int) -> Int

  /// Write every byte of `bytes` to `descriptor` through `write` (the real `write(2)`
  /// unless a test hands in another), resuming after a partial write and retrying after
  /// an interruption; false on any other failure, with errno set. A write that makes no
  /// progress sets `EIO`, so the reason given is never an errno some earlier call left.
  static func writeAll<Bytes: DataProtocol>(
    _ descriptor: Int32, _ bytes: Bytes, write: WriteCall = { Darwin.write($0, $1, $2) }
  ) -> Bool {
    let data = Data(bytes)
    return data.withUnsafeBytes { buffer -> Bool in
      guard let base = buffer.baseAddress else { return true }  // Nothing to write.
      var offset = 0
      while offset < buffer.count {
        let written = write(descriptor, base + offset, buffer.count - offset)
        if written < 0, errno == EINTR { continue }
        if written == 0 { errno = EIO }
        guard written > 0 else { return false }
        offset += written
      }
      return true
    }
  }

  /// Remove every request file in the folder: called when the bridge starts, when no run is
  /// in flight, so any there was left by a run the app never finished. Only names this type
  /// writes (``isRequestName(_:)``) are removed, a link among them unlinked, never followed,
  /// and anything else is left. A missing folder is left missing; a folder that is not the
  /// user's own is refused, and nothing in it is removed.
  public func removeStale() throws(WriteError) {
    guard FileManager.default.fileExists(atPath: folder.path) || Self.isLink(folder) else {
      return
    }
    let directory = try openOwnFolder()
    defer { close(directory) }
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    // Only creation and removal go through the proven descriptor. The listing reads the
    // path, which a swap could point elsewhere, and that is harmless: it yields names only,
    // they are filtered to request names, and each is unlinked relative to the descriptor,
    // so nothing outside the proven folder is removed.
    for name in names where Self.isRequestName(name) {
      unlinkat(directory, name, 0)
    }
  }

  /// Whether `url` is a link, dangling or not.
  private static func isLink(_ url: URL) -> Bool {
    var info = stat()
    return lstat(url.path, &info) == 0 && info.st_mode & S_IFMT == S_IFLNK
  }

  /// Whether `name` is one this type writes: a UUID, then `.json`.
  static func isRequestName(_ name: String) -> Bool {
    name.hasSuffix(".json") && UUID(uuidString: String(name.dropLast(".json".count))) != nil
  }

  /// Remove the request file at `file`, relative to the folder once it is proven the user's
  /// own; one already gone, or a folder no longer the user's, is no failure: nothing is
  /// removed.
  public func remove(_ file: URL) {
    guard let directory = try? openOwnFolder() else { return }
    defer { close(directory) }
    unlinkat(directory, file.lastPathComponent, 0)
  }

  /// The mode a request file is made with: the user alone may read and write it.
  static let fileMode: mode_t = 0o600
  /// The mode the request folder is made with.
  static let folderMode = 0o700

  /// The system's text for the last error.
  private static func reason() -> String {
    String(cString: strerror(errno))
  }
}
