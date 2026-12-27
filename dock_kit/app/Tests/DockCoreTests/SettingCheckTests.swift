import Foundation
import Testing

@testable import DockCore

// The check each tool setting's value passes before the window saves it, held to the same
// reasons the kit's drainer gives by the shared `setting-checks.json` fixture, and the
// order the Settings window lists the declared groups in.

/// One case of the shared fixture: a declaration, a value, and the reason it fails.
private struct CheckCase: Decodable {
  let setting: SettingSpec
  let value: SettingValue?
  let folderExists: Bool
  let fileExists: Bool?
  let reason: String?

  enum CodingKeys: String, CodingKey {
    case setting, value, reason
    case folderExists = "folder_exists"
    case fileExists = "file_exists"
  }
}

/// A text setting with *pattern*, or none.
private func textSpec(pattern: String? = nil, required: Bool = false) throws -> SettingSpec {
  var fields: [String: Any] = [
    "key": "note", "label": "Note", "group": "Output", "kind": "text",
  ]
  if let pattern { fields["pattern"] = pattern }
  if required { fields["required"] = true }
  return try spec(fields)
}

/// A declaration decoded from *fields*, as the baked settings spell it.
private func spec(_ fields: [String: Any]) throws -> SettingSpec {
  let data = try JSONSerialization.data(withJSONObject: fields)
  return try JSONDecoder().decode(SettingSpec.self, from: data)
}

/// A number setting with the bounds given.
private func numberSpec(min: Double? = nil, max: Double? = nil) throws -> SettingSpec {
  var fields: [String: Any] = ["key": "gap", "label": "Gap", "group": "Split", "kind": "number"]
  if let min { fields["min"] = min }
  if let max { fields["max"] = max }
  return try spec(fields)
}

@Test func everySharedCaseGivesTheKitsReason() throws {
  let cases = try JSONDecoder().decode([CheckCase].self, from: fixture("setting-checks.json"))
  #expect(!cases.isEmpty)
  for check in cases {
    // A folder's or file's existence is the live layer's to check, so a missing one passes here.
    let missingFolder = !check.folderExists && check.reason == SettingCheck.missingFolderReason
    let missingFile =
      !(check.fileExists ?? false) && check.reason == SettingCheck.missingFileReason
    let expected = (missingFolder || missingFile) ? nil : check.reason
    #expect(
      SettingCheck.reason(check.setting, check.value) == expected,
      "\(check.setting.key) with \(String(describing: check.value))")
  }
}

@Test func aDeclarationDecodesEveryOptionalKey() throws {
  let decoded = try spec([
    "key": "crf", "label": "Quality", "group": "Encode", "kind": "number", "min": 0,
    "max": 51.5, "integer": true, "default_hint": "23", "required": true,
    "args": ["option": "--crf"],
  ])
  #expect(decoded.kind == .number)
  #expect(decoded.min == 0)
  #expect(decoded.max == 51.5)
  #expect(decoded.integer == true)
  #expect(decoded.defaultHint == "23")
  #expect(decoded.required == true)
  #expect(decoded.choices == nil)
  #expect(decoded.pattern == nil)
}

@Test func aChoiceWithNoChoicesListedTakesNoValue() throws {
  let choice = try spec(["key": "scene", "label": "Scene", "group": "Split", "kind": "choice"])
  #expect(SettingCheck.reason(choice, .text("on")) == "'on' is not one of its choices")
}

@Test func aBlankValueThatIsNotRequiredPasses() throws {
  #expect(SettingCheck.reason(try textSpec(), nil) == nil)
  #expect(SettingCheck.reason(try textSpec(), .text("")) == nil)
  #expect(SettingCheck.reason(try textSpec(required: true), .text("")) == "is required")
}

@Test func aNumberThatIsNotFiniteFails() throws {
  #expect(SettingCheck.reason(try numberSpec(), .number(.infinity)) == "must be a finite number")
  #expect(SettingCheck.reason(try numberSpec(), .number(.nan)) == "must be a finite number")
  #expect(SettingCheck.reason(try numberSpec(), .text("1")) == "must be a number")
}

@Test func boundsAreShownAsTheKitShowsThem() throws {
  #expect(SettingCheck.reason(try numberSpec(min: 1e6), .number(0)) == "must be at least 1e+06")
  #expect(
    SettingCheck.reason(try numberSpec(max: 2.5e-7), .number(1)) == "must be at most 2.5e-07")
  #expect(
    SettingCheck.reason(try numberSpec(max: 1_234_567), .number(1e7))
      == "must be at most 1.23457e+06")
  #expect(SettingCheck.reason(try numberSpec(min: 0, max: 1), .number(1)) == nil)
}

@Test func aWholeNumberWrittenWithAFractionPassesAnIntegerSetting() throws {
  let whole = try spec([
    "key": "crf", "label": "Quality", "group": "Encode", "kind": "number", "integer": true,
  ])
  #expect(SettingCheck.reason(whole, .number(2.0)) == nil)
}

