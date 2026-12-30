// Reusable standalone NSWindow controller hosting a tray's MenuView when the user reopens
// an already-running menu-bar app from Spotlight or ~/Applications.
//
// Excluded from coverage as a real-host AppKit seam; verified live by
// MenubarKitViewsSmokeTests.
import AppKit
import MenubarKitCore
import SwiftUI

/// Hosts a tray app's `MenuView` inside a regular, resizable `NSWindow` when reopened from
/// Spotlight or Applications so every control stays reachable even when a crowded menu bar
/// hides the status item behind the notch.
@MainActor
public final class StandaloneMenuWindowController {
  /// Default starting size for a standalone tray menu window.
  public static let defaultSize = NSSize(width: MenuLayout.width + 24, height: 560)
  /// Minimum size the user can resize the window down to.
  public static let minSize = NSSize(width: 340, height: 360)

  private let title: String
  /// Exposed internally for `MenubarKitViewsSmokeTests`.
  internal private(set) var window: NSWindow?

  /// Create a controller titled `title`, defaulting to the bundle's display name or process name.
  public init(title: String? = nil) {
    self.title =
      title
      ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String)
      ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String)
      ?? ProcessInfo.processInfo.processName
  }

  /// Show the standalone menu window in front, creating it once from `content` on first open.
  public func show<Content: View>(@ViewBuilder content: () -> Content) {
    let win = window ?? makeWindow(content: content)
    window = win
    if win.isMiniaturized {
      win.deminiaturize(nil)
    }
    win.makeKeyAndOrderFront(nil)
    NSApplication.shared.activate(ignoringOtherApps: true)
  }

  /// Show the standalone menu window on an interactive Finder, Spotlight, or Dock launch,
  /// staying quiet in the menu bar when started by `launchd` as a LaunchAgent.
  public func showIfInteractiveLaunch<Content: View>(
    label: String? = Bundle.main.bundleIdentifier,
    @ViewBuilder content: () -> Content
  ) {
    if !LaunchContext.isLaunchAgent(label: label) {
      show(content: content)
    }
  }

  private func makeWindow<Content: View>(@ViewBuilder content: () -> Content) -> NSWindow {
    let win = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.defaultSize),
      styleMask: [.titled, .closable, .resizable, .miniaturizable],
      backing: .buffered,
      defer: false)
    win.title = title
    win.isReleasedWhenClosed = false
    win.contentMinSize = Self.minSize
    win.contentView = NSHostingView(
      rootView: content().environment(\.inStandaloneWindow, true))
    win.center()
    return win
  }
}
