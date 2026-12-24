// How soon a tooltip shows in the app's window: macOS waits about a second
// before the first tooltip after a click, which made a grayed button's reason feel slow.

/// The app's tooltip delay, set through AppKit's own user default.
public enum ToolTipDelay {
  /// AppKit's default naming the wait, in milliseconds, before the first tooltip shows.
  public static let key = "NSInitialToolTipDelay"
  /// The wait the owner chose: about a third of a second.
  public static let milliseconds = 300

  /// What the app registers at launch. A registered default is the lowest layer, so a
  /// delay the user set for every app still wins.
  public static var registeredDefaults: [String: Int] { [key: milliseconds] }
}
