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
    return writeTempAndRename(parentFD: parentFD, leaf: leaf, data: data, spec: spec)
  }

  /// Whether `spec.target`'s leaf (not a parent directory) is a symbolic link.
  public static func isLeafSymlink(for spec: SecretSpec, home: URL) -> Bool {
    guard let (parents, leaf) = splitTarget(spec.target),
      case .success(let parentFD?) = openExistingParent(parents: parents, home: home)
    else { return false }
    defer { close(parentFD) }
    var info = stat()
    return fstatat(parentFD, leaf, &info, AT_SYMLINK_NOFOLLOW) == 0
      && (info.st_mode & S_IFMT) == S_IFLNK
  }

  /// Tighten an existing regular secret file to `spec.mode` using `O_NOFOLLOW` and `fchmod`.
  ///
  /// Refuses symlinks and non-regular files. A file with mode `0000` cannot be opened
  /// with `O_RDONLY`, so callers can offer saving a new value atomically instead.
  public static func fixPermissions(
    for spec: SecretSpec, home: URL
  ) -> Result<SecretStatus, SecretError> {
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
      let descriptor = openat(parentFD, leaf, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
      guard descriptor >= 0 else {
        if errno == ENOENT {
          return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
        }
        if errno == ELOOP {
          return .failure(.symlinkRefused("refusing symlink in secret target path"))
        }
        return .failure(
          .ioFailure(
            "could not open secret file to fix permissions; save a new value to replace it"
          ))
      }
      defer { close(descriptor) }
      var info = stat()
      guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
        return .failure(.invalidTarget("secret target is not a regular file"))
      }
      guard fchmod(descriptor, mode_t(spec.mode)) == 0 else {  // coverage: ignore: FS error only
        return .failure(.ioFailure("could not update secret file permissions"))
      }
      var updated = stat()
      guard fstat(descriptor, &updated) == 0 else {  // coverage: ignore: kernel/FS error only
        return .failure(.ioFailure("could not verify secret file permissions"))
      }
      return .success(
        SecretStatus(id: spec.id, configured: true, modeOK: isModeOK(updated.st_mode, for: spec)))
    }
  }

  /// Remove a symbolic link standing at `spec.target`'s leaf without following it.
  ///
  /// Parent-directory symlinks are refused so a symlinked dotfiles folder is never removed.
  public static func removeSymlink(
    for spec: SecretSpec, home: URL
  ) -> Result<SecretStatus, SecretError> {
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
      guard (info.st_mode & S_IFMT) == S_IFLNK else {
        return .failure(.invalidTarget("secret target is not a symbolic link"))
      }
      guard unlinkat(parentFD, leaf, 0) == 0 else {
        return .failure(.ioFailure("could not remove symbolic link"))
      }
      return .success(SecretStatus(id: spec.id, configured: false, modeOK: false))
    }
  }

  /// Atomically replace a leaf symbolic link at `spec.target` with a private secret file.
  ///
  /// Validates `value` and writes the temp file before `renameat`, so a bad value or write
  /// error leaves disk state untouched and `renameat` never follows the symlink target.
  public static func replaceSymlink(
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
    switch openExistingParent(parents: parents, home: home) {
    case .failure(let error):
      return .failure(error)
    case .success(nil):
      return .failure(.invalidTarget("secret target is not a symbolic link"))
    case .success(let parentFD?):
      defer { close(parentFD) }
      var info = stat()
      guard fstatat(parentFD, leaf, &info, AT_SYMLINK_NOFOLLOW) == 0,
        (info.st_mode & S_IFMT) == S_IFLNK
      else {
        return .failure(.invalidTarget("secret target is not a symbolic link"))
      }
      return writeTempAndRename(parentFD: parentFD, leaf: leaf, data: data, spec: spec)
    }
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
}
