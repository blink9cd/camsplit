import Foundation

/// How the window comes forward for a drop, a show request, or a notification. Asking the
/// scene to open a window already open makes it blank and redraw, so an open window is
/// ordered front as it is, and the scene's open is asked for only when none is.
public enum WindowFront: Equatable, Sendable {
  /// No window of the scene is open: ask the scene to open one.
  case open
  /// Order the window at *index* front, restoring it first when it is minimized.
  case front(index: Int, deminiaturize: Bool)

  /// What the live layer reads off each of the app's windows.
  public struct Window: Equatable, Sendable {
    /// The window's identifier, or nil when it has none.
    public let identifier: String?
    /// Whether it is on screen.
    public let isVisible: Bool
    /// Whether it is minimized into the Dock.
    public let isMiniaturized: Bool
    /// Whether it is the key window, the one taking keystrokes.
    public let isKey: Bool
    /// Whether some part of it is on screen now (its occlusion state holds `visible`): false
    /// on another Space, or when other windows cover it whole.
    public let isUnoccluded: Bool

    /// A window's state. Only ``isShowing(_:sceneID:appIsActive:)`` reads *isKey* and
    /// *isUnoccluded*, so bringing the window forward may leave them false.
    public init(
      identifier: String?, isVisible: Bool, isMiniaturized: Bool, isKey: Bool = false,
      isUnoccluded: Bool = false
    ) {
      self.identifier = identifier
      self.isVisible = isVisible
      self.isMiniaturized = isMiniaturized
      self.isKey = isKey
      self.isUnoccluded = isUnoccluded
    }
  }

  /// The first window of the scene *sceneID* that is shown or minimized, ordered front;
  /// else ``open``. A closed window the scene still holds counts as closed.
  public static func decide(_ windows: [Window], sceneID: String) -> WindowFront {
    let index = windows.firstIndex {
      isScenes($0.identifier, sceneID: sceneID) && ($0.isVisible || $0.isMiniaturized)
    }
    guard let index else { return .open }
    return .front(index: index, deminiaturize: windows[index].isMiniaturized)
  }

  /// Whether the owner can see a window of the scene *sceneID*, so the run it shows is in
  /// front of them: only then does selecting a run mark it seen. The app must be active
  /// (*appIsActive*), and the window key, visible, uncovered, and not minimized.
  ///
  /// `isVisible` alone is true of a window behind another app's or on another Space, so it
  /// would mark a run seen while the owner works elsewhere. Key and active together say the
  /// owner is working in this window; key alone is not enough, since the app can stay
  /// active with its key window on a Space the owner has left, which only the occlusion
  /// state shows. Neither alone suffices, so both are asked for.
  public static func isShowing(_ windows: [Window], sceneID: String, appIsActive: Bool) -> Bool {
    appIsActive
      && windows.contains {
        isScenes($0.identifier, sceneID: sceneID) && $0.isKey && $0.isVisible
          && $0.isUnoccluded && !$0.isMiniaturized
      }
  }

  /// The one line a bring-forward logs (N3's diagnosis): whether the app was hidden when
  /// it was asked, each window by its index, identifier (`none` without one), and visible
  /// and minimized states, and the decision, `open` or `front <index>`, with `, restored`
  /// when a minimized window is brought back.
  public static func logLine(_ windows: [Window], appWasHidden: Bool, decision: WindowFront)
    -> String
  {
    let listed = windows.enumerated().map { index, window in
      "\(index) \(window.identifier ?? "none") visible \(yesNo(window.isVisible))"
        + " minimized \(yesNo(window.isMiniaturized))"
    }
    let shown = listed.isEmpty ? "none" : listed.joined(separator: ", ")
    let decided: String
    switch decision {
    case .open: decided = "open"
    case .front(let index, let deminiaturize):
      decided = "front \(index)" + (deminiaturize ? ", restored" : "")
    }
    return
      "bring forward: app hidden \(yesNo(appWasHidden)); windows: \(shown); decision \(decided)"
  }

  /// `yes` or `no`, as the log line spells a flag.
  static func yesNo(_ flag: Bool) -> String {
    flag ? "yes" : "no"
  }

  /// Whether *identifier* is the scene's: its id, or its id and a suffix SwiftUI adds
  /// after a hyphen (`main-AppWindow-1`).
  static func isScenes(_ identifier: String?, sceneID: String) -> Bool {
    guard let identifier else { return false }
    return identifier == sceneID || identifier.hasPrefix("\(sceneID)-")
  }
}
