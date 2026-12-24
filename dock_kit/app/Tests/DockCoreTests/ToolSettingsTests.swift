import Foundation
import Testing

@testable import DockCore

// The declared tool settings as the baked app settings carry them, and the values file
// `tool-settings.json` the Settings window writes and the kit's drainer reads.

/// The fixture app settings with *extra* JSON fields added before `accepts`.
private func settings(adding extra: String) throws -> AppSettings {
  let text = try fixtureText("settings.json")
    .replacingOccurrences(of: #""accepts":"#, with: extra + #", "accepts":"#)
  return try JSONDecoder().decode(AppSettings.self, from: json(text))
}

/// Two declarations as the kit bakes them: a required folder and a choice.
private let declared = """
  "settings": [
    {"key": "work", "label": "Work folder", "group": "Output", "kind": "folder",
     "required": true, "args": {"option": "--work"}},
    {"key": "scene", "label": "Scene cuts", "group": "Split", "kind": "choice",
     "choices": ["auto", "on"], "default_hint": "auto",
     "args": {"map": {"auto": [], "on": ["--scene"]}}}
  ],
  "collapsed_groups": ["Split"]
  """

/// The values file's text as JSON, for a test that reads what was written.
private func object(_ data: Data) throws -> [String: Any] {
  try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
}

@Test func anAppWithoutToolSettingsDecodesAsBefore() throws {
  let plain = try settingsFixture()
  #expect(plain.toolSettings.isEmpty)
  #expect(plain.collapsedGroups.isEmpty)
  #expect(plain.name == "example-tool")
  #expect(plain.path == nil)
}

@Test func anAppDeclaringToolSettingsDecodesThem() throws {
  let decoded = try settings(adding: declared)
  #expect(decoded.toolSettings.map(\.key) == ["work", "scene"])
  #expect(decoded.toolSettings[0].kind == .folder)
  #expect(decoded.toolSettings[0].required == true)
  #expect(decoded.toolSettings[1].choices == ["auto", "on"])
  #expect(decoded.toolSettings[1].defaultHint == "auto")
  #expect(decoded.collapsedGroups == ["Split"])
  #expect(decoded.accepts.folders)
}

@Test func valuesRoundTripThroughTheFile() {
  let values: [String: SettingValue] = [
    "link": .on(true), "crf": .number(23), "gap": .number(1.25), "work": .text("/w/caf\u{e9}"),
  ]
  #expect(ToolSettingsFile.read(ToolSettingsFile.data(values)) == values)
}

@Test func theFileIsSortedAsciiJSONWithAWholeNumberWrittenWhole() throws {
  let data = ToolSettingsFile.data([
    "zeta": .number(23), "alpha": .text("caf\u{e9} \u{1F600}"), "mid": .on(false),
    "gap": .number(0.5),
  ])
  #expect(data.allSatisfy { $0 < 0x80 })
  let text = try #require(String(bytes: data, encoding: .ascii))
  #expect(text.contains(#""zeta" : 23"#))
  #expect(!text.contains("23.0"))
  #expect(text.contains(#"caf\u00e9 \ud83d\ude00"#))
  let names = ["alpha", "gap", "mid", "zeta"]
  let starts = names.compactMap { text.range(of: "\"\($0)\"")?.lowerBound }
  #expect(starts.count == names.count)
  #expect(starts == starts.sorted())
  let top = try object(data)
  #expect(Set(top.keys) == ["schema", "values"])
  #expect(top["schema"] as? Int == 1)
  #expect(text.hasSuffix("\n"))
}

@Test func aValueThatIsNotFiniteIsNotWritten() {
  let data = ToolSettingsFile.data(["gap": .number(.infinity), "crf": .number(2)])
  #expect(ToolSettingsFile.read(data) == ["crf": .number(2)])
}

@Test func onlyDeclaredKeysAreKept() throws {
  let specs = try settings(adding: declared).toolSettings
  let kept = ToolSettingsFile.known(
    ["work": .text("/w"), "gone": .on(true), "scene": .text("on")], declared: specs)
  #expect(kept == ["work": .text("/w"), "scene": .text("on")])
  #expect(ToolSettingsFile.read(ToolSettingsFile.data(kept)) == kept)
}

@Test func aNullValueIsBlankAndLeftOut() {
  let data = json(#"{"schema": 1, "values": {"a": null, "b": "x"}}"#)
  #expect(ToolSettingsFile.read(data) == ["b": .text("x")])
}

@Test(arguments: [
  "",
  "not json",
  "[1]",
  #"{"schema": 1}"#,
  #"{"values": {}}"#,
  #"{"schema": 2, "values": {}}"#,
  #"{"schema": 1.0, "values": {}}"#,
  #"{"schema": 1.5, "values": {}}"#,
  #"{"schema": true, "values": {}}"#,
  #"{"schema": "1", "values": {}}"#,
  #"{"schema": 1, "values": []}"#,
  #"{"schema": 1, "values": {}, "extra": 1}"#,
  #"{"schema": 1, "values": {"a": [1]}}"#,
  #"{"schema": 1, "values": {"a": {"b": 1}}}"#,
])
func aBadFileReadsAsNoValues(text: String) {
  #expect(ToolSettingsFile.read(json(text)).isEmpty)
}

@Test func anAbsentOrOversizedFileReadsAsNoValues() {
  #expect(ToolSettingsFile.read(nil).isEmpty)
  let padding = String(repeating: " ", count: ToolSettingsFile.maxBytes)
  #expect(ToolSettingsFile.read(json(#"{"schema": 1, "values": {"a": "b"}}"# + padding)).isEmpty)
}

@Test func loadDistinguishesMissingFromUnreadable() {
  #expect(ToolSettingsFile.load(nil) == .loaded([:]))
  #expect(ToolSettingsFile.load(json("not json")) == .unreadable)
  #expect(ToolSettingsFile.load(json(#"{"schema": 1.0, "values": {}}"#)) == .unreadable)
  #expect(ToolSettingsFile.load(json(#"{"schema": 1e0, "values": {}}"#)) == .unreadable)
  let padding = String(repeating: " ", count: ToolSettingsFile.maxBytes)
  #expect(
    ToolSettingsFile.load(json(#"{"schema": 1, "values": {"a": "b"}}"# + padding)) == .unreadable)
  #expect(
    ToolSettingsFile.load(json(#"{"schema": 1, "values": {"a": "x"}}"#))
      == .loaded(["a": .text("x")]))
  // Values before schema, with escaped quote inside string, still validates integer schema.
  #expect(
    ToolSettingsFile.load(json(#"{"values": {"a": "x\"y"}, "schema": 1}"#))
      == .loaded(["a": .text(#"x"y"#)]))
  // Direct guard coverage for malformed inputs reaching the raw token scanner.
  #expect(!ToolSettingsFile.hasIntegerSchema(json("{}")))
  #expect(!ToolSettingsFile.hasIntegerSchema(json(#"{"unterminated"#)))
}

@Test func checkedDataRefusesAnOversizedPayload() throws {
  let small = try ToolSettingsFile.checkedData(["a": .text("x")])
  #expect(small == ToolSettingsFile.data(["a": .text("x")]))
  var huge: [String: SettingValue] = [:]
  for index in 0..<40 {
    huge["k\(index)"] = .text(String(repeating: "x", count: 2000))
  }
  do {
    _ = try ToolSettingsFile.checkedData(huge)
    Issue.record("expected ToolSettingsWriteError.tooLarge")
  } catch let error as ToolSettingsWriteError {
    #expect(error.errorDescription?.contains("\(ToolSettingsFile.maxBytes)") == true)
  }
}

@Test func aFileTheKitWroteReads() {
  // The kit's own layout: two-space indent, sorted keys, a trailing newline.
  let text = """
    {
      "schema": 1,
      "values": {
        "crf": 23,
        "gap": 1.25,
        "link": true,
        "work": "/w/caf\\u00e9"
      }
    }

    """
  #expect(
    ToolSettingsFile.read(json(text)) == [
      "crf": .number(23), "gap": .number(1.25), "link": .on(true), "work": .text("/w/caf\u{e9}"),
    ])
}

@Test func theFileLivesInTheStateFolder() {
  let state = URL(filePath: "/state/example-tool-dock", directoryHint: .isDirectory)
  #expect(
    ToolSettingsFile.path(stateDir: state).path(percentEncoded: false)
      == "/state/example-tool-dock/tool-settings.json")
  #expect(ToolSettingsFile.fileName == "tool-settings.json")
}

@Test func aSettingValueDecodesEachJSONKind() throws {
  let decoded = try JSONDecoder().decode(
    [SettingValue].self, from: json(#"[true, 3, 2.5, "x"]"#))
  #expect(decoded == [.on(true), .number(3), .number(2.5), .text("x")])
  #expect(throws: DecodingError.self) {
    try JSONDecoder().decode([SettingValue].self, from: json("[[1]]"))
  }
}
