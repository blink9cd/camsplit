import Foundation

/// The Settings window's choices: whether checked runs leave the Done
/// list by themselves, and after how many days. The app keeps them in the state folder as
/// `app-settings.json`, beside `app-seen.json`, rather than in UserDefaults: an unbundled run
/// has no defaults domain of its own, and `uninstall-app` would leave a defaults file behind.
public struct AppPreferences: Equatable, Sendable {
  /// The file's name in the state folder.
  public static let fileName = "app-settings.json"
  /// The most the file is read: its two keys take a few dozen bytes.
  public static let maxBytes = 4 * 1024
  /// The days a checked run stays unless the owner sets another number.
  public static let defaultDays = 30
  /// The days the setting may hold: one day to about ten years.
  public static let dayRange = 1...3650

  /// Whether checked runs older than ``days`` are removed by themselves.
  public let autoRemove: Bool
  /// How many days after it ended a checked run is removed, within ``dayRange``.
  public let days: Int

  /// The choices *autoRemove* and *days*, the days clamped into ``dayRange``.
  public init(autoRemove: Bool = true, days: Int = defaultDays) {
    self.autoRemove = autoRemove
    self.days = min(max(days, Self.dayRange.lowerBound), Self.dayRange.upperBound)
  }

  /// The choices in *data*: the defaults for a missing, oversized, or unreadable file, a
  /// key the file lacks keeping its own default, and the days clamped into ``dayRange``.
  public static func read(_ data: Data?) -> AppPreferences {
    guard let data, data.count <= maxBytes,
      let file = try? JSONDecoder().decode(PreferencesShape.self, from: data)
    else { return AppPreferences() }
    return AppPreferences(autoRemove: file.autoRemove ?? true, days: file.days ?? defaultDays)
  }

  /// The file's whole content: compact JSON with sorted keys and a closing newline, so an
  /// unchanged choice writes the same bytes.
  public var data: Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    let encoded = try? encoder.encode(PreferencesShape(autoRemove: autoRemove, days: days))
    let body = encoded ?? Data()  // coverage: ignore: encoding a flag and a number cannot fail
    return body + Data("\n".utf8)
  }

  /// The days the Settings window's field holds as *text*, clamped into ``dayRange``, or
  /// nil when it is not a whole number of days (empty, a fraction, a sign, a word). The
  /// field commits only on Return or when it loses focus, so typing 30 never passes
  /// through 3; a number too long for an `Int` is past the range, so it reads as its top.
  public static func days(fromText text: String) -> Int? {
    let digits = text.trimmingCharacters(in: .whitespaces)
    let isWhole = !digits.isEmpty && digits.allSatisfy { $0.isASCII && $0.isWholeNumber }
    guard isWhole else { return nil }
    return AppPreferences(days: Int(digits) ?? dayRange.upperBound).days
  }

  /// The file's path in the state folder *stateDir*.
  public static func path(stateDir: String) -> String {
    (stateDir as NSString).appendingPathComponent(fileName)
  }
}

/// The preferences file's shape on disk; a key missing from it keeps its default. Top level,
/// not nested in ``AppPreferences``, since its coding keys would nest a type two deep.
private struct PreferencesShape: Codable {
  let autoRemove: Bool?
  let days: Int?

  enum CodingKeys: String, CodingKey {
    case days
    case autoRemove = "auto_remove"
  }
}
