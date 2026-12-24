import Darwin
import Foundation

/// Safe filesystem operations for declared secrets under a home directory.
///
/// Every parent component is stepped through with `openat(..., O_DIRECTORY | O_NOFOLLOW)` from a
/// pinned `home` file descriptor, and every leaf check, temp creation, atomic rename, and removal
/// runs relative to the pinned parent descriptor (`fstatat`, `openat`, `renameat`, `unlinkat`).
public enum SecretStore {
  /// The signature of `write(2)`, injectable for testing partial writes and `EINTR` retries.
  typealias WriteCall = (Int32, UnsafeRawPointer, Int) -> Int

  /// Resolve `target` (`~/...`) under `home`, refusing traversal and any symlink along the path.
  public static func resolveTarget(_ target: String, home: URL) -> Result<URL, SecretError> {
    guard let parts = SecretSpec.relativeComponents(of: target) else {
      return .failure(.invalidTarget("secret target must be a clean ~/ relative path"))
    }
    var cursor = home
    for part in parts {
      cursor = cursor.appendingPathComponent(part)
      var info = stat()
      if lstat(cursor.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFLNK {
        return .failure(.symlinkRefused("refusing symlink in secret target path"))
      }
    }
    return .success(cursor)
  }

  /// Format a user-entered secret into file bytes (`KEY=VALUE\n` or `VALUE\n`).
  public static func formatContent(value: String, envKey: String?) -> Result<Data, SecretError> {
    let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, !trimmed.unicodeScalars.contains(where: isControlOrFormat) else {
      return .failure(
        .invalidValue("secret value must be a single non-empty line with no control characters"))
    }
    let line = envKey.map { "\($0)=\(trimmed)\n" } ?? "\(trimmed)\n"
    return .success(Data(line.utf8))
  }

  /// Inspect `spec`'s target with `fstatat(..., AT_SYMLINK_NOFOLLOW)` only (never reading bytes).
  public static func status(for spec: SecretSpec, home: URL) -> Result<SecretStatus, SecretError> {
    guard let (parents, leaf) = splitTarget(spec.target) else {
      return .failure(.invalidTarget("secret target must be a clean ~/ relative path"))
    }
    switch openExistingParent(parents: parents, home: home) {
    case .failure(let error):
      return .failure(error)
    case .success(nil):
      return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
    case .success(let parentFD?):
      defer { close(parentFD) }
      return statLeaf(parentFD: parentFD, leaf: leaf, spec: spec)
    }
  }

  /// Write `value` atomically to `spec.target` with `spec.mode`, creating parent dirs at `0700`.
  public static func write(
    value: String, for spec: SecretSpec, home: URL
  ) -> Result<SecretStatus, SecretError> {
    let data: Data
    switch formatContent(value: value, envKey: spec.envKey) {
    case .failure(let error): return .failure(error)
    case .success(let formatted): data = formatted
    }
    guard let (parents, leaf) = splitTarget(spec.target) else {
      return .failure(.invalidTarget("secret target must be a clean ~/ relative path"))
    }
    let parentFD: Int32
    switch openOrCreateParent(parents: parents, home: home) {
    case .failure(let error): return .failure(error)
    case .success(let opened): parentFD = opened
    }
    defer { close(parentFD) }
    var existing = stat()
    if fstatat(parentFD, leaf, &existing, AT_SYMLINK_NOFOLLOW) == 0,
      (existing.st_mode & S_IFMT) == S_IFLNK
    {
      return .failure(.symlinkRefused("refusing symlink in secret target path"))
    }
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

  /// Remove `spec`'s target file safely via the pinned parent directory (refusing symlinks).
  public static func remove(for spec: SecretSpec, home: URL) -> Result<SecretStatus, SecretError> {
    guard let (parents, leaf) = splitTarget(spec.target) else {
      return .failure(.invalidTarget("secret target must be a clean ~/ relative path"))
    }
    switch openExistingParent(parents: parents, home: home) {
    case .failure(let error):
      return .failure(error)
    case .success(nil):
      return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
    case .success(let parentFD?):
      defer { close(parentFD) }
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
      guard unlinkat(parentFD, leaf, 0) == 0 else {
        return .failure(.ioFailure("could not remove secret file"))
      }
      return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
    }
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
  private static func splitTarget(_ target: String) -> (ArraySlice<String>, String)? {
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
  private static func openExistingParent(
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
  private static func openOrCreateParent(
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
  private static func statLeaf(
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
    let modeOK = (info.st_mode & 0o777) == mode_t(spec.mode)
    return .success(SecretStatus(id: spec.id, configured: true, modeOK: modeOK))
  }
}
