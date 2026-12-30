// The tool's own settings: the values the manifest's `settings` declare, kept in
// `tool-settings.json` in the state folder, which the kit's drainer reads before each
// job.
//
// Excluded from coverage as a real-host seam: it reads and writes `tool-settings.json` and
// asks the file system whether a folder exists. What each field's text means, why a value
// is refused, what a change or a Reset leaves, and the main window's notice are DockCore's
// (`SettingForm`, `SettingCheck`, `ToolSettingsFile`, `SettingNotice`), tested there.
import AppKit
import DockCore
import Foundation

extension StatusModel {
  /// The declared tool settings, in manifest order; empty for an app declaring none.
  var toolSpecs: [SettingSpec] { settings.toolSettings }

  /// The status bar's text, falling back to the unreadable tool-settings notice whenever
  /// `toolSettingsUnreadable` is true so `Reset Settings…` stays reachable even after
  /// selecting a run row clears `statusLine`.
  var statusBarText: String? {
    statusProblem
      ?? statusLine
      ?? (toolSettingsUnreadable ? ToolSettingsFile.unreadableMessage : nil)
  }

  /// Read the tool settings file from *document*'s state folder, once, when the manifest
  /// declares any setting. An app declaring none never reads or writes the file. An
  /// unreadable file leaves `toolValues` nil so the Settings window stays disabled and
  /// never silently wipes a corrupt file.
  func loadToolSettings(_ document: StatusDocument) {
    guard toolValues == nil, !toolSpecs.isEmpty else { return }
    switch ToolSettingsStore.load(path: Self.toolSettingsPath(document.stateDir)) {
    case .loaded(let values):
      toolValues = values
      toolSettingsUnreadable = false
    case .unreadable:
      guard !toolSettingsUnreadable else { return }
      toolSettingsUnreadable = true
      Log.handoff.error("The tool settings file could not be read")
      statusLine = ToolSettingsFile.unreadableMessage
    }
  }

  /// Ask once on the main window before moving unreadable `tool-settings.json` aside.
  func askResetToolSettings() {
    sheet = PendingSheet(
      text: "Reset tool settings? The unreadable \(ToolSettingsFile.fileName) will be moved "
        + "aside as a backup and replaced with empty defaults.",
      title: "Reset Settings",
      answer: .resetToolSettings)
  }

  /// Move unreadable `tool-settings.json` aside and reload empty defaults so Settings unlocks.
  func resetToolSettings() {
    guard let status else { return }
    do {
      let backup = try ToolSettingsStore.moveAsideAndReset(
        path: Self.toolSettingsPath(status.stateDir), declared: toolSpecs)
      toolSettingsUnreadable = false
      toolValues = [:]
      statusLine =
        backup.map {
          "Tool settings reset. Backup saved as \(($0 as NSString).lastPathComponent)."
        } ?? "Tool settings reset."
    } catch {
      Log.handoff.error(
        "The tool settings could not be reset: \(error.localizedDescription, privacy: .private)")
      statusLine = "The tool settings could not be reset: \(error.localizedDescription)"
    }
  }

  /// The main window's notice while a declared setting's stored value fails the form's
  /// check (``SettingNotice``); nil for an app declaring none, and before the values are
  /// read.
  var settingNotice: SettingNotice? {
    guard let toolValues else { return nil }
    return SettingNotice.make(
      toolSpecs, values: toolValues, folderExists: Self.folderExists, fileExists: Self.fileExists)
  }

  /// Open the Settings window at the unreadable tool-settings banner, or queue opening it
  /// once the main window appears, keeping the unreadable message on the status line.
  func openSettingsForUnreadableToolSettings() {
    statusLine = ToolSettingsFile.unreadableMessage
    guard let openSettings else {
      Log.window.notice("The Settings window waits for the main window to appear")
      settingsOpenPending = true
      return
    }
    openSettings()
    NSApp.activate()
  }

  /// Open the Settings window at the field of the setting *notice* names, and bring it
  /// forward. Before any window has appeared there is no way to open it yet: the request
  /// waits (``settingsOpenPending``) for the window's first appearance, and the status
  /// line says the notice meanwhile, so the drop is answered at once.
  func openSettingsWindow(at notice: SettingNotice) {
    settingsFocus = notice.key
    guard let openSettings else {
      Log.window.notice("The Settings window waits for the main window to appear")
      settingsOpenPending = true
      statusLine = notice.text
      return
    }
    openSettings()
    NSApp.activate()
  }

  /// Open the Settings window a held drop asked for before any window had appeared; the
  /// window calls this once it has handed over its way to open Settings.
  func openPendingSettings() {
    guard settingsOpenPending, let openSettings else { return }
    settingsOpenPending = false
    openSettings()
    NSApp.activate()
  }

  /// Why *text*, typed into *spec*'s field, is not saved, or nil: the kit's check, and for a
  /// folder or file whether it exists here.
  func toolReason(_ spec: SettingSpec, text: String) -> String? {
    SettingForm.reason(
      spec, text: text, folderExists: Self.folderExists, fileExists: Self.fileExists)
  }

  /// Keep *value* as *key*'s value, or blank it when it is none, and write the file. The
  /// form calls this only with a value its check passed, so the file keeps the last good
  /// value while a refused one shows its reason.
  func setToolValue(_ key: String, _ value: SettingValue?) {
    guard let toolValues else { return }
    saveToolValues(SettingForm.changed(toolValues, key: key, to: value, declared: toolSpecs))
  }

  /// Blank every value of the group *group*, its Reset button, and write the file.
  func resetToolGroup(_ group: [SettingSpec]) {
    guard let toolValues else { return }
    saveToolValues(SettingForm.reset(toolValues, group: group, declared: toolSpecs))
  }

  /// Keep *next* and write it, unless it changes nothing. A failed write leaves the values
  /// shown and names the failure on the status line, as the preferences file's does.
  private func saveToolValues(_ next: [String: SettingValue]) {
    guard let status, next != toolValues else { return }
    toolValues = next
    do {
      try ToolSettingsStore.write(
        next, declared: toolSpecs, to: Self.toolSettingsPath(status.stateDir))
    } catch {
      Log.handoff.error(
        "The tool settings could not be written: \(error.localizedDescription, privacy: .private)")
      statusLine = "The tool settings could not be written: \(error.localizedDescription)"
    }
  }

  /// The tool settings file's path in the state folder *stateDir*.
  private static func toolSettingsPath(_ stateDir: String) -> String {
    ToolSettingsFile.path(stateDir: URL(filePath: stateDir, directoryHint: .isDirectory))
      .path(percentEncoded: false)
  }

  /// Whether a folder, or a link to one, stands at *path*.
  private static func folderExists(_ path: String) -> Bool {
    var isFolder: ObjCBool = false
    return FileManager.default.fileExists(atPath: path, isDirectory: &isFolder)
      && isFolder.boolValue
  }

  /// Whether a regular file, or a link to one, stands at *path*.
  nonisolated static func fileExists(_ path: String) -> Bool {
    var info = stat()
    return stat(path, &info) == 0 && info.st_mode & S_IFMT == S_IFREG
  }
}
