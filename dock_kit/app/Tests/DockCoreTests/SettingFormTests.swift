import Foundation
import Testing

@testable import DockCore

// What the Settings window's tool settings form does with each field: the value a typed text
// stands for, the text a stored value shows as, the reason a typed value is refused (the
// folder's existence asked of the live layer), and the values a change or a group's Reset
// leaves to save.

/// A declaration of *kind*, keyed *key*, in *group*, with *extra* fields.
private func spec(
  _ key: String, _ kind: String, group: String = "Output", _ extra: [String: Any] = [:]
) throws -> SettingSpec {
  var fields: [String: Any] = ["key": key, "label": key, "group": group, "kind": kind]
  fields.merge(extra) { _, new in new }
  let data = try JSONSerialization.data(withJSONObject: fields)
  return try JSONDecoder().decode(SettingSpec.self, from: data)
}

@Test func aBlankFieldIsNoValue() {
  #expect(SettingForm.value(fromText: "", kind: .text) == nil)
  #expect(SettingForm.value(fromText: "", kind: .number) == nil)
  #expect(SettingForm.value(fromText: "", kind: .folder) == nil)
  #expect(SettingForm.value(fromText: "", kind: .file) == nil)
}

@Test func aNumberFieldsTextIsANumberWhenItReadsAsOne() {
  #expect(SettingForm.value(fromText: "23", kind: .number) == .number(23))
  #expect(SettingForm.value(fromText: " 1.5 ", kind: .number) == .number(1.5))
  // Text that is no number stays text, so the check says it must be a number.
  #expect(SettingForm.value(fromText: "abc", kind: .number) == .text("abc"))
}

@Test func aTextOrFolderFieldsTextIsKeptAsTyped() {
  #expect(SettingForm.value(fromText: " /w ", kind: .folder) == .text(" /w "))
  #expect(SettingForm.value(fromText: " /c.txt ", kind: .file) == .text(" /c.txt "))
  #expect(SettingForm.value(fromText: "23", kind: .text) == .text("23"))
}

@Test func aStoredValueShowsAsItsText() {
  #expect(SettingForm.text(of: nil) == "")
  #expect(SettingForm.text(of: .number(23)) == "23")
  #expect(SettingForm.text(of: .number(-4)) == "-4")
  #expect(SettingForm.text(of: .number(1.25)) == "1.25")
  #expect(SettingForm.text(of: .number(1e300)) == "1e+300")
  #expect(SettingForm.text(of: .text("/w")) == "/w")
  #expect(SettingForm.text(of: .on(true)) == "true")
  #expect(SettingForm.text(of: .on(false)) == "false")
}

@Test func aSwitchIsOnOnlyWhenItsValueIsOn() {
  #expect(SettingForm.isOn(.on(true)))
  #expect(!SettingForm.isOn(.on(false)))
  #expect(!SettingForm.isOn(nil))
  #expect(!SettingForm.isOn(.text("true")))
}

@Test func aChoicesSelectionIsItsWordOrTheDefaultRow() {
  #expect(SettingForm.choice(.text("on")) == "on")
  #expect(SettingForm.choice(nil) == SettingForm.defaultChoice)
  #expect(SettingForm.choice(.number(1)) == SettingForm.defaultChoice)
  #expect(SettingForm.value(ofChoice: SettingForm.defaultChoice) == nil)
  #expect(SettingForm.value(ofChoice: "on") == .text("on"))
}

@Test func aTypedValueIsCheckedAsTheKitChecksIt() throws {
  let gap = try spec("gap", "number", ["min": 0])
  #expect(
    SettingForm.reason(gap, text: "abc", folderExists: { _ in true }, fileExists: { _ in true })
      == "must be a number")
  #expect(
    SettingForm.reason(gap, text: "-1", folderExists: { _ in true }, fileExists: { _ in true })
      == "must be at least 0")
  #expect(
    SettingForm.reason(gap, text: "2", folderExists: { _ in true }, fileExists: { _ in true })
      == nil)
  #expect(
    SettingForm.reason(gap, text: "", folderExists: { _ in true }, fileExists: { _ in true }) == nil
  )
  let note = try spec("note", "text", ["required": true])
  #expect(
    SettingForm.reason(note, text: "", folderExists: { _ in true }, fileExists: { _ in true })
      == "is required")
  #expect(
    SettingForm.reason(note, text: "ok", folderExists: { _ in true }, fileExists: { _ in true })
      == nil)
}

@Test func aFolderMustAlsoExist() throws {
  let work = try spec("work", "folder")
  var asked: [String] = []
  let missing = SettingForm.reason(
    work, text: "/w",
    folderExists: {
      asked.append($0)
      return false
    },
    fileExists: { _ in true })
  #expect(missing == SettingCheck.missingFolderReason)
  #expect(asked == ["/w"])
  #expect(
    SettingForm.reason(work, text: "/w", folderExists: { _ in true }, fileExists: { _ in true })
      == nil)
  // A path the check refuses, or a blank one, is never looked for.
  asked = []
  #expect(
    SettingForm.reason(
      work, text: "w",
      folderExists: {
        asked.append($0)
        return true
      },
      fileExists: { _ in true }) == "must be a full path")
  #expect(
    SettingForm.reason(
      work, text: "",
      folderExists: {
        asked.append($0)
        return false
      },
      fileExists: { _ in true }) == nil)
  #expect(asked.isEmpty)
}

