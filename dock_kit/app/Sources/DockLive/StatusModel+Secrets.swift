// StatusModel helpers for manifest-declared secrets: tracks configured/missing booleans
// only, never storing or logging any secret value.
//
// Excluded from coverage as a real-host seam; file I/O is tested in SecretFileStoreTests.
import DockCore
import Foundation

extension StatusModel {
  /// The manifest's declared secrets, in declaration order; empty when undeclared.
  var secretSpecs: [SecretSpec] { settings.secrets }

  /// Re-check each declared secret's configured/missing status off the main actor.
  @discardableResult
  func refreshSecretStatus() -> Task<Void, Never>? {
    guard !secretSpecs.isEmpty else { return nil }
    secretRefreshGeneration += 1
    let generation = secretRefreshGeneration
    let specs = secretSpecs
    let home = secretHome
    return Task { [weak self] in
      let next = await Task.detached {
        var status: [String: Bool] = [:]
        for spec in specs {
          status[spec.id] = SecretFileStore.isConfigured(spec, home: home)
        }
        return status
      }.value
      guard let self, self.secretRefreshGeneration == generation else { return }
      self.secretStatus = next
      self.secretStatusLoaded = true
    }
  }

  /// Save *value* for *spec* privately; returns a safe error message on failure, else nil.
  func saveSecret(_ spec: SecretSpec, value: String) -> String? {
    do {
      try SecretFileStore.save(spec, value: value, home: secretHome)
      secretRefreshGeneration += 1
      secretStatus[spec.id] = true
      secretStatusLoaded = true
      refreshSecretStatus()
      return nil
    } catch {
      // Never log *value* — only the secret id and error description.
      Log.handoff.error(
        "Secret \(spec.id, privacy: .public) could not be saved: \(error.localizedDescription, privacy: .private)"
      )
      return error.localizedDescription
    }
  }

  /// Clear *spec* from disk and refresh status; reports failures on the status line.
  func clearSecret(_ spec: SecretSpec) {
    do {
      try SecretFileStore.clear(spec, home: secretHome)
      secretRefreshGeneration += 1
      secretStatus[spec.id] = false
      secretStatusLoaded = true
      refreshSecretStatus()
    } catch {
      Log.handoff.error(
        "Secret \(spec.id, privacy: .public) could not be cleared: \(error.localizedDescription, privacy: .private)"
      )
      statusLine = "Could not clear \(spec.label): \(error.localizedDescription)"
    }
  }
}
