// Closing the menu when one of its items is chosen, as a menu does, and fitting its
// window to its content's height.
//
// Excluded from coverage as a real-host seam: AppKit windows only. A window-style menu-bar
// extra stays open when an item acts without another app taking the focus (a refresh runs a
// command and opens nothing), and an item that hands off to another app closes it only
// because the menu loses focus. So every item closes the menu itself, first. The same extra
// grows to fit its content but never shrinks, so the menu fits its window itself too; the
// one sum in that, the top-anchored frame, is checked by MenubarKitViewsSmokeTests. A menu
// taller than its screen scrolls, since the window would run off the bottom.
import AppKit
import MenubarKitCore
import SwiftUI

/// The environment key behind `closeMenu`.
private struct CloseMenuKey: EnvironmentKey {
  static let defaultValue: @MainActor @Sendable () -> Void = {}
}

/// The environment key behind `inStandaloneWindow`.
private struct InStandaloneWindowKey: EnvironmentKey {
  static let defaultValue = false
}

extension EnvironmentValues {
  /// Close the menu the view is drawn in. `menuBarWindow()` sets it; until then it does
  /// nothing, and a `MenuItem` that closes the menu leaves a window-style extra open.
  public var closeMenu: @MainActor @Sendable () -> Void {
    get { self[CloseMenuKey.self] }
    set { self[CloseMenuKey.self] = newValue }
  }

  /// True while the menu is hosted inside a standalone `NSWindow` (or SwiftUI `Window` scene)
  /// rather than a `MenuBarExtra` popover. When true, `menuBarWindow()` renders a scrollable
  /// layout without top-anchored frame fitting or overriding `closeMenu`.
  public var inStandaloneWindow: Bool {
    get { self[InStandaloneWindowKey.self] }
    set { self[InStandaloneWindowKey.self] = newValue }
  }
}

extension View {
  /// Make this view the content of a window-style menu-bar extra's window. Every app MUST
  /// apply it once, to the outermost view of the menu, as in
  /// `MenuBarExtra { MenuContent().menuBarWindow() } label: { ... }`: without it
  /// no `MenuItem` closes the menu.
  ///
  /// It gives the content `width` points and its own height (the window is fitted to it,
  /// keeping the top edge, so a menu that gets shorter does not leave blank space), up to
  /// the height of the screen the menu is on, past which it scrolls. It tells the sections
  /// how many rows that screen has room for (`menuFit`), and sets
  /// `closeMenu` to close this menu's own window.
  public func menuBarWindow(width: CGFloat) -> some View {
    modifier(MenuBarWindow(width: width))
  }

  /// `menuBarWindow(width:)` at every tray's width, `MenuStack.width`.
  public func menuBarWindow() -> some View {
    menuBarWindow(width: MenuStack.width)
  }
}

/// The modifier behind `menuBarWindow(width:)`.
struct MenuBarWindow: ViewModifier {
  /// Names the content's top, which each opening scrolls back to.
  private static let top = "top"

  let width: CGFloat
  @Environment(\.inStandaloneWindow) private var inStandaloneWindow
  /// The menu's own window, which every item closes before it acts.
  @State private var window = MenuWindowRef()
  /// The content's last measured height, in points; 0 until measured.
  @State private var contentHeight: CGFloat = 0
  /// How the menu fits the screen it is on.
  @State private var fit = MenuFit.unknown

  func body(content: Content) -> some View {
    if inStandaloneWindow {
      ScrollView(.vertical) {
        content
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(12)
      }
    } else {
      ScrollViewReader { scroller in
        ScrollView(.vertical) {
          content
            // Its own height whatever the window offers, so the measure is the content's.
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .top)
            .onGeometryChange(for: CGFloat.self) { proxy in
              proxy.size.height
            } action: { height in
              contentHeight = height
            }
            .id(Self.top)
        }
        .scrollBounceBehavior(.basedOnSize)
        // No track beside a menu that fits, even where the system always shows scroll bars.
        .scrollIndicators(fit.scrolls(content: contentHeight) ? .automatic : .never)
        .onAppear { scroller.scrollTo(Self.top, anchor: .top) }
      }
      .frame(width: width, height: contentHeight > 0 ? menuHeight : nil, alignment: .top)
      .onChange(of: menuHeight, initial: true) { window.fit(height: menuHeight) }
      .background(MenuWindowReader(ref: window) { fit = MenuFit(screenHeight: $0) })
      .environment(\.menuFit, fit)
      .environment(\.closeMenu, { [window] in window.close() })
    }
  }

  /// The content's height, cut to the screen's.
  private var menuHeight: CGFloat { fit.menuHeight(content: contentHeight) }
}

/// The menu's own window, found from inside it, so an item closes that window and never
/// whichever window happens to be key, and the window follows the content's height.
@MainActor
final class MenuWindowRef {
  /// The window the menu is drawn in, once the menu is on screen. Fitted to the last
  /// measured height as soon as it is known, since the height can be measured first.
  weak var window: NSWindow? {
    didSet { applyFit() }
  }
  /// The menu's last height, in points; 0 until measured.
  private var menuHeight: CGFloat = 0

