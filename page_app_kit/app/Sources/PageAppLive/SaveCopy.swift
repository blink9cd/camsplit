// `save-file`'s copy: a regular file, copied beside its destination and renamed into place.
//
// Excluded from coverage as a real-host seam: it opens, reads, writes, and renames files.
// PageAppLiveTests prove each refusal and that a failed copy leaves the destination intact.
import Foundation

/// Copies the page's file to where the save panel pointed, never destroying what was there
/// before the copy is whole.
enum SaveCopy {
  /// Why a save failed, naming the path it concerns.
  struct Failure: Error, CustomStringConvertible {
    let description: String
  }

  /// How much one read takes.
  private static let chunkSize = 1 << 20
  /// The mode a copy is created with: owner read/write only.
  private static let createMode: mode_t = 0o600
  /// Maximum UTF-8 byte length kept from the destination filename in the staging name,
  /// leaving headroom under `NAME_MAX` (255) for `.<stem>.<uuid>.partial`.
  private static let maxStemBytes = 180

  /// Build a staging filename beside `destination` that stays within `NAME_MAX`.
  static func stagingName(for name: String, token: String = UUID().uuidString) -> String {
    var stem = ""
    var bytes = 0
    for scalar in name.unicodeScalars {
      let count = scalar.utf8.count
      if bytes + count > maxStemBytes { break }
      stem.unicodeScalars.append(scalar)
      bytes += count
    }
    return ".\(stem).\(token).partial"
  }

  /// Why `source` cannot be saved, or nil when it is a regular file. A link is refused, not
  /// followed: the page names files inside its project, and a link could point anywhere.
  static func sourceProblem(_ source: String) -> String? {
    var status = stat()
    guard lstat(source, &status) == 0 else { return "\(source) is gone" }
    return status.st_mode & S_IFMT == S_IFREG ? nil : "\(source) is not a regular file"
  }

  /// The system calls a copy makes that can fail after its partial file exists: each is
  /// the real call unless a test hands in another, so the cleanup after a failure is
  /// proven without filling a disk.
  struct FileCalls {
    /// `write(2)`.
    var write: RequestFiles.WriteCall = { Darwin.write($0, $1, $2) }
    /// `fsync(2)`, for the copy and then for its folder.
    var sync: (Int32) -> Int32 = { fsync($0) }
    /// `rename(2)`.
    var rename: (String, String) -> Int32 = { Darwin.rename($0, $1) }
  }

  /// Copy `source` to `destination`: refuse a destination that is a folder, write the copy
  /// to a new file in the destination's folder and flush it to disk, then rename it over
  /// the destination and flush the folder. Any failure before the rename removes the
  /// partial copy and leaves the destination as it was. A failed flush of the folder,
  /// after the rename, is reported too: the copy is in place but may not be on disk yet.
  static func copy(
    _ source: String, to destination: String, calls: FileCalls = FileCalls()
  ) throws(Failure) {
    var status = stat()
    if lstat(destination, &status) == 0, status.st_mode & S_IFMT == S_IFDIR {
      throw Failure(description: "\(destination) is a folder")
    }
    let folder = (destination as NSString).deletingLastPathComponent
    let name = (destination as NSString).lastPathComponent
    let temporary = (folder as NSString).appendingPathComponent(stagingName(for: name))
    do {
      try copyBytes(source, to: temporary, calls: calls)
    } catch {
      unlink(temporary)
      throw error
    }
    guard calls.rename(temporary, destination) == 0 else {
      let reason = String(cString: strerror(errno))
      unlink(temporary)
      throw Failure(description: "the copy to \(destination) failed: \(reason)")
    }
    try syncFolder(folder, of: destination, calls: calls)
  }

  /// Flush `folder`, so the rename that put `destination` there survives a power loss.
  private static func syncFolder(
    _ folder: String, of destination: String, calls: FileCalls
  ) throws(Failure) {
    let descriptor = open(folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    let synced = descriptor >= 0 && calls.sync(descriptor) == 0
    let reason = String(cString: strerror(errno))
    if descriptor >= 0 { close(descriptor) }
    guard synced else {
      throw Failure(description: "\(destination) is saved but may not be on disk yet: \(reason)")
    }
  }

  /// Write `source`'s bytes to the new file `target` and flush it. The source is opened
  /// without following a link and checked again to be a regular file, so a link swapped in
  /// after ``sourceProblem(_:)`` is still refused.
  private static func copyBytes(
    _ source: String, to target: String, calls: FileCalls
  ) throws(Failure) {
    let input = open(source, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard input >= 0 else { throw failure("\(source) could not be read") }
    defer { close(input) }
    var status = stat()
    guard fstat(input, &status) == 0, status.st_mode & S_IFMT == S_IFREG else {
      throw Failure(description: "\(source) is not a regular file")
    }
    let output = open(target, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, createMode)
    guard output >= 0 else { throw failure("the copy beside \(target) could not be made") }
    defer { close(output) }
    var buffer = [UInt8](repeating: 0, count: chunkSize)
    while true {
      let count = read(input, &buffer, buffer.count)
      if count < 0, errno == EINTR { continue }
      guard count >= 0 else { throw failure("\(source) could not be read") }
      if count == 0 { break }
      guard RequestFiles.writeAll(output, buffer[0..<count], write: calls.write) else {
        throw failure("the copy beside \(target) could not be written")
      }
    }
    // Flushed before the rename, so the destination is never replaced by a copy that is
    // not yet on disk.
    guard calls.sync(output) == 0 else {
      throw failure("the copy beside \(target) could not be flushed")
    }
  }

  /// A failure saying `what`, with the system's reason for the last error.
  private static func failure(_ what: String) -> Failure {
    Failure(description: "\(what): \(String(cString: strerror(errno)))")
  }
}
