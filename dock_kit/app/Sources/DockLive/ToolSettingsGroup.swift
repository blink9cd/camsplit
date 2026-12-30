// The Settings window's tool settings: one section per group the manifest's `settings`
// declare, below the kit's own preferences.
//
// Excluded from coverage as a real-host seam: SwiftUI controls and the open panel over the
// model's values. What a field's text means, why a value is refused, and what a Reset
// leaves are DockCore's (`SettingForm`, `SettingCheck`), tested there.
import AppKit
import DockCore
import SwiftUI

/// One group of tool settings: a disclosure group, open at first unless the manifest's
/// `collapsed_groups` names it, holding a control per entry and the group's Reset button.
///
/// A text, number, or folder field's text is kept here as a draft while it is edited, and
/// checked as it is typed, a refused value showing its reason in red under the field. The
/// draft is written only on Return, when the field loses focus, or when the window closes,
/// as the days field is, and only when the check passes, so typing 250 into a field bounded
/// at 100 never stores 2 or 25 on the way. A written draft is dropped, and the field shows
/// the stored value again; a refused one stays, and the file keeps the last good value.
/// A switch, a menu, and a folder chosen in the open panel are written at once.
struct ToolSettingsGroup: View {
  let model: StatusModel
  let title: String
  let specs: [SettingSpec]
  @State private var expanded: Bool
  /// Each text, number, or folder field's text from its first keystroke until it is
  /// written, or for as long as its check refuses it.
  @State private var drafts: [String: String] = [:]
  /// The key of the field being edited, whose draft is written when focus leaves it.
  @FocusState private var focused: String?

  init(model: StatusModel, title: String, specs: [SettingSpec], startsExpanded: Bool) {
    self.model = model
    self.title = title
    self.specs = specs
    _expanded = State(initialValue: startsExpanded)
  }

  var body: some View {
    Section {
      DisclosureGroup(isExpanded: $expanded) {
        ForEach(specs, id: \.key) { spec in
          control(spec)
        }
        HStack {
          Spacer()
          Button("Reset") {
            drafts = [:]
            model.resetToolGroup(specs)
          }
          .accessibilityIdentifier("tool-settings.reset.\(title)")
        }
      } label: {
        Text(title).font(.headline)
      }
    }
    .disabled(model.toolValues == nil)
    .onChange(of: focused) { left, _ in
      if let spec = specs.first(where: { $0.key == left }) { write(spec) }
    }
    .onDisappear {
      for spec in specs { write(spec) }
    }
    .onAppear(perform: goToAskedSetting)
    .onChange(of: model.settingsFocus) { goToAskedSetting() }
  }

  /// When the main window asked to go to a setting of this group, open the group and focus
  /// its field (a switch or a menu takes no focus, so its group only opens), then clear the
  /// request. The focus is set a turn later, once the opened group has drawn its fields.
  private func goToAskedSetting() {
    guard let key = model.settingsFocus, specs.contains(where: { $0.key == key }) else {
      return
    }
    model.settingsFocus = nil
    expanded = true
    DispatchQueue.main.async { focused = key }
  }

  /// The control for *spec*'s kind.
  @ViewBuilder
  private func control(_ spec: SettingSpec) -> some View {
    switch spec.kind {
    case .switchKind:
      Toggle(spec.label, isOn: switchValue(spec))
        .accessibilityIdentifier(Self.identifier(spec))
    case .choice:
      checked(spec) {
        Picker(spec.label, selection: choiceValue(spec)) {
          Text("Default").tag(SettingForm.defaultChoice)
          ForEach(spec.choices ?? [], id: \.self) { word in
            Text(word).tag(word)
          }
          // A stored word the manifest no longer lists keeps a row, so the menu shows it
          // beside its reason rather than an untagged selection.
          if let stale = SettingForm.staleChoice(spec, model.toolValues?[spec.key]) {
            Text(stale).tag(stale).disabled(true)
          }
        }
        .accessibilityIdentifier(Self.identifier(spec))
      }
    case .folder:
      checked(spec) {
        HStack {
          field(spec)
          Button("Choose…") { chooseFolder(spec) }
            .accessibilityIdentifier(Self.identifier(spec) + ".choose")
          if !text(spec).isEmpty {
            Button("Clear") {
              drafts[spec.key] = ""
              write(spec)
            }
            .accessibilityIdentifier(Self.identifier(spec) + ".clear")
          }
        }
      }
    case .file:
      checked(spec) {
        HStack {
          field(spec)
          Button("Choose…") { chooseFile(spec) }
            .accessibilityIdentifier(Self.identifier(spec) + ".choose")
          if !text(spec).isEmpty {
            Button("Clear") {
              drafts[spec.key] = ""
              write(spec)
            }
            .accessibilityIdentifier(Self.identifier(spec) + ".clear")
          }
        }
      }
    case .number, .text:
      checked(spec) { field(spec) }
    }
  }

