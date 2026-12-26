// StatusModel helpers for manifest-declared TOML boolean switches (`toml_switches`),
// reading and atomically updating private 0600 TOML files via SecretFileStore.
//
// Excluded from coverage as a real-host seam; file I/O and state are tested in
// TomlSwitchesTests.
import DockCore
import Foundation

extension StatusModel {
  /// The manifest's declared TOML boolean switches, in declaration order; empty when undeclared.
  var tomlSwitchSpecs: [TomlSwitchSpec] { settings.tomlSwitches }

  /// Re-read each declared TOML switch's boolean value from disk.
  func refreshTomlSwitches() {
    guard !tomlSwitchSpecs.isEmpty else { return }
    var next: [String: Bool] = [:]
    for spec in tomlSwitchSpecs {
      next[spec.id] = SecretFileStore.readTomlBool(spec, home: tomlSwitchHome)
    }
    tomlSwitchValues = next
  }

  /// Write *value* for *spec* privately and refresh switch state; reports failures on both
  /// `tomlSwitchError` and `statusLine`.
  func setTomlSwitch(_ spec: TomlSwitchSpec, value: Bool) {
    do {
      try SecretFileStore.writeTomlBool(spec, value: value, home: tomlSwitchHome)
      tomlSwitchError = nil
      refreshTomlSwitches()
    } catch {
      Log.handoff.error(
        "Switch \(spec.id, privacy: .public) could not be saved: \(error.localizedDescription, privacy: .public)"
      )
      let message = "Could not update \(spec.label): \(error.localizedDescription)"
      tomlSwitchError = message
      statusLine = message
    }
  }
}