@Test func aFileMustAlsoExist() throws {
  let cookies = try spec("cookies", "file")
  var asked: [String] = []
  let missing = SettingForm.reason(
    cookies, text: "/c.txt",
    folderExists: { _ in true },
    fileExists: {
      asked.append($0)
      return false
    })
  #expect(missing == SettingCheck.missingFileReason)
  #expect(asked == ["/c.txt"])
  #expect(
    SettingForm.reason(
      cookies, text: "/c.txt", folderExists: { _ in true }, fileExists: { _ in true }) == nil)
  // Tilde expands before checking existence.
  asked = []
  #expect(
    SettingForm.reason(
      cookies, text: "~/cookies.txt",
      folderExists: { _ in true },
      fileExists: {
        asked.append($0)
        return true
      }) == nil)
  #expect(asked == [SettingCheck.expandTilde("~/cookies.txt")])
  // A path the check refuses, or a blank one, is never looked for.
  asked = []
  #expect(
    SettingForm.reason(
      cookies, text: "cookies.txt",
      folderExists: { _ in true },
      fileExists: {
        asked.append($0)
        return true
      }) == "must be a full path")
  #expect(
    SettingForm.reason(
      cookies, text: "",
      folderExists: { _ in true },
      fileExists: {
        asked.append($0)
        return false
      }) == nil)
  #expect(asked.isEmpty)
}

@Test func aChangeSetsOrBlanksOneValueAndDropsUndeclaredKeys() throws {
  let specs = [try spec("gap", "number"), try spec("work", "folder")]
  let stored: [String: SettingValue] = ["gap": .number(1), "old": .text("x")]
  let set = SettingForm.changed(stored, key: "work", to: .text("/w"), declared: specs)
  #expect(set == ["gap": .number(1), "work": .text("/w")])
  let blanked = SettingForm.changed(set, key: "gap", to: nil, declared: specs)
  #expect(blanked == ["work": .text("/w")])
}

@Test func aGroupsResetBlanksOnlyItsOwnValues() throws {
  let specs = [
    try spec("gap", "number", group: "Split"), try spec("scene", "choice", group: "Split"),
    try spec("work", "folder", group: "Output"),
  ]
  let stored: [String: SettingValue] = [
    "gap": .number(1), "scene": .text("on"), "work": .text("/w"), "old": .on(true),
  ]
  let split = SettingCheck.groups(specs)[0].specs
  #expect(SettingForm.reset(stored, group: split, declared: specs) == ["work": .text("/w")])
}

@Test func aGroupOpensUnlessTheManifestCollapsesIt() {
  #expect(SettingForm.expandedGroups(["Output", "Split"], collapsed: ["Split"]) == ["Output"])
  #expect(SettingForm.expandedGroups([], collapsed: ["Split"]).isEmpty)
}

@Test func aChosenFolderIsTakenWithoutItsTrailingSlash() {
  #expect(SettingForm.folderText(chosen: "/work/tapes/") == "/work/tapes")
  #expect(SettingForm.folderText(chosen: "/work/tapes") == "/work/tapes")
  #expect(SettingForm.folderText(chosen: "/") == "/")
}

@Test(arguments: ["0x10", "inf", "-inf", "nan", "infinity", "1_000", "1e", ".", "+", "1.2.3", "٣"])
func numberTextThatIsNoPlainDecimalStaysText(text: String) {
  #expect(SettingForm.value(fromText: text, kind: .number) == .text(text))
}

@Test(arguments: [
  ("10", 10.0), ("-2.5", -2.5), ("+3", 3.0), ("1.", 1.0), (".5", 0.5), ("1e3", 1000.0),
  ("2.5E-2", 0.025), (" 7 ", 7.0),
])
func plainDecimalTextIsANumber(text: String, number: Double) {
  #expect(SettingForm.value(fromText: text, kind: .number) == .number(number))
}

@Test func aStoredWordTheMenuNoLongerListsIsStale() throws {
  let scene = try spec("scene", "choice", ["choices": ["auto", "on"]])
  #expect(SettingForm.staleChoice(scene, .text("off")) == "off")
  #expect(SettingForm.staleChoice(scene, .text("on")) == nil)
  #expect(SettingForm.staleChoice(scene, nil) == nil)
  #expect(SettingForm.staleChoice(scene, .number(1)) == nil)
  // A choice listing no words has every stored word stale.
  let bare = try spec("scene", "choice")
  #expect(SettingForm.staleChoice(bare, .text("on")) == "on")
}
