import Foundation

/// The Settings window's tool settings form, field by field: the value a field's text stands
/// for, the text a stored value shows as, why a typed value is not saved, and the values a
/// change or a group's Reset leaves to write. The live layer draws the controls and asks
/// only whether a folder exists.
public enum SettingForm {
  /// A choice menu's first row, which stands for no value: the tool's own default.
  public static let defaultChoice = ""

  /// The value *text*, typed into a field of *kind*, stands for: none when it is empty; a
  /// number when a number field's text, spaces aside, is plain decimal number text
  /// (``isPlainDecimal(_:)``), else the text itself,
  /// which the check then refuses as no number; a folder or text field's text as typed.
  public static func value(fromText text: String, kind: SettingKind) -> SettingValue? {
    guard !text.isEmpty else { return nil }
    let trimmed = text.trimmingCharacters(in: .whitespaces)
    if kind == .number, isPlainDecimal(trimmed), let number = Double(trimmed) {
      return .number(number)
    }
    return .text(text)
  }

  /// Plain decimal number text: a sign, ASCII digits with an optional point, and an
  /// optional exponent. `Double(_:)` alone would also take hex (`0x10`), `inf`, and `nan`.
  static let plainDecimal = try? NSRegularExpression(
    pattern: "\\A[+-]?(?:[0-9]+\\.?[0-9]*|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?\\z")

  /// Whether *text* is plain decimal number text (``plainDecimal``).
  static func isPlainDecimal(_ text: String) -> Bool {
    let whole = NSRange(text.startIndex..., in: text)
    return plainDecimal?.firstMatch(in: text, range: whole) != nil
  }

  /// The text a field shows for the stored *value*: empty for none, so the field shows its
  /// hint; a whole number without a fraction, as the kit writes it.
  public static func text(of value: SettingValue?) -> String {
    switch value {
    case nil: return ""
    case .on(let flag): return flag ? "true" : "false"
    case .number(let number):
      if number == number.rounded(), abs(number) < JSONValue.wholeLimit {
        return String(Int64(number))
      }
      return String(number)
    case .text(let text): return text
    }
  }

  /// Whether a switch holding *value* shows on: only an on value does.
  public static func isOn(_ value: SettingValue?) -> Bool {
    value == .on(true)
  }

  /// The menu row a choice holding *value* selects: its word, else the default row.
  public static func choice(_ value: SettingValue?) -> String {
    guard case .text(let word) = value else { return defaultChoice }
    return word
  }

  /// The word *value* holds when the choice *spec* no longer lists it, which the menu shows
  /// as a row of its own so the selection stays visible beside its reason; else nil.
  public static func staleChoice(_ spec: SettingSpec, _ value: SettingValue?) -> String? {
    guard case .text(let word) = value,
      !(spec.choices ?? []).contains(where: { SettingCheck.sameScalars($0, word) })
    else { return nil }
    return word
  }

  /// The value the menu row *row* stands for: none for the default row, else its word.
  public static func value(ofChoice row: String) -> SettingValue? {
    row == defaultChoice ? nil : .text(row)
  }

  /// Why *text*, typed into *spec*'s field, is not saved, or nil: the kit's own check
  /// (``SettingCheck/reason(_:_:)``), then, for a folder or file that passes it, whether
  /// *folderExists* or *fileExists* finds it, asked only of a full path that is not blank.
  public static func reason(
    _ spec: SettingSpec,
    text: String,
    folderExists: (String) -> Bool,
    fileExists: (String) -> Bool
  ) -> String? {
    reason(
      spec, value: value(fromText: text, kind: spec.kind),
      folderExists: folderExists, fileExists: fileExists)
  }

  /// Why the stored *value* fails *spec*, or nil, as the field showing it would say: the
  /// kit's own check, then, for a folder or file that passes it, whether *folderExists* or
  /// *fileExists* finds it, asked only of a full path that is not blank.
  public static func reason(
    _ spec: SettingSpec,
    value: SettingValue?,
    folderExists: (String) -> Bool,
    fileExists: (String) -> Bool
  ) -> String? {
    if let reason = SettingCheck.reason(spec, value) { return reason }
    guard case .text(let path) = value else { return nil }
    switch spec.kind {
    case .folder:
      return folderExists(path) ? nil : SettingCheck.missingFolderReason
    case .file:
      return fileExists(SettingCheck.expandTilde(path)) ? nil : SettingCheck.missingFileReason
    default:
      return nil
    }
  }

  /// The red line the form shows under *spec*'s field for *reason*: its label, then the
  /// reason.
  public static func line(_ spec: SettingSpec, reason: String) -> String {
    "\(spec.label) \(reason)"
  }

  /// *values* with *key* set to *value*, or blanked when it is none, keeping only the keys
  /// *specs* declare (``ToolSettingsFile/known(_:declared:)``).
  public static func changed(
    _ values: [String: SettingValue], key: String, to value: SettingValue?,
    declared specs: [SettingSpec]
  ) -> [String: SettingValue] {
    var next = values
    next[key] = value
    return ToolSettingsFile.known(next, declared: specs)
  }

  /// *values* with every entry of *group* blanked, as its Reset button leaves them, keeping
  /// only the keys *specs* declare.
  public static func reset(
    _ values: [String: SettingValue], group: [SettingSpec], declared specs: [SettingSpec]
  ) -> [String: SettingValue] {
    let blanked = Set(group.map(\.key))
    return ToolSettingsFile.known(values, declared: specs).filter { !blanked.contains($0.key) }
  }

  /// The text a folder field takes for the folder *chosen* in the open panel: its path
  /// without the trailing slash a folder URL's path carries, the root aside.
  public static func folderText(chosen: String) -> String {
    guard chosen.count > 1, chosen.hasSuffix("/") else { return chosen }
    return String(chosen.dropLast())
  }

  /// The group titles of *titles* open when the window first draws them: all but those
  /// the manifest's `collapsed_groups` names.
  public static func expandedGroups(_ titles: [String], collapsed: [String]) -> Set<String> {
    Set(titles).subtracting(collapsed)
  }
}
