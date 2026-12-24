// The app's loggers: the runner's hand-off of each finished job, and how the window comes
// forward.
//
// Excluded from coverage as a real-host seam: it only names the unified log's subsystem and
// categories. Read them with `log stream --info --predicate 'category == "handoff"'`, or
// `log show --predicate 'subsystem == "<bundle id>" AND category == "window"'`.
import Foundation
import os

/// Where the app's hops are logged, each under the bundle id as subsystem.
enum Log {
  /// The subsystem when the app runs outside a bundle, where there is no bundle id.
  static let unbundledSubsystem = "dock-kit-app"

  /// The subsystem: the bundle id, or ``unbundledSubsystem``.
  static let subsystem = Bundle.main.bundleIdentifier ?? unbundledSubsystem

  /// The hand-off logger, category `handoff`: the URL received, what it means, the
  /// announcement made from it, and the notification center's answer. A path or an item's
  /// name is logged `.private`; a job id, a URL's host, and an error code are public.
  static let handoff = Logger(subsystem: subsystem, category: "handoff")

  /// The window logger, category `window`, at the default level: each arrival of items
  /// or a URL, and each bring-forward's windows and decision, to diagnose the window's
  /// blank and redraw at a Dock drop (N3). It names no path.
  static let window = Logger(subsystem: subsystem, category: "window")
}
