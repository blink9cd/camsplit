import Foundation
import Testing

@testable import DockCore

// The main window's notice while a declared tool setting fails the Settings form's own check:
// which setting it names, and its words, built from the form's red line under that field.

/// A declaration of *kind*, keyed *key* and labeled *label*, with *extra* fields.
private func spec(
  _ key: String, _ label: String, _ kind: String, _ extra: [String: Any] = [:]
) throws -> SettingSpec {
  var fields: [String: Any] = ["key": key, "label": label, "group": "Output", "kind": kind]
  fields.merge(extra) { _, new in new }
  let data = try JSONSerialization.data(withJSONObject: fields)
  return try JSONDecoder().decode(SettingSpec.self, from: data)
}

/// A folder probe that finds every folder.
private func everyFolder(_ path: String) -> Bool { true }

/// A file probe that finds every file.
private func everyFile(_ path: String) -> Bool { true }

@Test func anAppDeclaringNoSettingsHasNoNotice() {
  #expect(
    SettingNotice.make([], values: [:], folderExists: everyFolder, fileExists: everyFile) == nil)
}

@Test func settingsThatAllPassHaveNoNotice() throws {
  let specs = [
    try spec("work", "Work folder", "folder", ["required": true]),
    try spec("quality", "Quality", "number", ["max": 51]),
  ]
  let values: [String: SettingValue] = ["work": .text("/w"), "quality": .number(23)]
  #expect(
    SettingNotice.make(specs, values: values, folderExists: everyFolder, fileExists: everyFile)
      == nil)
}

@Test func aRequiredSettingLeftBlankIsNamedWithTheFormsWords() throws {
  let specs = [try spec("work", "Work folder", "folder", ["required": true])]
  let notice = SettingNotice.make(
    specs, values: [:], folderExists: everyFolder, fileExists: everyFile)
  #expect(notice?.key == "work")
  #expect(notice?.text == "Work folder is required. Set it in Settings before dropping.")
  // Empty text is blank too, as the form reads it.
  let empty = SettingNotice.make(
    specs, values: ["work": .text("")], folderExists: everyFolder, fileExists: everyFile)
  #expect(empty?.key == "work")
}

@Test func aValueOutOfBoundsIsNamedWithItsReason() throws {
  let specs = [try spec("quality", "Quality", "number", ["max": 51])]
  let notice = SettingNotice.make(
    specs, values: ["quality": .number(60)], folderExists: everyFolder, fileExists: everyFile)
  #expect(notice?.text == "Quality must be at most 51. Set it in Settings before dropping.")
}

@Test func theFirstFailingSettingInDeclarationOrderIsNamed() throws {
  let specs = [
    try spec("gap", "Gap", "number", ["min": 0]),
    try spec("quality", "Quality", "number", ["max": 51]),
    try spec("work", "Work folder", "folder", ["required": true]),
  ]
  let values: [String: SettingValue] = ["gap": .number(1), "quality": .number(60)]
  let notice = SettingNotice.make(
    specs, values: values, folderExists: everyFolder, fileExists: everyFile)
  #expect(notice?.key == "quality")
}

@Test func aFolderThatDoesNotExistFailsAsTheFormSaysSo() throws {
  let specs = [try spec("work", "Work folder", "folder")]
  var asked: [String] = []
  let notice = SettingNotice.make(
    specs, values: ["work": .text("/gone")],
    folderExists: {
      asked.append($0)
      return false
    },
    fileExists: everyFile)
  #expect(
    notice?.text
      == "Work folder is not a folder that exists. Set it in Settings before dropping.")
  #expect(asked == ["/gone"])
  // A blank optional folder is never looked for, and passes.
  asked = []
  #expect(
    SettingNotice.make(
      specs, values: [:],
      folderExists: {
        asked.append($0)
        return false
      },
      fileExists: everyFile) == nil)
  #expect(asked.isEmpty)
}

@Test func aFileThatDoesNotExistFailsAsTheFormSaysSo() throws {
  let specs = [try spec("cookies", "Cookies file", "file")]
  var asked: [String] = []
  let notice = SettingNotice.make(
    specs, values: ["cookies": .text("/gone.txt")],
    folderExists: everyFolder,
    fileExists: {
      asked.append($0)
      return false
    })
  #expect(
    notice?.text
      == "Cookies file is not a file that exists. Set it in Settings before dropping.")
  #expect(asked == ["/gone.txt"])
  // A blank optional file is never looked for, and passes.
  asked = []
  #expect(
    SettingNotice.make(
      specs, values: [:],
      folderExists: everyFolder,
      fileExists: {
        asked.append($0)
        return false
      }) == nil)
  #expect(asked.isEmpty)
}

@Test func aLineEndingInAPeriodGetsNoSecondOne() {
  #expect(SettingNotice.sentence("Name is required") == "Name is required.")
  #expect(SettingNotice.sentence("Name is required.") == "Name is required.")
}

@Test func theButtonOpensSettingsWithAnEllipsis() {
  #expect(SettingNotice.buttonTitle == "Open Settings\u{2026}")
}

@Test func aStoredValueIsCheckedAsTheFormChecksItsText() throws {
  let work = try spec("work", "Work folder", "folder", ["required": true])
  #expect(
    SettingForm.reason(work, value: nil, folderExists: everyFolder, fileExists: everyFile)
      == "is required")
  #expect(
    SettingForm.reason(work, value: .text("w"), folderExists: everyFolder, fileExists: everyFile)
      == "must be a full path")
  #expect(
    SettingForm.reason(
      work, value: .text("/w"), folderExists: { _ in false }, fileExists: everyFile)
      == SettingCheck.missingFolderReason)
  #expect(
    SettingForm.reason(work, value: .text("/w"), folderExists: everyFolder, fileExists: everyFile)
      == nil)
}

@Test func theFormsLineIsTheLabelThenTheReason() throws {
  let work = try spec("work", "Work folder", "folder")
  #expect(SettingForm.line(work, reason: "is required") == "Work folder is required")
}
