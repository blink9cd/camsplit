import Darwin
import Foundation

// Low-level pinned-FD helpers for SecretStore: parent directory traversal, atomic temp-file
// write/rename, mode validation, and leaf stat.
extension SecretStore {
  /// Whether `mode` is user-only with no special bits (setuid, setgid, sticky) and
  /// satisfies `spec` (accepting `0400` alongside `0600`).
  static func isModeOK(_ mode: mode_t, for spec: SecretSpec) -> Bool {
    let bits = mode & 0o7777
    return bits == mode_t(spec.mode) || bits == 0o400
  }

  /// Create a mode-locked temp file under `parentFD`, flush it, and rename onto `leaf`.
  static func writeTempAndRename(
    parentFD: Int32, leaf: String, data: Data, spec: SecretSpec
  ) -> Result<SecretStatus, SecretError> {
    let tempName = ".secret-\(UUID().uuidString).tmp"
    let descriptor = openat(
      parentFD, tempName, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode_t(spec.mode))
    guard descriptor >= 0 else {
      return .failure(.ioFailure("could not create temporary secret file"))
    }
    let wrote =
      fchmod(descriptor, mode_t(spec.mode)) == 0
      && writeAll(descriptor, data)
      && fsync(descriptor) == 0
    close(descriptor)
    guard wrote, renameat(parentFD, tempName, parentFD, leaf) == 0 else {
      unlinkat(parentFD, tempName, 0)
      return .failure(.ioFailure("could not write secret file"))
    }
    return statLeaf(parentFD: parentFD, leaf: leaf, spec: spec)
  }

  /// Write every byte of `data` to `descriptor`, resuming partial writes and retrying on `EINTR`.
  static func writeAll(
    _ descriptor: Int32, _ data: Data, write: WriteCall = { Darwin.write($0, $1, $2) }
  ) -> Bool {
    let raw = (data as NSData).bytes
    var offset = 0
    while offset < data.count {
      let written = write(descriptor, raw + offset, data.count - offset)
      if written < 0, errno == EINTR { continue }
      if written == 0 { errno = EIO }
      guard written > 0 else { return false }
      offset += written
    }
    return true
  }

  /// Split a validated `~/...` target into `(parents, leaf)`, or nil when invalid.
  static func splitTarget(_ target: String) -> (ArraySlice<String>, String)? {
    guard let parts = SecretSpec.relativeComponents(of: target), let leaf = parts.last else {
      return nil
    }
    return (parts.dropLast(), leaf)
  }

  /// Outcome of stepping into one child directory component with `O_DIRECTORY | O_NOFOLLOW`.
  private enum ChildDirResult {
    case opened(Int32)
    case missing
    case failure(SecretError)
  }

  /// Open `part` under `parentFD` without following symlinks.
  ///
  /// On macOS, `openat` with both `O_DIRECTORY` and `O_NOFOLLOW` can return either `ELOOP` or
  /// `ENOTDIR` for a symlink to a directory, so non-`ENOENT` failures inspect `fstatat` with
  /// `AT_SYMLINK_NOFOLLOW` to distinguish a symlink from a non-directory file.
  private static func openChildDir(parentFD: Int32, part: String) -> ChildDirResult {
    let next = openat(parentFD, part, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    if next >= 0 { return .opened(next) }
    if errno == ENOENT { return .missing }
    var info = stat()
    if fstatat(parentFD, part, &info, AT_SYMLINK_NOFOLLOW) == 0,
      (info.st_mode & S_IFMT) == S_IFLNK
    {
      return .failure(.symlinkRefused("refusing symlink in secret target path"))
    }
    return .failure(.invalidTarget("secret parent path is not a directory"))
  }

  /// Pin `home` and step through existing `parents`; returns nil if any parent is missing.
  static func openExistingParent(
    parents: ArraySlice<String>, home: URL
  ) -> Result<Int32?, SecretError> {
    var current = open(home.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    guard current >= 0 else {
      return .failure(.invalidTarget("secret home directory could not be opened"))
    }
    for part in parents {
      switch openChildDir(parentFD: current, part: part) {
      case .opened(let next):
        close(current)
        current = next
      case .missing:
        close(current)
        return .success(nil)
      case .failure(let error):
        close(current)
        return .failure(error)
      }
    }
    return .success(current)
  }

  /// Pin `home` and step through `parents`, creating missing directories at mode `0700`.
  static func openOrCreateParent(
    parents: ArraySlice<String>, home: URL
  ) -> Result<Int32, SecretError> {
    var current = open(home.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    guard current >= 0 else {
      return .failure(.invalidTarget("secret home directory could not be opened"))
    }
    for part in parents {
      switch openChildDir(parentFD: current, part: part) {
      case .opened(let next):
        close(current)
        current = next
      case .missing:
        if mkdirat(current, part, 0o700) == 0,
          case .opened(let next) = openChildDir(parentFD: current, part: part)
        {
          close(current)
          current = next
        } else {
          close(current)
          return .failure(.ioFailure("could not create secret parent directory"))
        }
      case .failure(let error):
        close(current)
        return .failure(error)
      }
    }
    return .success(current)
  }

  /// Inspect `leaf` inside pinned `parentFD` with `AT_SYMLINK_NOFOLLOW`.
  static func statLeaf(
    parentFD: Int32, leaf: String, spec: SecretSpec
  ) -> Result<SecretStatus, SecretError> {
    var info = stat()
    guard fstatat(parentFD, leaf, &info, AT_SYMLINK_NOFOLLOW) == 0 else {
      return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
    }
    if (info.st_mode & S_IFMT) == S_IFLNK {
      return .failure(.symlinkRefused("refusing symlink in secret target path"))
    }
    guard (info.st_mode & S_IFMT) == S_IFREG else {
      return .failure(.invalidTarget("secret target is not a regular file"))
    }
    return .success(
      SecretStatus(id: spec.id, configured: true, modeOK: isModeOK(info.st_mode, for: spec)))
  }
}
