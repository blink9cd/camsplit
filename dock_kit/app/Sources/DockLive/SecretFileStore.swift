// Reads configured status and writes secret files atomically at mode 0600 inside 0700
// parent folders using FD-pinned openat/mkdirat/renameat/unlinkat traversal, refusing
// symlinks at every path component and never logging secret values.
//
// Excluded from coverage as a real-host seam; proven at the file system by DockLiveTests.
import DockCore
import Foundation

/// File-system errors from saving or clearing a declared secret (never includes any value).
enum SecretStoreError: Error, LocalizedError {
  case invalidTarget
  case symlinkOrNonRegularFile

  var errorDescription: String? {
    switch self {
    case .invalidTarget:
      return "The secret target path is not allowed."
    case .symlinkOrNonRegularFile:
      return "The secret target is a symlink or not a regular file."
    }
  }
}

/// Real-host file operations for manifest-declared secrets (`SecretSpec`).
enum SecretFileStore {
  /// The file mode for every written secret file.
  static let fileMode: mode_t = 0o600
  /// The directory mode for newly created parent directories.
  static let dirMode: mode_t = 0o700

  /// Whether *spec* is configured on disk under *home*. Never logs or returns the value.
  static func isConfigured(_ spec: SecretSpec, home: String = NSHomeDirectory()) -> Bool {
    guard let parts = SecretTarget.components(spec.target), let leaf = parts.last,
      let parentFD = try? openParentDirectory(
        home: home, dirs: Array(parts.dropLast()), create: false)
    else { return false }
    defer { close(parentFD) }
    guard let data = try? readRegularAt(parentFD: parentFD, leaf: leaf) else { return false }
    return SecretCodec.isConfigured(spec, fileData: data)
  }

  /// Write *value* into *spec*'s target under *home* atomically at mode 0600 (creating
  /// missing parent folders at 0700), refusing any symlink or non-regular file along the
  /// path and refusing to overwrite an oversized or unreadable existing file.
  static func save(
    _ spec: SecretSpec, value: String, home: String = NSHomeDirectory()
  ) throws {
    guard let parts = SecretTarget.components(spec.target), let leaf = parts.last else {
      throw SecretStoreError.invalidTarget
    }
    guard
      let parentFD = try openParentDirectory(
        home: home, dirs: Array(parts.dropLast()), create: true)
    else { throw SecretStoreError.invalidTarget }
    defer { close(parentFD) }

    let existing = try readRegularAt(parentFD: parentFD, leaf: leaf)
    let rendered = try SecretCodec.renderUpdate(spec, existing: existing, value: value).get()
    try writePrivateAt(parentFD: parentFD, leaf: leaf, data: rendered)
  }

  /// Remove *spec*'s value from its target under *home* (deleting the file for `.raw`),
  /// refusing symlinks and oversized or unreadable existing files.
  static func clear(_ spec: SecretSpec, home: String = NSHomeDirectory()) throws {
    guard let parts = SecretTarget.components(spec.target), let leaf = parts.last else {
      throw SecretStoreError.invalidTarget
    }
    guard
      let parentFD = try openParentDirectory(
        home: home, dirs: Array(parts.dropLast()), create: false)
    else { return }
    defer { close(parentFD) }

    guard let existing = try readRegularAt(parentFD: parentFD, leaf: leaf) else { return }
    let updated = try SecretCodec.renderRemoval(spec, existing: existing).get()
    if let data = updated {
      try writePrivateAt(parentFD: parentFD, leaf: leaf, data: data)
    } else {
      var info = stat()
      guard fstatat(parentFD, leaf, &info, AT_SYMLINK_NOFOLLOW) == 0 else {
        if errno == ENOENT { return }
        throw lastError()
      }
      guard info.st_mode & S_IFMT == S_IFREG else {
        throw SecretStoreError.symlinkOrNonRegularFile
      }
      guard unlinkat(parentFD, leaf, 0) == 0 || errno == ENOENT else { throw lastError() }
    }
  }

