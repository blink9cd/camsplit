// The Settings window: whether checked runs leave the Done list by
// themselves, and after how many days; below them, the tool's own settings, one section per
// group the manifest declares (`ToolSettingsGroup`).
//
// Excluded from coverage as a real-host seam: a SwiftUI form over the model's choices. What
// the choices hold, their defaults, and their bounds are DockCore's (`AppPreferences`,
// `SettingForm`).
import DockCore
import SwiftUI

/// The switch and the number of days, each committed change written to
/// `app-settings.json` at once, and the age-out run again under it. The controls are
/// disabled until the first status read has loaded the file, since only then is the state
/// folder known.
///
/// The days field edits its own text and commits it only on Return, when it loses focus,
/// or when the window closes (``AppPreferences/days(fromText:)``): bound to the model per
/// keystroke, typing 30 would pass through 3 and age out every run older than three days.
/// Each stepper click is a committed value of its own.
struct SettingsView: View {
  let model: StatusModel
  /// The days field's text while it is edited; the model's days otherwise.
  @State private var daysText = ""
  @State private var confirmingReset = false
  @FocusState private var daysFocused: Bool

  var body: some View {
    let current = model.preferences ?? AppPreferences()
    let needsWide =
      !model.toolSpecs.isEmpty || !model.secretSpecs.isEmpty || !model.tomlSwitchSpecs.isEmpty
    Form {
      Toggle("Remove checked runs automatically", isOn: autoRemove)
        .disabled(model.preferences == nil)
      HStack(spacing: 6) {
        Text("after")
        TextField("Days", text: $daysText)
          .labelsHidden()
          .multilineTextAlignment(.trailing)
          .frame(width: Self.fieldWidth)
          .focused($daysFocused)
          .onSubmit(commitDays)
        Stepper("Days", value: days, in: AppPreferences.dayRange)
          .labelsHidden()
        Text(current.days == 1 ? "day" : "days")
      }
      .disabled(!current.autoRemove)
      .padding(.leading, Self.indent)
      .disabled(model.preferences == nil)
      if model.toolSettingsUnreadable && !model.toolSpecs.isEmpty {
        Section {
          VStack(alignment: .leading, spacing: 6) {
            Label(
              ToolSettingsFile.unreadableMessage, systemImage: "exclamationmark.triangle.fill"
            )
            .font(.callout)
            .foregroundStyle(.orange)
            .accessibilityIdentifier("tool-settings.unreadable")
            Button("Reset Settings\u{2026}") { confirmingReset = true }
              .accessibilityIdentifier("tool-settings.reset-unreadable")
          }
        }
      }
      // Nothing for an app declaring no tool settings, whose window stays as it was.
      let groups = SettingCheck.groups(model.toolSpecs)
      let open = SettingForm.expandedGroups(
        groups.map(\.title), collapsed: model.settings.collapsedGroups)
      ForEach(groups, id: \.title) { group in
        ToolSettingsGroup(
          model: model, title: group.title, specs: group.specs,
          startsExpanded: open.contains(group.title))
      }
      if !model.tomlSwitchSpecs.isEmpty {
        TomlSwitchesGroup(model: model)
      }
      if !model.secretSpecs.isEmpty {
        SecretsSettingsGroup(model: model)
      }
    }
    .padding(20)
    .frame(width: needsWide ? Self.toolsWidth : Self.width)
    .onAppear {
      daysText = String(current.days)
      clearStaleSettingsFocus()
    }
    .onChange(of: current.days) { _, newDays in daysText = String(newDays) }
    .onChange(of: model.settingsFocus) { clearStaleSettingsFocus() }
    .onChange(of: daysFocused) { _, isFocused in
      if !isFocused { commitDays() }
    }
    .onDisappear(perform: commitDays)
    .confirmationDialog(
      "Reset tool settings?", isPresented: $confirmingReset, titleVisibility: .visible
    ) {
      Button("Reset Settings", role: .destructive) { model.resetToolSettings() }
      Button("Cancel", role: .cancel) {}
    } message: {
      Text(
        "The unreadable \(ToolSettingsFile.fileName) will be moved aside as a backup and "
          + "replaced with empty defaults.")
    }
  }

  /// Clear `settingsFocus` when no declared tool setting owns that key so a stale focus
  /// request does not linger after Settings opens.
  private func clearStaleSettingsFocus() {
    guard let key = model.settingsFocus,
      !model.toolSpecs.contains(where: { $0.key == key })
    else { return }
    model.settingsFocus = nil
  }

  /// Keep the field's text as the days when it is a whole number (clamped), then show the
  /// days the model holds; text that is no number just goes back to them.
  private func commitDays() {
    if let count = AppPreferences.days(fromText: daysText) {
      days.wrappedValue = count
    }
    daysText = String((model.preferences ?? AppPreferences()).days)
  }

  /// The switch, bound to the model's choices.
  private var autoRemove: Binding<Bool> {
    Binding(
      get: { (model.preferences ?? AppPreferences()).autoRemove },
      set: { isOn in
        model.setPreferences(changed { AppPreferences(autoRemove: isOn, days: $0.days) })
      })
  }

  /// The days, bound to the model's choices for the stepper and for a committed field; the
  /// model clamps them (``AppPreferences``).
  private var days: Binding<Int> {
    Binding(
      get: { (model.preferences ?? AppPreferences()).days },
      set: { count in
        model.setPreferences(changed { AppPreferences(autoRemove: $0.autoRemove, days: count) })
      })
  }

  /// The model's choices with *change* applied.
  private func changed(_ change: (AppPreferences) -> AppPreferences) -> AppPreferences {
    change(model.preferences ?? AppPreferences())
  }

  /// The window's width, in points.
  private static let width: CGFloat = 380
  /// The window's width when the tool declares settings, in points: room for a folder's
  /// path beside its Choose button.
  private static let toolsWidth: CGFloat = 520
  /// The days field's width, in points: four digits.
  private static let fieldWidth: CGFloat = 56
  /// How far the days line sits in from the switch, under its label, in points.
  private static let indent: CGFloat = 20
}
