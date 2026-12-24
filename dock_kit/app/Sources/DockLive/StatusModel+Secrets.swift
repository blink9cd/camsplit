// StatusModel helpers for manifest-declared secrets: tracks configured/missing booleans
// only, never storing or logging any secret value.
//
// Excluded from coverage as a real-host seam; file I/O is tested in SecretFileStoreTests.
import DockCore
import Foundation

extension StatusModel {
  /// The manifest's declared secrets, in declaration order; empty when undeclared.
  var secretSpecs: [SecretSpec] { settings.secrets }

  /// Re-check each declared secret's configured/missing status on disk.
  func refreshSecretStatus() {
    guard !secretSpecs.isEmpty else { return }
    var next: [String: Bool] = [:]
    for spec in secretSpecs {
      next[spec.id] = SecretFileStore.isConfigured(spec)
    }
    secretStatus = next
  }

  /// Save *value* for *spec* privately; returns a safe error message on failure, else nil.
  func saveSecret(_ spec: SecretSpec, value: String) -> String? {
    do {
      try SecretFileStore.save(spec, value: value)
      refreshSecretStatus()
      return nil
    } catch {
      // Never log *value* — only the secret id and error description.
      Log.handoff.error(
        "Secret \(spec.id, privacy: .public) could not be saved: \(error.localizedDescription, privacy: .public)"
      )
      return error.localizedDescription
    }
  }

  /// Clear *spec* from disk and refresh status; reports failures on the status line.
  func clearSecret(_ spec: SecretSpec) {
    do {
      try SecretFileStore.clear(spec)
      refreshSecretStatus()
    } catch {
      Log.handoff.error(
        "Secret \(spec.id, privacy: .public) could not be cleared: \(error.localizedDescription, privacy: .public)"
      )
      statusLine = "Could not clear \(spec.label): \(error.localizedDescription)"
    }
  }
}