  /// *content*, with the reason its field's text is refused in red under it, if any.
  private func checked(
    _ spec: SettingSpec, @ViewBuilder _ content: () -> some View
  ) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      content()
      if let reason = model.toolReason(spec, text: text(spec)) {
        Text(SettingForm.line(spec, reason: reason))
          .font(.caption)
          .foregroundStyle(.red)
          .accessibilityIdentifier(Self.identifier(spec) + ".reason")
      }
    }
  }

  /// A one-line field for *spec*, showing its `default_hint` in gray while it is blank.
  private func field(_ spec: SettingSpec) -> some View {
    TextField(spec.label, text: fieldText(spec), prompt: Text(spec.defaultHint ?? ""))
      .focused($focused, equals: spec.key)
      .onSubmit { write(spec) }
      .accessibilityIdentifier(Self.identifier(spec))
  }

  /// The field's text: the draft while one is kept, else the stored value's.
  private func text(_ spec: SettingSpec) -> String {
    drafts[spec.key] ?? SettingForm.text(of: model.toolValues?[spec.key])
  }

  /// The field's text, bound to its draft; each keystroke is checked, and none is written.
  private func fieldText(_ spec: SettingSpec) -> Binding<String> {
    Binding(
      get: { text(spec) },
      set: { typed in drafts[spec.key] = typed })
  }

  /// Write *spec*'s draft when it has one and the check passes it, then drop the draft; a
  /// refused draft stays, showing its reason, and nothing is written.
  private func write(_ spec: SettingSpec) {
    guard let draft = drafts[spec.key], model.toolReason(spec, text: draft) == nil else {
      return
    }
    model.setToolValue(spec.key, SettingForm.value(fromText: draft, kind: spec.kind))
    drafts[spec.key] = nil
  }

  /// A switch, bound to its stored value: on, or off.
  private func switchValue(_ spec: SettingSpec) -> Binding<Bool> {
    Binding(
      get: { SettingForm.isOn(model.toolValues?[spec.key]) },
      set: { isOn in model.setToolValue(spec.key, .on(isOn)) })
  }

  /// A choice's menu row, bound to its stored value; the default row blanks it.
  private func choiceValue(_ spec: SettingSpec) -> Binding<String> {
    Binding(
      get: { SettingForm.choice(model.toolValues?[spec.key]) },
      set: { row in model.setToolValue(spec.key, SettingForm.value(ofChoice: row)) })
  }

  /// Ask for a folder with the open panel, and write it as *spec*'s value at once when one
  /// is chosen and passes the check.
  private func chooseFolder(_ spec: SettingSpec) {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.allowsMultipleSelection = false
    let current = text(spec)
    if current.hasPrefix("/") {
      panel.directoryURL = URL(filePath: current, directoryHint: .isDirectory)
    }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    drafts[spec.key] = SettingForm.folderText(chosen: url.path(percentEncoded: false))
    write(spec)
  }

  /// Ask for a single regular file with the open panel, and write it as *spec*'s value at
  /// once when one is chosen and passes the check.
  private func chooseFile(_ spec: SettingSpec) {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = false
    panel.canChooseFiles = true
    panel.allowsMultipleSelection = false
    let current = SettingCheck.expandTilde(text(spec))
    if current.hasPrefix("/") {
      panel.directoryURL = URL(filePath: current, directoryHint: .notDirectory)
        .deletingLastPathComponent()
    }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    drafts[spec.key] = url.path(percentEncoded: false)
    write(spec)
  }

  /// The accessibility identifier of *spec*'s control, for checking the window by hand.
  private static func identifier(_ spec: SettingSpec) -> String {
    "tool-settings.\(spec.key)"
  }
}
