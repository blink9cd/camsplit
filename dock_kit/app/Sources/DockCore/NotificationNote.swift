import Foundation
import UserNotifications

/// What the app asks notification permission for, and the note the window shows while the
/// app may not post. Notifications switched off are a state the owner chose in System
/// Settings, not a failure: the runner then posts its own, so results still arrive, only
/// without the app's buttons.
public enum NotificationNote {
  /// What the app asks permission for: alerts, sounds, and the badge. macOS ties a
  /// notifying app's Dock badge to its Badges notification setting, so an app that leaves
  /// `.badge` out of its request shows no badge, even one it sets on its own Dock tile.
  public static let requested: UNAuthorizationOptions = [.alert, .sound, .badge]

  /// The note under the window while the app may not post: nil when *allowed*, or while
  /// the answer is not yet known (nil), since then there is nothing to report.
  public static func text(allowed: Bool?, displayName: String) -> String? {
    guard allowed == false else { return nil }
    return "Notifications are off for \(displayName) in System Settings, so results arrive"
      + " without buttons."
  }
}
