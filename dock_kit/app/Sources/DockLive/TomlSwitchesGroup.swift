// The Settings window's TOML boolean switch sections, one Section per declared group.
//
// Excluded from coverage as a real-host seam: SwiftUI Toggle controls over StatusModel's
// `tomlSwitchValues` and SecretFileStore. TOML parsing and rendering live in DockCore.
import DockCore
import SwiftUI

/// Renders each unique `spec.group` of manifest-declared `toml_switches` as a native
/// Settings `Section` with one `Toggle` per switch and optional help text.
struct TomlSwitchesGroup: View {
  let model: StatusModel

  /// One group heading and its switches, in first-seen declaration order.
  private struct SwitchGroup: Identifiable {
    let title: String
    let specs: [TomlSwitchSpec]
    var id: String { title }
  }

  var body: some View {
    let groups = groupedSpecs()
    ForEach(groups) { group in
      Section(group.title) {
        ForEach(group.specs) { spec in
          VStack(alignment: .leading, spacing: 2) {
            Toggle(spec.label, isOn: binding(for: spec))
            if !spec.help.isEmpty {
              Text(spec.help)
                .font(.caption)
                .foregroundStyle(.secondary)
            }
          }
          .help(spec.help)
        }
        if group.title == groups.last?.title, let error = model.tomlSwitchError {
          Text(error)
            .font(.caption)
            .foregroundStyle(.red)
        }
      }
    }
    .onAppear { model.refreshTomlSwitches() }
  }

  /// Group `model.tomlSwitchSpecs` by `group` preserving first-seen order.
  private func groupedSpecs() -> [SwitchGroup] {
    var order: [String] = []
    var byGroup: [String: [TomlSwitchSpec]] = [:]
    for spec in model.tomlSwitchSpecs {
      if byGroup[spec.group] == nil { order.append(spec.group) }
      byGroup[spec.group, default: []].append(spec)
    }
    return order.map { SwitchGroup(title: $0, specs: byGroup[$0] ?? []) }
  }

  /// Bind a toggle to *spec*'s stored boolean value, writing changes atomically on toggle.
  private func binding(for spec: TomlSwitchSpec) -> Binding<Bool> {
    Binding(
      get: { model.tomlSwitchValues[spec.id] ?? spec.defaultValue },
      set: { newValue in model.setTomlSwitch(spec, value: newValue) }
    )
  }
}
