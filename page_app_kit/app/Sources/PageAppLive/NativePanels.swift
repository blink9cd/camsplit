// The open and save panels, the confirm sheet, and Finder's reveal, behind a seam the tests
// replace.
//
// Excluded from coverage as a real-host seam: AppKit's panels need a person to answer them.
// What the bridge does with each answer is proven by PageAppLiveTests over fake panels, and
// the confirm sheet's buttons and keys by ConfirmSheetTests through `alertShown`.
import AppKit
import PageAppCore
import UniformTypeIdentifiers

/// Outcome of the native secure secret entry sheet.
public enum SecretSheetResult: Equatable, Sendable {
  /// User entered a value and clicked Save.
  case save(String)
  /// User clicked Remove to delete an existing secret.
  case remove
  /// User canceled without changes.
  case cancel
}

/// The panels the native actions show. Each answers once, on the main actor, with the chosen
/// path or nil when the panel was dismissed.
@MainActor
public protocol NativePanels: AnyObject {
  /// Ask for a folder, anchored to `role`'s window.
  func chooseFolder(from role: WindowRole, done: @escaping @MainActor (String?) -> Void)
  /// Ask for a file with one of `extensions` (any file when empty), anchored to `role`'s window.
  func chooseFile(
    extensions: [String], from role: WindowRole, done: @escaping @MainActor (String?) -> Void)
  /// Ask where to save a file, offering `suggestedName`, anchored to `role`'s window.
  func chooseDestination(
    suggestedName: String, from role: WindowRole, done: @escaping @MainActor (String?) -> Void)
  /// Show `path` selected in Finder.
  func reveal(_ path: String)
  /// Ask the person to confirm `request` on `role`'s window; true only when they chose its
  /// confirm button.
  func confirm(
    _ request: ConfirmRequest, from role: WindowRole, done: @escaping @MainActor (Bool) -> Void)
  /// Open `url` with its default application; returns whether launch succeeded.
  func openFile(at url: URL) -> Bool
  /// Ask the person to enter, update, or remove a declared secret on `role`'s window.
  func enterSecret(
    _ spec: SecretSpec, configured: Bool, from role: WindowRole,
    done: @escaping @MainActor (SecretSheetResult) -> Void)
}

/// The real panels, each a sheet on the requesting window when it is open, else a free panel.
@MainActor
public final class AppKitPanels: NativePanels {
  /// The window a panel attaches to for a given role, read when the panel opens.
  private let windowFor: (WindowRole) -> NSWindow?
  /// A test hook: handed each confirm alert once it is shown, so a test can read its
  /// buttons and press keys on its sheet. The app leaves it nil.
  var alertShown: (@MainActor (NSAlert) -> Void)?

  /// Panels attached to whatever `windowFor` returns for the requesting window role.
  public init(windowFor: @escaping (WindowRole) -> NSWindow?) {
    self.windowFor = windowFor
  }

  /// Panels attached to whatever `window` returns, for any window role.
  public convenience init(window: @escaping () -> NSWindow?) {
    self.init(windowFor: { _ in window() })
  }

  public func chooseFolder(
    from role: WindowRole = .main, done: @escaping @MainActor (String?) -> Void
  ) {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.canCreateDirectories = true
    panel.allowsMultipleSelection = false
    present(panel, for: role) { done($0 ? panel.url?.path : nil) }
  }

  public func chooseFile(
    extensions: [String], from role: WindowRole = .main,
    done: @escaping @MainActor (String?) -> Void
  ) {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = false
    panel.canChooseFiles = true
    panel.allowsMultipleSelection = false
    // An extension the system has no type for is skipped rather than failing the panel.
    let types = extensions.compactMap { UTType(filenameExtension: $0) }
    if !types.isEmpty { panel.allowedContentTypes = types }
    present(panel, for: role) { done($0 ? panel.url?.path : nil) }
  }

  public func chooseDestination(
    suggestedName: String, from role: WindowRole = .main,
    done: @escaping @MainActor (String?) -> Void
  ) {
    let panel = NSSavePanel()
    panel.nameFieldStringValue = suggestedName
    panel.canCreateDirectories = true
    present(panel, for: role) { done($0 ? panel.url?.path : nil) }
  }

  public func reveal(_ path: String) {
    NSWorkspace.shared.activateFileViewerSelecting([URL(filePath: path)])
  }

  public func openFile(at url: URL) -> Bool {
    NSWorkspace.shared.open(url)
  }

