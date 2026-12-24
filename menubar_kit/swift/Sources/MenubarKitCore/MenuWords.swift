import Foundation

/// The words every kit tray's menu shares, so an overflow, a fold, a missing page, and a
/// shortcut read alike in each.
public enum MenuWords {
  /// The trailing text of a page action, and of every row opening that page, while the page
  /// does not exist yet: the action shows disabled with it, never hidden.
  public static let noPageYet = "no page yet"
  /// The mark drawn before an item's Command-key shortcut.
  public static let commandMark = "⌘"

  /// The gray note counting `count` rows the menu cut, which only the page shows, as
  /// "3 more on the page".
  public static func moreOnPage(_ count: Int) -> String {
    "\(count) more on the page"
  }

  /// A fold-out's title for `count` rows folded into it, as "3 more", or with the tray's
  /// `noun` after the count, as "3 more healthy".
  public static func more(_ count: Int, noun: String? = nil) -> String {
    guard let noun else { return "\(count) more" }
    return "\(count) more \(noun)"
  }

  /// A page action's trailing text: none while the page exists, else `noPageYet`.
  public static func pageTrailing(hasPage: Bool) -> String? {
    hasPage ? nil : noPageYet
  }

  /// A switch row's trailing text while its command runs, which may take minutes on a busy
  /// Mac, so the wait reads as work and not as a dead switch; none once it has ended.
  public static func switchTrailing(pending: Bool) -> String? {
    pending ? "switching…" : nil
  }

  /// How an item shows its Command-key shortcut, as a menu does: the mark, then `key`
  /// uppercased; a key with no case, such as ",", shows as it is.
  public static func shortcutLabel(_ key: Character) -> String {
    commandMark + String(key).uppercased()
  }
}

// The words of the controls that clear a problem.
extension MenuWords {
  /// The button that marks a problem seen.
  public static let acknowledge = "Acknowledge"
  /// The button that brings an acknowledged problem back.
  public static let undo = "Undo"
  /// The Acknowledge button's tooltip.
  public static let acknowledgeHelp =
    "Acknowledge: seen, nothing to do. It returns if it changes, gets worse, or fails again."
  /// The Undo button's tooltip.
  public static let undoHelp = "Undo: show this as a problem again."
  /// The Acknowledge all item's tooltip.
  public static let acknowledgeAllHelp =
    "Acknowledge every problem in this section, folded ones too. Each returns if it changes, "
    + "gets worse, or fails again."
  /// What VoiceOver adds to an acknowledged row, whose quiet look it cannot see.
  public static let acknowledgedValue = "acknowledged"
  /// What a row reads while the action its button started still runs.
  public static let running = "Running…"

  /// The item that marks all `count` problems of its section seen, those folded too, as
  /// "Acknowledge all (9)".
  public static func acknowledgeAll(_ count: Int) -> String {
    "Acknowledge all (\(count))"
  }

  /// The folded group's title for `count` acknowledged problems, as "Acknowledged (3)".
  public static func acknowledged(_ count: Int) -> String {
    "Acknowledged (\(count))"
  }

  /// What VoiceOver reads for the Acknowledge button of the row `name`.
  public static func acknowledgeLabel(_ name: String) -> String {
    "\(acknowledge) \(name)"
  }

  /// What VoiceOver reads for the Undo button of the row `name`.
  public static func undoLabel(_ name: String) -> String {
    "\(undo) acknowledging \(name)"
  }

  /// What VoiceOver reads for the button titled `title` on the row `name`.
  public static func actionLabel(_ title: String, _ name: String) -> String {
    "\(title), \(name)"
  }
}
