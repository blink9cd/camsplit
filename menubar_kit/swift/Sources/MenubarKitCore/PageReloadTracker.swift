// Filters parent-directory file-watch notifications so only changes to the currently
// displayed HTML file trigger a reload.
import Foundation

/// Minimal stat metadata identifying one version of a file on disk.
public struct FileFingerprint: Equatable, Sendable {
  public let inode: UInt64
  public let mtimeSeconds: Int64
  public let mtimeNanos: Int64
  public let size: Int64

  public init(inode: UInt64, mtimeSeconds: Int64, mtimeNanos: Int64, size: Int64) {
    self.inode = inode
    self.mtimeSeconds = mtimeSeconds
    self.mtimeNanos = mtimeNanos
    self.size = size
  }
}

/// Action to take after checking the displayed file's current fingerprint.
public enum PageReloadAction: Equatable, Sendable {
  case none
  case reload
  case becameMissing
}

/// Tracks the last observed fingerprint of the currently displayed HTML file.
public struct PageReloadTracker: Equatable, Sendable {
  public private(set) var watchedPath: String?
  private var lastFingerprint: FileFingerprint?

  public init() {}

  /// Start tracking `path` with its initial `fingerprint` (nil if the file is missing).
  public mutating func reset(to path: String, fingerprint: FileFingerprint?) {
    watchedPath = path
    lastFingerprint = fingerprint
  }

  /// Compare the current `fingerprint` on disk (nil if missing) against the last observed
  /// state.
  public mutating func observe(_ fingerprint: FileFingerprint?) -> PageReloadAction {
    if fingerprint == lastFingerprint {
      return .none
    }
    lastFingerprint = fingerprint
    return fingerprint == nil ? .becameMissing : .reload
  }
}
