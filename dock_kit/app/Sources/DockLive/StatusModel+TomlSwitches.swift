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

  /// Re-read each declared TOML switch's boolean value off the main actor.
  @discardableResult
  func refreshTomlSwitches() -> Task<Void, Never>? {
    guard !tomlSwitchSpecs.isEmpty else { return nil }
    tomlSwitchRefreshGeneration += 1
    let generation = tomlSwitchRefreshGeneration
    let specs = tomlSwitchSpecs
    let home = tomlSwitchHome
    return Task { [weak self] in
      let next = await Task.detached {
        var values: [String: Bool] = [:]
        for spec in specs {
          values[spec.id] = SecretFileStore.readTomlBool(spec, home: home)
        }
        return values
      }.value
      guard let self, self.tomlSwitchRefreshGeneration == generation else { return }
      self.tomlSwitchValues = next
      self.tomlSwitchLoaded = true
    }
  }

  /// Write *value* for *spec* privately and refresh switch state; reports failures on both
  /// `tomlSwitchError` and `statusLine`.
  func setTomlSwitch(_ spec: TomlSwitchSpec, value: Bool) {
    do {
      try SecretFileStore.writeTomlBool(spec, value: value, home: tomlSwitchHome)
      tomlSwitchError = nil
      tomlSwitchRefreshGeneration += 1
      tomlSwitchValues[spec.id] = value
      tomlSwitchLoaded = true
      refreshTomlSwitches()
    } catch {
      Log.handoff.error(
        "Switch \(spec.id, privacy: .public) could not be saved: \(error.localizedDescription, privacy: .private)"
      )
      let message = "Could not update \(spec.label): \(error.localizedDescription)"
      tomlSwitchError = message
      statusLine = message
    }
  }
}
