// Pure routing rules for opening paths from the menu and handling link clicks inside the
// in-app status window.
import Foundation

/// Where a menu click on `path` should open.
public enum PageOpenRoute: Equatable, Sendable {
  /// Show a local `.html` or `.htm` file in the tray's in-app window.
  case inAppHTML
  /// Hand a non-HTML file (such as a `.log` or `.md` file) to its default macOS app.
  case external

  /// Classify `path` by its file extension.
  public static func classify(path: String) -> PageOpenRoute {
    let ext = URL(fileURLWithPath: path).pathExtension.lowercased()
    return (ext == "html" || ext == "htm") ? .inAppHTML : .external
  }
}

/// How the in-app web view should handle a navigation target.
public enum PageLinkDecision: Equatable, Sendable {
  /// Let the web view handle the navigation natively (same-file anchor or HTML inside the
  /// current read-access root).
  case allowInPlace
  /// Cancel the blocked cross-root navigation and reload `URL` with read access scoped to
  /// its parent directory.
  case reloadWithAccess(URL)
  /// Hand the URL (external `http`/`https` or local non-HTML file) to macOS.
  case openExternal(URL)
  /// Reject unknown or unsafe schemes.
  case cancel

  /// Decide how to handle `target` when `current` is displayed with read access rooted at
  /// `readAccessRoot`.
  public static func decide(
    target: URL, current: URL, readAccessRoot: URL
  ) -> PageLinkDecision {
    let scheme = target.scheme?.lowercased() ?? ""
    if scheme == "http" || scheme == "https" {
      return .openExternal(target)
    }
    guard target.isFileURL else {
      return .cancel
    }

    let stdTarget = target.standardizedFileURL
    let stdCurrent = current.standardizedFileURL
    guard PageOpenRoute.classify(path: stdTarget.path) == .inAppHTML else {
      return .openExternal(stdTarget)
    }

    if stdTarget.path == stdCurrent.path, target.fragment != nil {
      return .allowInPlace
    }

    let rootPath = readAccessRoot.standardizedFileURL.path
    let rootPrefix = rootPath.hasSuffix("/") ? rootPath : rootPath + "/"
    if stdTarget.path.hasPrefix(rootPrefix) {
      return .allowInPlace
    }
    return .reloadWithAccess(stdTarget)
  }
}
