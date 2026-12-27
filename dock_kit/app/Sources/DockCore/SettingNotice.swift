import Foundation

/// The main window's notice while a declared tool setting fails the Settings form's own
/// check (``SettingForm/reason(_:value:folderExists:)``): the first such setting in
/// declaration order, named in the form's own red line, then what to do. While it shows, a
/// drop made in the app queues nothing and opens the Settings window instead.
public struct SettingNotice: Equatable, Sendable {
  /// What the notice asks, after the form's line.
  public static let advice = "Set it in Settings before dropping."
  /// The button beside the notice, which opens the Settings window.
  public static let buttonTitle = "Open Settings\u{2026}"

  /// The key of the setting named, so the Settings window can go to its field.
  public let key: String
  /// The notice's words: `<Label> <reason>. Set it in Settings before dropping.`
  public let text: String

  /// The notice for the stored *values* of the declared *specs*, or nil when every one
  /// passes; *folderExists* and *fileExists* are asked only of values the kit's check passes.
  public static func make(
    _ specs: [SettingSpec], values: [String: SettingValue],
    folderExists: (String) -> Bool,
    fileExists: (String) -> Bool
  ) -> SettingNotice? {
    for spec in specs {
      guard
        let reason = SettingForm.reason(
          spec, value: values[spec.key], folderExists: folderExists, fileExists: fileExists)
      else { continue }
      let line = sentence(SettingForm.line(spec, reason: reason))
      return SettingNotice(key: spec.key, text: "\(line) \(advice)")
    }
    return nil
  }

  /// *line* as a sentence: a period added unless it already ends with one.
  static func sentence(_ line: String) -> String {
    line.hasSuffix(".") ? line : line + "."
  }
}
