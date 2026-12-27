// The Open Recent list, kept in the app's own defaults.
//
// Excluded from coverage as a real-host seam: it reads and writes UserDefaults.
// PageAppLiveTests proves its order, its bound, and its removals over a suite of its own.
import Foundation

/// The recent documents (project folders or files) the page reported opening, newest first,
/// as paths only: no bookmark, no file contents, and nothing else about the document.
@MainActor
public final class RecentFolders {
  /// The most folders kept.
  public static let limit = 10
  /// The defaults key the list is stored under.
  static let key = "PageAppRecentFolders"

  private let defaults: UserDefaults

  /// The list kept in `defaults`.
  public init(defaults: UserDefaults) {
    self.defaults = defaults
  }

  /// The folders, newest first.
  public var paths: [String] {
    defaults.stringArray(forKey: Self.key) ?? []
  }

  /// Put `path` first, removing an older entry for it and any past the limit.
  public func note(_ path: String) {
    store([path] + paths.filter { $0 != path })
  }

  /// Remove `path`, as when its folder is gone.
  public func drop(_ path: String) {
    store(paths.filter { $0 != path })
  }

  /// Empty the list.
  public func clear() {
    store([])
  }

  private func store(_ list: [String]) {
    defaults.set(Array(list.prefix(Self.limit)), forKey: Self.key)
  }
}
