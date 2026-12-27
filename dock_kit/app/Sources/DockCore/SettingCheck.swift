import Foundation

/// The check a tool setting's value passes before the Settings window saves it: the same
/// reasons, word for word, the kit's drainer gives before each job (`check_value` in
/// `dk_settings_values.py`), held together by the shared `setting-checks.json` fixture.
/// Whether a folder exists is the one check left out: this layer reads no file, so the live
/// layer asks that of the folder this check has passed.
public enum SettingCheck {
  /// What the drainer's reason calls a folder that does not exist, for the live layer.
  public static let missingFolderReason = "is not a folder that exists"
  /// What the drainer's reason calls a file that does not exist, for the live layer.
  public static let missingFileReason = "is not a file that exists"
  /// The longest string a single folder, file, or text setting value may hold, in Unicode scalars.
  public static let maxValueChars = 4096
  /// The scalars that would make a value more than one line, or cut an argv part.
  /// Scalars, not characters: a CR LF pair is one Swift character, equal to neither.
  static let lineMarks: Set<Unicode.Scalar> = [
    "\n", "\r", "\0", "\u{0085}", "\u{2028}", "\u{2029}",
  ]

  /// Why `value` fails `spec`, or nil; the folder's existence is the caller's (DockLive).
  /// A blank value, none or empty text, passes unless the setting is required.
  public static func reason(_ spec: SettingSpec, _ value: SettingValue?) -> String? {
    guard let value, value != .text("") else {
      return spec.required == true ? "is required" : nil
    }
    switch spec.kind {
    case .switchKind:
      guard case .on = value else { return "must be on or off" }
      return nil
    case .number:
      return numberReason(spec, value)
    case .choice, .folder, .file, .text:
      guard case .text(let text) = value else { return "must be text" }
      return textReason(spec, text)
    }
  }

  /// The declared settings' groups, each in the order its first entry appears, with its
  /// entries in declaration order.
  public static func groups(_ specs: [SettingSpec]) -> [(title: String, specs: [SettingSpec])] {
    var groups: [(title: String, specs: [SettingSpec])] = []
    for spec in specs {
      if let index = groups.firstIndex(where: { $0.title == spec.group }) {
        groups[index].specs.append(spec)
      } else {
        groups.append((title: spec.group, specs: [spec]))
      }
    }
    return groups
  }

  /// Why *value* fails the number setting *spec*, or nil.
  static func numberReason(_ spec: SettingSpec, _ value: SettingValue) -> String? {
    guard case .number(let number) = value else { return "must be a number" }
    guard number.isFinite else { return "must be a finite number" }
    if spec.integer == true, number != number.rounded() { return "must be a whole number" }
    if let min = spec.min, number < min { return "must be at least \(shown(min))" }
    if let max = spec.max, number > max { return "must be at most \(shown(max))" }
    return nil
  }

  /// Why *text* fails the choice, folder, or text setting *spec*, or nil.
  static func textReason(_ spec: SettingSpec, _ text: String) -> String? {
    switch spec.kind {
    case .choice:
      let listed = (spec.choices ?? []).contains { sameScalars($0, text) }
      return listed ? nil : "\(quoted(text)) is not one of its choices"
    case .folder:
      if let forbidden = forbiddenTextReason(text) { return forbidden }
      return text.unicodeScalars.first == "/" ? nil : "must be a full path"
    case .file:
      if let forbidden = forbiddenTextReason(text) { return forbidden }
      return expandTilde(text).unicodeScalars.first == "/" ? nil : "must be a full path"
    default:
      if let forbidden = forbiddenTextReason(text) { return forbidden }
      guard let pattern = spec.pattern, !fullyMatches(pattern, text) else { return nil }
      return "\(quoted(text)) is not in the expected form"
    }
  }

  /// *text* with a leading `~` expanded to the home directory, matching Python's
  /// `os.path.expanduser`.
  public static func expandTilde(_ text: String) -> String {
    (text as NSString).expandingTildeInPath
  }

