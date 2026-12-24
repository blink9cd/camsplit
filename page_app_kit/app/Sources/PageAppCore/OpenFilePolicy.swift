import Foundation

/// Facts gathered by the live layer about a `realpath`-resolved file for `open-file`.
public struct ResolvedFileFacts: Sendable {
  /// The canonical path returned by `realpath`.
  public let path: String
  /// Whether `fstat` and URL resource values reported a regular, non-symlink file.
  public let isRegularFile: Bool
  /// The raw POSIX mode bits from `fstat`.
  public let mode: mode_t
  /// Whether `access(path, X_OK) == 0`.
  public let isExecutableByAccess: Bool
  /// Whether `URLResourceValues.isPackage` or `NSWorkspace.shared.isFilePackage` reported a bundle.
  public let isFilePackage: Bool
  /// Whether `URLResourceValues.isAliasFile` reported a Finder alias.
  public let isAliasFile: Bool

  /// Record the inspected properties of one resolved path.
  public init(
    path: String, isRegularFile: Bool, mode: mode_t, isExecutableByAccess: Bool,
    isFilePackage: Bool, isAliasFile: Bool
  ) {
    self.path = path
    self.isRegularFile = isRegularFile
    self.mode = mode
    self.isExecutableByAccess = isExecutableByAccess
    self.isFilePackage = isFilePackage
    self.isAliasFile = isAliasFile
  }
}

/// Pure safety policy for the `open-file` native action: validates the requested input path
/// and the resolved file's type, alias flag, extension, package flag, and executable bits.
public enum OpenFilePolicy {
  /// Executable permission mask (`u+x`, `g+x`, `o+x`).
  private static let executableMask: mode_t = 0o111

  /// Why `path` cannot be opened before touching the file system, or nil when it passes.
  public static func validateInputPath(_ path: String, allowedExtensions: [String]) -> String? {
    guard !allowedExtensions.isEmpty else {
      return "open-file is disabled because open_file_extensions is empty"
    }
    guard !path.isEmpty, path.hasPrefix("/") else {
      return "open-file requires a non-empty absolute path"
    }
    guard !path.hasSuffix("/") else {
      return "open-file refuses paths with a trailing slash"
    }
    if path.unicodeScalars.contains(where: isControlOrFormat) {
      return "open-file refuses paths containing control or format characters"
    }
    return nil
  }

  /// Why the resolved file in `facts` cannot be opened, or nil when every safety check passes.
  ///
  /// Refusal messages omit `facts.path` so a symlink's `realpath`-resolved target is never leaked.
  public static func validateResolved(
    _ facts: ResolvedFileFacts, allowedExtensions: [String]
  ) -> String? {
    guard !facts.path.hasSuffix("/") else {
      return "open-file refuses paths with a trailing slash"
    }
    guard facts.isRegularFile else {
      return "open-file only opens regular files"
    }
    guard !facts.isAliasFile else {
      return "open-file refuses alias files"
    }
    guard let ext = asciiLowercasedExtension(of: facts.path),
      allowedExtensions.contains("." + ext)
    else {
      return "open-file does not allow that file extension"
    }
    guard !facts.isFilePackage else {
      return "open-file refuses package bundles"
    }
    guard (facts.mode & executableMask) == 0, !facts.isExecutableByAccess else {
      return "open-file refuses executable files"
    }
    return nil
  }

  /// Lowercase `path`'s extension as pure ASCII, or nil when empty or holding any non-ASCII byte.
  private static func asciiLowercasedExtension(of path: String) -> String? {
    let raw = URL(filePath: path).pathExtension
    guard !raw.isEmpty else { return nil }
    var bytes: [UInt8] = []
    bytes.reserveCapacity(raw.utf8.count)
    for byte in raw.utf8 {
      guard byte < 0x80 else { return nil }
      let lowered = (byte >= 0x41 && byte <= 0x5A) ? byte + 0x20 : byte
      bytes.append(lowered)
    }
    return String(bytes: bytes, encoding: .utf8)
  }
}