  /// A native secure sheet (`NSSecureTextField`) for entering, updating, or removing a declared
  /// secret. The typed value stays in Swift and is cleared from the field as soon as the sheet
  /// completes; it never enters JavaScript or HTML.
  public func enterSecret(
    _ spec: SecretSpec, configured: Bool, from role: WindowRole = .main,
    done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    let alert = NSAlert()
    alert.alertStyle = .informational
    alert.messageText = spec.label
    let defaultHelp = "Stored at \(spec.target) (mode \(String(format: "%04o", spec.mode)))."
    alert.informativeText = spec.help.isEmpty ? defaultHelp : spec.help
    let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
    field.placeholderString = configured ? "Paste new value to replace…" : "Paste or type secret…"
    alert.accessoryView = field
    alert.addButton(withTitle: "Save").keyEquivalent = "\r"
    alert.addButton(withTitle: "Cancel").keyEquivalent = "\u{1b}"
    if configured {
      alert.addButton(withTitle: "Remove").keyEquivalent = ""
    }
    let finish = { (response: NSApplication.ModalResponse) in
      let entered = field.stringValue
      field.stringValue = ""
      switch response {
      case .alertFirstButtonReturn:
        done(.save(entered))
      case .alertThirdButtonReturn where configured:
        done(.remove)
      default:
        done(.cancel)
      }
    }
    if let window = windowFor(role) {
      alert.window.initialFirstResponder = field
      alert.beginSheetModal(for: window, completionHandler: finish)
      alertShown?(alert)
    } else {
      alert.window.initialFirstResponder = field
      finish(alert.runModal())
    }
  }

  /// A warning sheet whose Cancel is the default button: Return, keypad Enter, and Escape
  /// all answer it, and the confirm button has no key equivalent, so only a click confirms
  /// and a person typing ahead cannot confirm by accident.
  ///
  /// The keys are caught by a local event monitor that lives while the sheet does, not left
  /// to NSAlert: once shown, an alert moves Return to the window's default button cell, which
  /// drops Cancel's own Escape binding, so no one key setting gives both keys.
  public func confirm(
    _ request: ConfirmRequest, from role: WindowRole = .main,
    done: @escaping @MainActor (Bool) -> Void
  ) {
    let alert = NSAlert()
    alert.alertStyle = .warning
    alert.messageText = request.title
    alert.informativeText = request.message
    // Return on the first button makes it the default (drawn as such) when the alert lays out.
    let cancel = alert.addButton(withTitle: "Cancel")
    cancel.keyEquivalent = "\r"
    alert.addButton(withTitle: request.confirm).keyEquivalent = ""
    let keys = CancelKeys(sheet: alert.window, cancel: cancel)
    let answer = { (response: NSApplication.ModalResponse) in
      keys.remove()
      done(response == .alertSecondButtonReturn)
    }
    if let window = windowFor(role) {
      alert.beginSheetModal(for: window, completionHandler: answer)
      alertShown?(alert)
    } else {
      // No window to hold a sheet: the alert stands alone, its keys the same.
      answer(alert.runModal())
    }
  }

  /// Show `panel` as a sheet on `role`'s window, or on its own when there is none, and report
  /// whether it was confirmed.
  private func present(
    _ panel: NSSavePanel, for role: WindowRole, done: @escaping @MainActor (Bool) -> Void
  ) {
    if let window = windowFor(role) {
      panel.beginSheetModal(for: window) { done($0 == .OK) }
    } else {
      panel.begin { done($0 == .OK) }
    }
  }
}

/// The local key monitor behind the confirm sheet's Cancel keys: while installed, a key
/// that ``confirmSheetCancels(keyCode:modified:)`` names, pressed in `sheet`, clicks Cancel
/// and goes no further.
@MainActor
private final class CancelKeys {
  private var monitor: Any?

  /// Watch `sheet`'s key presses on behalf of its `cancel` button.
  init(sheet: NSWindow, cancel: NSButton) {
    monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) {
      [weak sheet, weak cancel] event in
      let modified = !event.modifierFlags.isDisjoint(with: [.command, .option, .control, .shift])
      let cancels = confirmSheetCancels(keyCode: event.keyCode, modified: modified)
      let inSheet = event.windowNumber
      // Local monitors run on the main thread, inside the app's own event dispatch.
      let handled = MainActor.assumeIsolated { () -> Bool in
        guard cancels, let sheet, let cancel, inSheet == sheet.windowNumber else { return false }
        cancel.performClick(nil)
        return true
      }
      return handled ? nil : event
    }
  }

  /// Stop watching; the sheet has been answered.
  func remove() {
    if let monitor { NSEvent.removeMonitor(monitor) }
    monitor = nil
  }
}