  /// Why *text* is refused for any text, folder, or file setting, or nil.
  static func forbiddenTextReason(_ text: String) -> String? {
    if text.unicodeScalars.count > maxValueChars {
      return "must be at most \(maxValueChars) characters"
    }
    if text.unicodeScalars.contains(where: lineMarks.contains) { return "must be one line" }
    if text.unicodeScalars.contains(where: isForbiddenControl) {
      return "must not contain control characters"
    }
    return nil
  }

  /// Whether *scalar* falls in a control, format, line/paragraph separator, or surrogate
  /// category refused in text and folder values.
  static func isForbiddenControl(_ scalar: Unicode.Scalar) -> Bool {
    switch scalar.properties.generalCategory {
    case .control, .format, .lineSeparator, .paragraphSeparator, .surrogate:
      return true
    default:
      return false
    }
  }

  /// Whether *left* and *right* hold the same scalars, as Python compares text: Swift's own
  /// `==` treats canonically equivalent spellings of an accent as equal, and Python does not.
  static func sameScalars(_ left: String, _ right: String) -> Bool {
    left.unicodeScalars.elementsEqual(right.unicodeScalars)
  }

  /// Whether *pattern* matches the whole of *text*, as Python's `fullmatch` asks. A pattern
  /// this side cannot compile fails closed so an invalid expression never passes every value.
  static func fullyMatches(_ pattern: String, _ text: String) -> Bool {
    // A group around the pattern, so an alternation is anchored whole, and `\z` rather than
    // `$`, which would also match before a final line break.
    guard let regex = try? NSRegularExpression(pattern: "\\A(?:\(pattern))\\z") else {
      return false
    }
    let whole = NSRange(text.startIndex..., in: text)
    return regex.firstMatch(in: text, range: whole) != nil
  }

  /// A bound as Python's `:g` shows it: six significant digits, no trailing zeros.
  /// `locale: nil` pins Foundation's unlocalized POSIX C `%g` formatting (passing
  /// `en_US_POSIX` routes through ICU and breaks scientific-notation parity).
  static func shown(_ bound: Double) -> String {
    String(format: "%g", locale: nil, bound)
  }

  /// *text* as Python's `repr` quotes it: in single quotes, or double quotes when it holds a
  /// single quote and no double one, with each character Python does not print escaped.
  static func quoted(_ text: String) -> String {
    let scalars = text.unicodeScalars
    let quote: Character = scalars.contains("'") && !scalars.contains("\"") ? "\"" : "'"
    var body = ""
    for scalar in text.unicodeScalars {
      body += escaped(scalar, quote: quote)
    }
    return "\(quote)\(body)\(quote)"
  }

  /// One scalar of a quoted string, as `repr` writes it.
  static func escaped(_ scalar: Unicode.Scalar, quote: Character) -> String {
    switch scalar {
    case "\\": return "\\\\"
    case "\t": return "\\t"
    case "\n": return "\\n"
    case "\r": return "\\r"
    default:
      if Character(scalar) == quote { return "\\\(quote)" }
      return isPrintable(scalar) ? String(scalar) : hexEscape(scalar)
    }
  }

  /// Whether Python's `str.isprintable` holds for *scalar*: the space, or any scalar
  /// outside the control, format, surrogate, private-use, unassigned, and separator
  /// categories.
  static func isPrintable(_ scalar: Unicode.Scalar) -> Bool {
    if scalar == " " { return true }
    switch scalar.properties.generalCategory {
    case .control, .format, .surrogate, .privateUse, .unassigned, .lineSeparator,
      .paragraphSeparator, .spaceSeparator:
      return false
    default:
      return true
    }
  }

  /// *scalar* as `repr`'s shortest hex escape: two, four, or eight lowercase digits.
  static func hexEscape(_ scalar: Unicode.Scalar) -> String {
    switch scalar.value {
    case ..<0x100: return "\\x" + String(format: "%02x", scalar.value)
    case ..<0x10000: return "\\u" + String(format: "%04x", scalar.value)
    default: return "\\U" + String(format: "%08x", scalar.value)
    }
  }
}