  /// Read a manifest-declared TOML boolean switch under *home*, returning *spec.defaultValue*
  /// when the target file, section, or key is absent or unreadable.
  static func readTomlBool(_ spec: TomlSwitchSpec, home: String = NSHomeDirectory()) -> Bool {
    guard let parts = SecretTarget.components(spec.target), let leaf = parts.last,
      let parentFD = try? openParentDirectory(
        home: home, dirs: Array(parts.dropLast()), create: false)
    else { return spec.defaultValue }
    defer { close(parentFD) }
    guard let data = try? readRegularAt(parentFD: parentFD, leaf: leaf),
      let text = String(data: data, encoding: .utf8)
    else { return spec.defaultValue }
    return SecretCodec.tomlBoolValue(
      text, section: spec.section, key: spec.key, defaultValue: spec.defaultValue)
  }

  /// Atomically update *spec*'s TOML boolean under *home* at mode 0600 (preserving comments
  /// and sibling keys), refusing symlinks, non-regular files, and oversized or non-UTF-8 files.
  static func writeTomlBool(
    _ spec: TomlSwitchSpec, value: Bool, home: String = NSHomeDirectory()
  ) throws {
    guard let parts = SecretTarget.components(spec.target), let leaf = parts.last else {
      throw SecretStoreError.invalidTarget
    }
    guard
      let parentFD = try openParentDirectory(
        home: home, dirs: Array(parts.dropLast()), create: true)
    else { throw SecretStoreError.invalidTarget }
    defer { close(parentFD) }

    let existingText: String
    if let existing = try readRegularAt(parentFD: parentFD, leaf: leaf) {
      guard let decoded = String(data: existing, encoding: .utf8) else {
        throw SecretWriteError.unreadable
      }
      existingText = decoded
    } else {
      existingText = ""
    }
    let updated = SecretCodec.updateTomlBool(
      existingText, section: spec.section, key: spec.key, value: value)
    let data = Data(updated.utf8)
    guard data.count <= SecretCodec.maxBytes else { throw SecretWriteError.tooLarge }
    try writePrivateAt(parentFD: parentFD, leaf: leaf, data: data)
  }

  /// Pin *home* and walk each intermediate component with `O_NOFOLLOW`, creating missing
  /// directories at mode 0700 when *create* is true. Returns nil only when *create* is
  /// false and a directory does not exist (`ENOENT`).
  private static func openParentDirectory(
    home: String, dirs: [String], create: Bool
  ) throws -> Int32? {
    guard var currentFD = try openHomeDirectory(home: home, create: create) else { return nil }
    for part in dirs {
      guard let nextFD = try stepDirectory(parentFD: currentFD, name: part, create: create) else {
        close(currentFD)
        return nil
      }
      close(currentFD)
      currentFD = nextFD
    }
    return currentFD
  }

