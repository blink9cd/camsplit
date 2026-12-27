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
  /// User entered a value and clicked Save or Replace Symlink.
  case save(String)
  /// User clicked Fix Permissions to tighten an existing regular file to the declared mode.
  case fixPermissions
  /// User clicked Remove Symlink to unlink a symbolic link at the target leaf.
  case removeSymlink
  /// User clicked Remove to delete an existing secret.
  case remove
  /// User canceled without changes.
  case cancel
}

/// Current on-disk state of a secret passed when opening the native secret sheet.
public struct SecretSheetState: Equatable, Sendable {
  public let configured: Bool
  public let modeOK: Bool
  public let symlinked: Bool

  public init(configured: Bool, modeOK: Bool = true, symlinked: Bool = false) {
    self.configured = configured
    self.modeOK = modeOK
    self.symlinked = symlinked
  }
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
  /// Ask for a file matching `extensions` (or a folder when `directories` is true).
  func chooseFile(
    extensions: [String], directories: Bool, from role: WindowRole,
    done: @escaping @MainActor (String?) -> Void)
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
  /// Ask the person to manage a declared secret, including permission and leaf-symlink recovery.
  func enterSecret(
    _ spec: SecretSpec, state: SecretSheetState, from role: WindowRole,
    done: @escaping @MainActor (SecretSheetResult) -> Void)
}

extension NativePanels {
  /// Default forwarding for existing conformers that only implement file-only selection;
  /// `directories` is dropped because the narrower method cannot allow folder picking.
  public func chooseFile(
    extensions: [String], directories: Bool, from role: WindowRole,
    done: @escaping @MainActor (String?) -> Void
  ) {
    chooseFile(extensions: extensions, from: role, done: done)
  }

  /// Default forwarding for existing conformers that only implement basic secret entry.
  public func enterSecret(
    _ spec: SecretSpec, state: SecretSheetState, from role: WindowRole,
    done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    enterSecret(spec, configured: state.configured, from: role, done: done)
  }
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
    chooseFile(extensions: extensions, directories: false, from: role, done: done)
  }

  public func chooseFile(
    extensions: [String], directories: Bool, from role: WindowRole = .main,
    done: @escaping @MainActor (String?) -> Void
  ) {
    guard let types = Self.resolveContentTypes(extensions: extensions, directories: directories)
    else {
      done(nil)
      return
    }
    let panel = NSOpenPanel()
    panel.canChooseDirectories = directories
    panel.canChooseFiles = true
    panel.allowsMultipleSelection = false
    if !types.isEmpty { panel.allowedContentTypes = types }
    present(panel, for: role) { done($0 ? panel.url?.path : nil) }
  }

  /// Resolve `extensions` to `UTType`s for `NSOpenPanel`; returns `nil` (fail closed) when
  /// `extensions` is non-empty yet resolves to no `UTType`.
  static func resolveContentTypes(extensions: [String], directories: Bool) -> [UTType]? {
    var types = extensions.compactMap { UTType(filenameExtension: $0) }
    if !extensions.isEmpty, types.isEmpty { return nil }
    // On macOS, setting allowedContentTypes without .folder disables selecting directories.
    if directories, !types.isEmpty { types.append(.folder) }
    return types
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

  /// A native secure sheet (`NSSecureTextField`) for entering, updating, tightening, or
  /// removing a declared secret. The typed value stays in Swift and is cleared from the field
  /// as soon as the sheet completes; it never enters JavaScript or HTML.
  public func enterSecret(
    _ spec: SecretSpec, configured: Bool, from role: WindowRole = .main,
    done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    enterSecret(
      spec, state: SecretSheetState(configured: configured), from: role, done: done)
  }

  public func enterSecret(
    _ spec: SecretSpec, state: SecretSheetState,
    from role: WindowRole = .main, done: @escaping @MainActor (SecretSheetResult) -> Void
  ) {
    let alert = NSAlert()
    let modeText = String(format: "%04o", spec.mode)
    let needsRecovery = state.symlinked || (state.configured && !state.modeOK)
    alert.alertStyle = needsRecovery ? .warning : .informational
    alert.messageText = spec.label
    if state.symlinked {
      alert.informativeText =
        "A symbolic link exists at \(spec.target). Remove it or save a new value to replace it "
        + "atomically (mode \(modeText))."
    } else if state.configured && !state.modeOK {
      alert.informativeText =
        "The file at \(spec.target) has loose permissions. Fix permissions to mode \(modeText) or save a new value."
    } else {
      let defaultHelp = "Stored at \(spec.target) (mode \(modeText))."
      alert.informativeText = spec.help.isEmpty ? defaultHelp : spec.help
    }
    let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
    field.placeholderString =
      state.symlinked
      ? "Paste new value to replace link…"
      : (state.configured ? "Paste new value to replace…" : "Paste or type secret…")
    alert.accessoryView = field
    let buttons = Self.secretButtons(state: state, modeText: modeText)
    var cancelButton: NSButton?
    for specButton in buttons {
      let button = alert.addButton(withTitle: specButton.title)
      button.keyEquivalent = specButton.key
      if state.symlinked, specButton.result == .cancel {
        cancelButton = button
      }
    }
    let keys = cancelButton.map { CancelKeys(sheet: alert.window, cancel: $0) }
    let finish = { (response: NSApplication.ModalResponse) in
      keys?.remove()
      let entered = field.stringValue
      field.stringValue = ""
      let index = response.rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
      let chosen = buttons.indices.contains(index) ? buttons[index].result : .cancel
      done(chosen == .save("") ? .save(entered) : chosen)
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

  /// One button in the native secret sheet.
  private struct SecretSheetButton {
    let title: String
    let key: String
    let result: SecretSheetResult
  }

  /// Ordered buttons for the secret sheet.
  private static func secretButtons(
    state: SecretSheetState, modeText: String
  ) -> [SecretSheetButton] {
    if state.symlinked {
      return [
        SecretSheetButton(title: "Cancel", key: "\r", result: .cancel),
        SecretSheetButton(title: "Remove Symlink", key: "", result: .removeSymlink),
        SecretSheetButton(title: "Replace Symlink", key: "", result: .save("")),
      ]
    }
    var buttons: [SecretSheetButton] = [
      SecretSheetButton(title: "Save", key: "\r", result: .save("")),
      SecretSheetButton(title: "Cancel", key: "\u{1b}", result: .cancel),
    ]
    if state.configured && !state.modeOK {
      buttons.append(
        SecretSheetButton(title: "Fix Permissions (\(modeText))", key: "", result: .fixPermissions))
    }
    if state.configured {
      buttons.append(SecretSheetButton(title: "Remove", key: "", result: .remove))
    }
    return buttons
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