@Test func aPatternMustMatchTheWholeValue() throws {
  // An alternation whose first branch matches a prefix: the whole value must still match.
  #expect(SettingCheck.reason(try textSpec(pattern: "a|ab"), .text("ab")) == nil)
  #expect(
    SettingCheck.reason(try textSpec(pattern: "[a-z]+"), .text("ab1"))
      == "'ab1' is not in the expected form")
  #expect(
    SettingCheck.reason(try textSpec(pattern: "[a-z]+"), .text("1ab"))
      == "'1ab' is not in the expected form")
}

@Test func aPatternTheAppCannotCompileFailsClosed() throws {
  #expect(
    SettingCheck.reason(try textSpec(pattern: "(unclosed"), .text("x"))
      == "'x' is not in the expected form")
}

@Test func aValuePastTheLengthCapFails() throws {
  let limit = SettingCheck.maxValueChars
  let note = try textSpec()
  let folder = try spec(["key": "work", "label": "Work", "group": "Output", "kind": "folder"])
  #expect(SettingCheck.reason(note, .text(String(repeating: "a", count: limit))) == nil)
  #expect(
    SettingCheck.reason(note, .text(String(repeating: "a", count: limit + 1)))
      == "must be at most \(limit) characters")
  #expect(
    SettingCheck.reason(folder, .text("/" + String(repeating: "a", count: limit - 1))) == nil)
  #expect(
    SettingCheck.reason(folder, .text("/" + String(repeating: "a", count: limit)))
      == "must be at most \(limit) characters")
  let file = try spec(["key": "cookies", "label": "Cookies", "group": "Output", "kind": "file"])
  #expect(
    SettingCheck.reason(file, .text("/" + String(repeating: "a", count: limit - 1))) == nil)
  #expect(
    SettingCheck.reason(file, .text("/" + String(repeating: "a", count: limit)))
      == "must be at most \(limit) characters")
}

@Test func aCarriageReturnMakesTwoLines() throws {
  #expect(SettingCheck.reason(try textSpec(), .text("a\rb")) == "must be one line")
  // A CR LF pair is one Swift character, but two marks.
  #expect(SettingCheck.reason(try textSpec(), .text("a\r\nb")) == "must be one line")
}

@Test func textIsComparedScalarByScalarAsTheKitDoes() throws {
  let choice = try spec([
    "key": "scene", "label": "Scene", "group": "Split", "kind": "choice",
    "choices": ["caf\u{e9}"],
  ])
  #expect(SettingCheck.reason(choice, .text("caf\u{e9}")) == nil)
  // The same word spelled with a combining accent is another value to the kit.
  #expect(
    SettingCheck.reason(choice, .text("cafe\u{301}")) == "'cafe\u{301}' is not one of its choices")
  let folder = try spec(["key": "work", "label": "Work", "group": "Output", "kind": "folder"])
  #expect(SettingCheck.reason(folder, .text("/\u{301}work")) == nil)
}

@Test(arguments: [
  ("it's", #""it's""#),
  (#"say "hi""#, #"'say "hi"'"#),
  (#"it's "x""#, #"'it\'s "x"'"#),
  ("a\tb", #"'a\tb'"#),
  ("a\nb", #"'a\nb'"#),
  ("a\r\nb", #"'a\r\nb'"#),
  ("'\u{301}", #""'\#u{301}""#),
  ("caf\u{e9}", "'caf\u{e9}'"),
  ("\u{7f}", #"'\x7f'"#),
  ("\u{1b}", #"'\x1b'"#),
  ("\u{a0}", #"'\xa0'"#),
  ("\u{85}", #"'\x85'"#),
  ("\u{200b}", #"'\u200b'"#),
  ("\u{2028}", #"'\u2028'"#),
  ("\u{e000}", #"'\ue000'"#),
  ("\u{378}", #"'\u0378'"#),
  ("\u{e0001}", #"'\U000e0001'"#),
  ("\u{1F600}", "'\u{1F600}'"),
  (#"a\b"#, #"'a\\b'"#),
  ("a b", "'a b'"),
])
func aValueIsQuotedAsTheKitQuotesIt(value: String, quoted: String) throws {
  let choice = try spec([
    "key": "scene", "label": "Scene", "group": "Split", "kind": "choice", "choices": ["on"],
  ])
  #expect(SettingCheck.reason(choice, .text(value)) == "\(quoted) is not one of its choices")
}

@Test func groupsKeepTheOrderTheirFirstEntryAppearsIn() throws {
  let specs = try ["Output", "Split", "Output", "Encode", "Split"].enumerated().map {
    try spec(["key": "k\($0.offset)", "label": "L", "group": $0.element, "kind": "switch"])
  }
  let groups = SettingCheck.groups(specs)
  #expect(groups.map(\.title) == ["Output", "Split", "Encode"])
  #expect(groups.map { $0.specs.map(\.key) } == [["k0", "k2"], ["k1", "k4"], ["k3"]])
  #expect(SettingCheck.groups([]).isEmpty)
}