  /// Pin *home* as a directory FD, creating it at mode 0700 when *create* is true.
  private static func openHomeDirectory(home: String, create: Bool) throws -> Int32? {
    guard home.hasPrefix("/"), !home.unicodeScalars.contains("\0") else {
      throw SecretStoreError.invalidTarget
    }
    var homeFD = Darwin.open(home, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    if homeFD >= 0 { return homeFD }
    if errno == ENOENT {
      guard create else { return nil }
      try FileManager.default.createDirectory(
        atPath: home, withIntermediateDirectories: true,
        attributes: [.posixPermissions: Int(dirMode)])
      homeFD = Darwin.open(home, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    }
    guard homeFD >= 0 else { throw lastError() }
    return homeFD
  }

  /// Advance one directory component under *parentFD* with `O_NOFOLLOW`.
  private static func stepDirectory(parentFD: Int32, name: String, create: Bool) throws -> Int32? {
    let flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC
    if let existing = try openDirectoryComponent(parentFD: parentFD, name: name, flags: flags) {
      return existing
    }
    guard create else { return nil }
    let didCreate = try ensureDirectoryComponent(parentFD: parentFD, name: name)
    guard let created = try openDirectoryComponent(parentFD: parentFD, name: name, flags: flags)
    else { throw posixError(ENOENT) }
    if didCreate {
      guard fchmod(created, dirMode) == 0 else {
        let err = errno
        close(created)
        throw posixError(err)
      }
    }
    return created
  }

  /// Open one directory component under *parentFD*; returns nil on `ENOENT`, throws
  /// `SecretStoreError.symlinkOrNonRegularFile` on `ELOOP`/`ENOTDIR`, else `POSIXError`.
  private static func openDirectoryComponent(
    parentFD: Int32, name: String, flags: Int32
  ) throws -> Int32? {
    let descriptor = openat(parentFD, name, flags)
    if descriptor >= 0 { return descriptor }
    let err = errno
    if err == ENOENT { return nil }
    if err == ELOOP || err == ENOTDIR { throw SecretStoreError.symlinkOrNonRegularFile }
    throw posixError(err)
  }

  /// Create directory *name* under *parentFD* with `dirMode`; returns true if created now.
  private static func ensureDirectoryComponent(parentFD: Int32, name: String) throws -> Bool {
    if mkdirat(parentFD, name, dirMode) == 0 { return true }
    if errno == EEXIST { return false }
    throw lastError()
  }

  /// Read *leaf* under pinned *parentFD*: returns nil ONLY on `ENOENT`; throws
  /// `SecretStoreError.symlinkOrNonRegularFile` on symlinks/non-regular files,
  /// `SecretWriteError.tooLarge` if the file exceeds `SecretCodec.maxBytes`, and
  /// `POSIXError` on any other open/read failure.
  private static func readRegularAt(parentFD: Int32, leaf: String) throws -> Data? {
    let descriptor = openat(parentFD, leaf, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT { return nil }
      if errno == ELOOP { throw SecretStoreError.symlinkOrNonRegularFile }
      throw lastError()
    }
    defer { close(descriptor) }

    var info = stat()
    guard fstat(descriptor, &info) == 0 else { throw lastError() }
    guard info.st_mode & S_IFMT == S_IFREG else {
      throw SecretStoreError.symlinkOrNonRegularFile
    }
    return try readBounded(descriptor: descriptor, maxBytes: SecretCodec.maxBytes)
  }

  /// Read up to *maxBytes* from *descriptor*, throwing `SecretWriteError.tooLarge` if larger.
  private static func readBounded(descriptor: Int32, maxBytes: Int) throws -> Data {
    let limit = maxBytes + 1
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while data.count < limit {
      let want = min(buffer.count, limit - data.count)
      let count = buffer.withUnsafeMutableBytes { ptr in
        Darwin.read(descriptor, ptr.baseAddress, want)
      }
      if count < 0 {
        if errno == EINTR { continue }
        throw lastError()
      }
      if count == 0 { break }
      data.append(buffer, count: count)
    }
    if data.count > maxBytes { throw SecretWriteError.tooLarge }
    return data
  }

  /// Atomically write *data* to *leaf* under pinned *parentFD* with mode 0600, using a
  /// sibling temp file, `fchmod`, full-write `EINTR` loop, `fsync`, and `renameat`.
  private static func writePrivateAt(parentFD: Int32, leaf: String, data: Data) throws {
    let tmpName = ".\(leaf).\(UUID().uuidString).tmp"
    let tmpFD = openat(
      parentFD, tmpName, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, fileMode)
    guard tmpFD >= 0 else { throw lastError() }
    var closed = false
    do {
      guard fchmod(tmpFD, fileMode) == 0 else { throw lastError() }
      try writeAll(descriptor: tmpFD, data: data)
      guard fsync(tmpFD) == 0 else { throw lastError() }
      close(tmpFD)
      closed = true
      guard renameat(parentFD, tmpName, parentFD, leaf) == 0 else { throw lastError() }
      if fsync(parentFD) != 0 {
        let err = errno
        if err != EINVAL && err != ENOTSUP { throw posixError(err) }
      }
    } catch {
      if !closed { close(tmpFD) }
      _ = unlinkat(parentFD, tmpName, 0)
      throw error
    }
  }

  /// Write every byte of *data* to *descriptor*, retrying on `EINTR`.
  private static func writeAll(descriptor: Int32, data: Data) throws {
    try data.withUnsafeBytes { raw in
      guard let base = raw.baseAddress else { return }
      var written = 0
      while written < raw.count {
        let step = Darwin.write(descriptor, base.advanced(by: written), raw.count - written)
        if step < 0 {
          if errno == EINTR { continue }
          throw lastError()
        }
        written += step
      }
    }
  }

  private static func lastError() -> POSIXError {
    posixError(errno)
  }

  private static func posixError(_ code: Int32) -> POSIXError {
    POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
  }
}
