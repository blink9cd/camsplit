// `open-file`'s runtime safety checks: realpath resolution, pinned O_NOFOLLOW/fstat/F_GETPATH
// verification, URL resource values (Finder alias, package, symlink, regular file), extension
// allowlist, bundle/package refusal, and executable refusal.
//
// Excluded from coverage as a real-host seam: it calls realpath(3), open(2), fstat(2), fcntl(2),
// access(2), URL.resourceValues(forKeys:), and NSWorkspace.shared.isFilePackage(atPath:). Pure
// policy lives in PageAppCore's `OpenFilePolicy` at 100%, and PageAppLiveTests proves each
// real-filesystem case.
import AppKit
import Darwin
import Foundation
import PageAppCore

/// Resolves and validates a file path before opening it with its default application.
enum OpenFile {
  /// Why a file was refused for opening.
  struct Failure: Error, CustomStringConvertible {
    let description: String
  }

  /// The default AppKit bundle/package check.
  @MainActor
  static func defaultIsFilePackage(_ path: String) -> Bool {
    NSWorkspace.shared.isFilePackage(atPath: path)
  }

  /// Resolve `path` and verify it satisfies every `open-file` safety requirement.
  ///
  /// Error descriptions never include the `realpath`-resolved path so symlink targets are not
  /// leaked back to the page.
  @MainActor
  static func resolveForOpen(
    _ path: String, allowedExtensions: [String],
    isFilePackage: @MainActor (String) -> Bool = defaultIsFilePackage
  ) -> Result<URL, Failure> {
    if let problem = OpenFilePolicy.validateInputPath(path, allowedExtensions: allowedExtensions) {
      return .failure(Failure(description: problem))
    }
    guard let raw = realpath(path, nil) else {
      return .failure(Failure(description: "\(path) could not be resolved"))
    }
    defer { free(raw) }
    let resolved = String(cString: raw)
    guard let preliminary = inspectPinned(resolved) else {
      return .failure(Failure(description: "\(path) could not be inspected"))
    }
    // Check extension, regular-file, alias, and executable policy before invoking AppKit.
    if let problem = OpenFilePolicy.validateResolved(
      preliminary, allowedExtensions: allowedExtensions)
    {
      return .failure(Failure(description: problem))
    }
    if isFilePackage(resolved) {
      let packageFacts = ResolvedFileFacts(
        path: preliminary.path,
        isRegularFile: preliminary.isRegularFile,
        mode: preliminary.mode,
        isExecutableByAccess: preliminary.isExecutableByAccess,
        isFilePackage: true,
        isAliasFile: preliminary.isAliasFile)
      if let problem = OpenFilePolicy.validateResolved(
        packageFacts, allowedExtensions: allowedExtensions)
      {
        return .failure(Failure(description: problem))
      }
    }
    return .success(URL(filePath: resolved))
  }

  /// Pin `resolved` with `O_NOFOLLOW`, `fstat`, and `F_GETPATH`, then gather URL resource values
  /// and `access(..., X_OK)` facts. Returns nil when any syscall or resource lookup fails.
  private static func inspectPinned(_ resolved: String) -> ResolvedFileFacts? {
    // Pin the resolved target without following any symlink or blocking on a FIFO.
    let descriptor = open(resolved, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC)
    guard descriptor >= 0 else { return nil }
    defer { close(descriptor) }

    var status = stat()
    guard fstat(descriptor, &status) == 0, Self.path(of: descriptor) == resolved else {
      return nil
    }
    guard
      let values = try? URL(filePath: resolved).resourceValues(forKeys: [
        .isAliasFileKey, .isSymbolicLinkKey, .isPackageKey, .isRegularFileKey,
      ])
    else { return nil }

    // Fail closed unless `access(..., X_OK)` explicitly reports EACCES (non-executable).
    let isExecutableByAccess: Bool
    if access(resolved, X_OK) == 0 {
      isExecutableByAccess = true
    } else if errno == EACCES {
      isExecutableByAccess = false
    } else {
      return nil
    }

    let isRegular =
      (status.st_mode & S_IFMT) == S_IFREG
      && values.isRegularFile == true
      && values.isSymbolicLink != true
    return ResolvedFileFacts(
      path: resolved,
      isRegularFile: isRegular,
      mode: status.st_mode,
      isExecutableByAccess: isExecutableByAccess,
      isFilePackage: values.isPackage == true,
      isAliasFile: values.isAliasFile == true)
  }

  /// The path the open `descriptor` names, links resolved, or nil.
  private static func path(of descriptor: Int32) -> String? {
    var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN))
    guard fcntl(descriptor, F_GETPATH, &buffer) == 0 else { return nil }
    let bytes = buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }
    return String(bytes: bytes, encoding: .utf8)
  }
}
