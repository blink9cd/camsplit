// Native secret status and secure-sheet actions for `BridgeHandler`.
//
// Excluded from coverage as a real-host seam alongside `BridgeHandler.swift`; proven by
// `PageAppLiveTests`.
import Foundation
import PageAppCore

extension BridgeHandler {
  /// Check status of a declared secret via `lstat` only (never reading secret bytes).
  func secretStatus(id: String, secretID: String, to target: WindowRole) {
    guard let spec = settings.secrets.first(where: { $0.id == secretID }) else {
      return replyNative(id: id, "no secret named \(secretID)", to: target)
    }
    switch SecretStore.status(for: spec, home: secretsHome) {
    case .success(let status):
      receive(target, shapeNativeReply(id: id, reply: .secretStatus(status)))
    case .failure(let error):
      replyNative(id: id, error.description, to: target)
    }
  }

  /// Open the native secure sheet for `secretID`, supporting atomic write/remove, permission
  /// tightening (`O_NOFOLLOW` + `fchmod`), and safe leaf-symlink replacement, returning only
  /// `{id, configured, mode_ok}` to the page.
  func openSecretSheet(id: String, secretID: String, from role: WindowRole) {
    guard let spec = settings.secrets.first(where: { $0.id == secretID }) else {
      return replyNative(id: id, "no secret named \(secretID)", to: role)
    }
    let configured: Bool
    let modeOK: Bool
    let symlinked: Bool
    switch SecretStore.status(for: spec, home: secretsHome) {
    case .success(let status):
      configured = status.configured
      modeOK = status.modeOK
      symlinked = false
    case .failure(.symlinkRefused) where SecretStore.isLeafSymlink(for: spec, home: secretsHome):
      configured = false
      modeOK = false
      symlinked = true
    case .failure(let error):
      return replyNative(id: id, error.description, to: role)
    }
    let home = secretsHome
    let sheetState = SecretSheetState(
      configured: configured, modeOK: modeOK, symlinked: symlinked)
    panels.enterSecret(spec, state: sheetState, from: role) { [weak self] outcome in
      guard let self else { return }
      let result = Self.applySecretOutcome(
        outcome, spec: spec, home: home, symlinked: symlinked)
      switch result {
      case .success(let status):
        receive(role, shapeNativeReply(id: id, reply: .secretStatus(status)))
      case .failure(let error):
        replyNative(id: id, error.description, to: role)
      }
    }
  }

  /// Execute the user's chosen secret-sheet action against `SecretStore`.
  private static func applySecretOutcome(
    _ outcome: SecretSheetResult, spec: SecretSpec, home: URL, symlinked: Bool
  ) -> Result<SecretStatus, SecretError> {
    if symlinked {
      return switch outcome {
      case .save(let value): SecretStore.replaceSymlink(value: value, for: spec, home: home)
      case .removeSymlink: SecretStore.removeSymlink(for: spec, home: home)
      case .cancel, .fixPermissions, .remove:
        // Preserve `.symlinkRefused` on cancel so JS never sees a false non-symlinked status.
        .failure(.symlinkRefused("refusing symlink in secret target path"))
      }
    }
    return switch outcome {
    case .save(let value): SecretStore.write(value: value, for: spec, home: home)
    case .fixPermissions: SecretStore.fixPermissions(for: spec, home: home)
    case .removeSymlink: SecretStore.removeSymlink(for: spec, home: home)
    case .remove: SecretStore.remove(for: spec, home: home)
    case .cancel: SecretStore.status(for: spec, home: home)
    }
  }
}
