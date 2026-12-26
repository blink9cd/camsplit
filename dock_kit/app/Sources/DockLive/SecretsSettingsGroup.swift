// The Settings window's Secrets section and its native SecureField entry sheet.
//
// Excluded from coverage as a real-host seam: a SwiftUI form over StatusModel's secret
// status and SecretFileStore. Validation and content rendering live in DockCore.
import DockCore
import SwiftUI

/// Lists each manifest-declared secret with its Configured/Missing status and buttons to
/// set/update (via a SecureField sheet) or clear it.
struct SecretsSettingsGroup: View {
  let model: StatusModel
  @State private var editing: SecretSpec?

  var body: some View {
    Section("Secrets") {
      ForEach(model.secretSpecs) { spec in
        let configured = model.secretStatus[spec.id] ?? false
        HStack(alignment: .center, spacing: 10) {
          VStack(alignment: .leading, spacing: 2) {
            Text(spec.label)
            if let help = spec.help {
              Text(help)
                .font(.caption)
                .foregroundStyle(.secondary)
            }
          }
          Spacer()
          Label(
            configured ? "Configured" : "Missing",
            systemImage: configured ? "checkmark.circle.fill" : "exclamationmark.circle"
          )
          .font(.caption)
          .foregroundStyle(configured ? .green : .secondary)
          Button(configured ? "Update\u{2026}" : "Set\u{2026}") {
            editing = spec
          }
          if configured {
            Button("Clear") {
              model.clearSecret(spec)
            }
          }
        }
      }
    }
    .onAppear {
      model.refreshSecretStatus()
      openFocusedSecret()
    }
    .onChange(of: model.secretFocus) { openFocusedSecret() }
    .sheet(item: $editing) { spec in
      SecretEntrySheet(spec: spec) { value in
        let error = model.saveSecret(spec, value: value)
        if error == nil { editing = nil }
        return error
      } onCancel: {
        editing = nil
      }
    }
  }

  /// When a global record's `open-secret` button asked to edit a declared secret, open its
  /// entry sheet and clear the request.
  private func openFocusedSecret() {
    guard let id = model.secretFocus,
      let spec = model.secretSpecs.first(where: { $0.id == id })
    else { return }
    model.secretFocus = nil
    editing = spec
  }
}

/// Native SwiftUI sheet with a SecureField for entering one secret value.
struct SecretEntrySheet: View {
  let spec: SecretSpec
  /// Attempts to save the entered value; returns an error message on failure, else nil.
  let onSave: (String) -> String?
  let onCancel: () -> Void

  @State private var value = ""
  @State private var errorMessage: String?

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Text(spec.label).font(.headline)
      if let help = spec.help {
        Text(help)
          .font(.callout)
          .foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
      SecureField("Enter secret value", text: $value)
        .textFieldStyle(.roundedBorder)
        .onSubmit(submit)
      if let errorMessage {
        Text(errorMessage)
          .font(.caption)
          .foregroundStyle(.red)
      }
      HStack {
        Spacer()
        Button("Cancel", role: .cancel) {
          value = ""
          onCancel()
        }
        .keyboardShortcut(.cancelAction)
        Button("Save", action: submit)
          .keyboardShortcut(.defaultAction)
      }
    }
    .padding(20)
    .frame(width: 420)
    .onDisappear { value = "" }
  }

  private func submit() {
    if let reason = SecretCodec.validateValue(value) {
      errorMessage = reason
      return
    }
    let entered = value
    value = ""
    errorMessage = onSave(entered)
  }
}