  /// Close the menu's window, when there is one.
  func close() {
    window?.close()
  }

  /// Size the menu's window to a menu `height` points tall, keeping its top edge. A
  /// window-style menu-bar extra grows to fit its content but never shrinks on its own, so a
  /// section that gets shorter would otherwise leave blank space at the bottom.
  func fit(height: CGFloat) {
    menuHeight = height
    applyFit()
  }

  /// Set the window's frame for the last measured height, when both are known and the frame
  /// differs.
  private func applyFit() {
    guard let window, menuHeight > 0 else { return }
    let content = window.contentRect(forFrameRect: window.frame)
    let size = NSSize(width: content.width, height: menuHeight)
    let wanted = window.frameRect(forContentRect: NSRect(origin: content.origin, size: size))
    let fitted = Self.topAnchored(window.frame, height: wanted.height)
    guard fitted != window.frame else { return }
    window.setFrame(fitted, display: true)
  }

  /// `frame` with its height set to `height` and its top edge kept, so the menu hangs from
  /// the menu bar while it grows or shrinks.
  nonisolated static func topAnchored(_ frame: CGRect, height: CGFloat) -> CGRect {
    CGRect(x: frame.minX, y: frame.maxY - height, width: frame.width, height: height)
  }
}

/// A zero-size view that hands its window to `ref` when it joins one, and that window's
/// screen's usable height to `onScreen` when it joins one, is shown, or moves to another
/// screen, and when the screens change.
struct MenuWindowReader: NSViewRepresentable {
  let ref: MenuWindowRef
  let onScreen: @MainActor (CGFloat) -> Void

  /// The points a menu has on a screen with these frames: from the menu bar's bottom, where
  /// it hangs, to the bottom of `visible`. A menu bar that hides itself leaves its room in
  /// `visible`, yet is there while a menu is open.
  static func usableHeight(visible: CGRect, frame: CGRect, menuBar: CGFloat) -> CGFloat {
    min(visible.maxY, frame.maxY - menuBar) - visible.minY
  }

  /// The menu bar's height on `screen`: as tall as the camera housing where there is one.
  static func menuBar(of screen: NSScreen) -> CGFloat {
    max(NSStatusBar.system.thickness, screen.safeAreaInsets.top)
  }

  func makeNSView(context: Context) -> ReaderView {
    ReaderView(ref: ref, onScreen: onScreen)
  }

  func updateNSView(_ view: ReaderView, context: Context) {
    view.ref = ref
    view.onScreen = onScreen
    ref.window = view.window ?? ref.window
  }

  /// The backing view: records its window each time it moves into one.
  final class ReaderView: NSView {
    /// Where the window is recorded.
    var ref: MenuWindowRef
    /// Told the screen's usable height each time it changes.
    var onScreen: @MainActor (CGFloat) -> Void
    /// What says the window was shown or moved to another screen.
    private static let windowChanges = [
      NSWindow.didChangeScreenNotification, NSWindow.didBecomeKeyNotification,
    ]
    /// What says a screen was added, removed, or resized.
    private static let screensChanged = NSApplication.didChangeScreenParametersNotification
    /// The height last told.
    private var told: CGFloat?

    /// A reader recording into `ref` and telling `onScreen`.
    init(ref: MenuWindowRef, onScreen: @escaping @MainActor (CGFloat) -> Void) {
      self.ref = ref
      self.onScreen = onScreen
      super.init(frame: .zero)
    }

    @available(*, unavailable, message: "made in code only")
    required init?(coder: NSCoder) { nil }

    override func viewDidMoveToWindow() {
      super.viewDidMoveToWindow()
      // The last window's, if it had one.
      for name in Self.windowChanges + [Self.screensChanged] {
        NotificationCenter.default.removeObserver(self, name: name, object: nil)
      }
      guard let window else { return }
      ref.window = window
      for name in Self.windowChanges { watch(name, of: window) }
      watch(Self.screensChanged, of: nil)
      readScreen()
    }

    private func watch(_ name: Notification.Name, of object: Any?) {
      NotificationCenter.default.addObserver(
        self, selector: #selector(readScreen), name: name, object: object)
    }

    /// Tell `onScreen` the usable height of the window's screen, or of the main one while the
    /// window is on none, when it is not the height last told. Told on the next turn of the
    /// main queue, since a view can join its window while SwiftUI is still drawing.
    @objc private func readScreen() {
      guard let screen = window?.screen ?? NSScreen.main else { return }
      let height = MenuWindowReader.usableHeight(
        visible: screen.visibleFrame, frame: screen.frame,
        menuBar: MenuWindowReader.menuBar(of: screen))
      guard height != told else { return }
      told = height
      DispatchQueue.main.async { [onScreen] in onScreen(height) }
    }
  }
}
