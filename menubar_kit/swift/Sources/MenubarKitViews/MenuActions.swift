// What a tray's menu items do on the real host: open a page or file, quit, and ask before a
// switch-on or any other action that needs a yes.
//
// Excluded from coverage as a real-host seam: it only routes a file to the presenter or
// NSWorkspace, asks a question in an alert, or ends the app.
import AppKit
import Foundation
import MenubarKitCore

/// A tray's menu actions. Each item closes the menu before calling one of these.
@MainActor
public enum MenuActions {
  /// The button that goes ahead with a switch-on.
  public static let switchOnButton = ConfirmDialog.switchOnAction
  /// The button that drops it.
  public static let cancelButton = "Cancel"

  /// Presenter seam for local HTML status pages; tests may swap in a fake.
  public static var presenter: any PagePresenter = PageWindowController.shared

  /// External opener seam for non-HTML files; tests may swap in a fake.
  public static var externalOpener: ExternalOpener = LiveHostSeams.openExternal

  /// Open the file at `path`: local `.html`/`.htm` files open in the tray's in-app window
  /// via `presenter`; all other files open in their default macOS app.
  public static func open(_ path: String) {
    switch PageOpenRoute.classify(path: path) {
    case .inAppHTML:
      presenter.showPage(at: path)
    case .external:
      externalOpener(URL(fileURLWithPath: path))
    }
  }

  /// Quit; the launch agent leaves the app quit until the next login.
  public static func quit() {
    NSApp.terminate(nil)
  }

  /// Ask whether to switch the agent `name` on, `detail` saying what that starts. True on
  /// Switch on.
  public static func confirmSwitchOn(_ name: String, detail: String) -> Bool {
    confirm(.switchOn(name, detail: detail))
  }

  /// Ask `dialog`'s question. True only on its action button.
  public static func confirm(_ dialog: ConfirmDialog) -> Bool {
    let alert = alert(for: dialog)
    NSApp.activate(ignoringOtherApps: true)
    return alert.runModal() == .alertFirstButtonReturn
  }

  /// The alert asking `dialog`'s question: its action first, then Cancel, which Escape
  /// presses. A destructive action is drawn so and takes no Return key, so only a click or
  /// a deliberate Tab reaches it.
  static func alert(for dialog: ConfirmDialog) -> NSAlert {
    let alert = NSAlert()
    alert.messageText = dialog.title
    alert.informativeText = dialog.text
    let action = alert.addButton(withTitle: dialog.action)
    alert.addButton(withTitle: cancelButton)
    if dialog.destructive {
      action.hasDestructiveAction = true
      action.keyEquivalent = ""
    }
    return alert
  }
}
