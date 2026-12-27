import Foundation
import Testing

@testable import PageAppCore

// The baked `page-app.json`: snake_case keys, read explicitly; native action names reserved;
// each command template holding `{python}` and `{request}` exactly once, as whole elements.

@Test func theBakedSettingsDecodeWithTheirSnakeCaseKeys() throws {
  let settings = try exampleSettings()
  #expect(settings.name == "example-tool")
  #expect(settings.displayName == "Example Tool")
  #expect(settings.python == "/opt/example/bin/python3")
  let fill = try #require(settings.actions["fill"])
  #expect(fill.command.first == "{python}")
  #expect(fill.timeoutSeconds == 900)
  #expect(fill.cancelable)
}

/// Settings text with one action whose fields are given.
private func oneAction(
  _ name: String = "fill", command: String = #"["{python}", "/x.py", "{request}"]"#,
  timeout: String = "30"
) -> String {
  """
  {"name": "t", "display_name": "T", "python": "/p",
   "actions": {"\(name)": {"command": \(command), "timeout_seconds": \(timeout),
                           "cancelable": false}}}
  """
}

@Test func aSettingsFileMeetingEveryRuleDecodes() throws {
  #expect(try decodeSettings(oneAction()).actions["fill"]?.cancelable == false)
}

@Test(arguments: NativeAction.allCases)
func aNativeActionNameCanNeverBeABackendAction(_ native: NativeAction) {
  #expect(throws: DecodingError.self) { try decodeSettings(oneAction(native.rawValue)) }
}

@Test(arguments: [
  #"[]"#,
  #"["/x.py", "{request}"]"#,
  #"["{python}", "/x.py"]"#,
  #"["{python}", "{python}", "{request}"]"#,
  #"["{python}", "{request}", "{request}"]"#,
  #"["{python}", "--request={request}", "{request}"]"#,
  #"["{python}x", "{python}", "{request}"]"#,
])
func aCommandTemplateWithoutEachPlaceholderOnceAsAWholeElementIsRefused(_ command: String) {
  #expect(throws: DecodingError.self) { try decodeSettings(oneAction(command: command)) }
}

@Test(arguments: ["0", "-5"])
func aTimeoutThatIsNotPositiveIsRefused(_ timeout: String) {
  #expect(throws: DecodingError.self) { try decodeSettings(oneAction(timeout: timeout)) }
}

@Test func aMissingKeyIsRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(#"{"name": "t", "python": "/p", "actions": {}}"#)
  }
}

// `menu_items`: the File menu items a client declares, decoded and checked at launch, so a
// malformed list never reaches the menu.

/// Settings text with `menuItems` as the `menu_items` value (absent when nil).
private func withMenu(_ menuItems: String?) -> String {
  let menu = menuItems.map { #", "menu_items": \#($0)"# } ?? ""
  return #"{"name": "t", "display_name": "T", "python": "/p", "actions": {}\#(menu)}"#
}

/// One `menu_items` entry as JSON text.
private func entry(_ item: String, title: String = "Export SVG…", key: String = "e") -> String {
  #"{"item": "\#(item)", "title": "\#(title)", "key": "\#(key)"}"#
}

@Test func settingsWithoutMenuItemsDeclareNone() throws {
  #expect(try decodeSettings(withMenu(nil)).menuItems.isEmpty)
  #expect(try exampleSettings().menuItems.isEmpty)
}

@Test func declaredMenuItemsDecodeInOrder() throws {
  let settings = try decodeSettings(
    withMenu("[\(entry("export-svg")), \(entry("a1", title: "Plain", key: ""))]"))
  #expect(
    settings.menuItems == [
      MenuItemSpec(item: "export-svg", title: "Export SVG…", key: "e"),
      MenuItemSpec(item: "a1", title: "Plain", key: ""),
    ])
}

@Test func eightMenuItemsDecodeAndANinthIsRefused() throws {
  let eight = (0..<8).map { entry("item-\($0)", key: "") }
  #expect(try decodeSettings(withMenu("[\(eight.joined(separator: ","))]")).menuItems.count == 8)
  let nine = (0..<9).map { entry("item-\($0)", key: "") }
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(nine.joined(separator: ","))]"))
  }
}

@Test func aRepeatedMenuItemIDIsRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("same")), \(entry("same", title: "Other"))]"))
  }
}

@Test func twoMenuItemsSharingAKeyAreRefusedButTwoWithNoKeyDecode() throws {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("one")), \(entry("two"))]"))
  }
  let keyless = "[\(entry("one", key: "")), \(entry("two", key: ""))]"
  #expect(try decodeSettings(withMenu(keyless)).menuItems.count == 2)
}

@Test(arguments: [
  "new", "open", "open-recent", "close", "settings", "", "Export", "1st", "-x", "export_svg", "é",
  String(repeating: "a", count: 33),
])
func aMenuItemIDOutsideTheRulesIsRefused(_ item: String) {
  #expect(throws: DecodingError.self) { try decodeSettings(withMenu("[\(entry(item))]")) }
}

@Test func aMenuItemIDOfThirtyTwoCharactersDecodes() throws {
  let item = "a" + String(repeating: "-", count: 31)
  #expect(try decodeSettings(withMenu("[\(entry(item))]")).menuItems.first?.item == item)
}

@Test(arguments: [
  "", String(repeating: "x", count: 41), #"tab\there"#, #"line\nbreak"#, #"del\u007f"#,
])
func aMenuItemTitleOutsideTheRulesIsRefused(_ title: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("x", title: title))]"))
  }
}

@Test(arguments: [#"Export\u200dSVG"#, #"Export\u202eGVS"#, #"Export\u2066SVG"#])
func aMenuItemTitleHoldingAFormatCharacterIsRefused(_ title: String) {
  // Category Cf, as a control character is refused: each can hide or reorder words.
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("x", title: title))]"))
  }
}

@Test func aMenuItemTitleOfFortyCharactersDecodes() throws {
  let title = String(repeating: "é", count: 40)
  #expect(try decodeSettings(withMenu("[\(entry("x", title: title))]")).menuItems.count == 1)
}

@Test(arguments: ["E", "ee", "1", "é", " "])
func aMenuItemKeyOutsideTheRulesIsRefused(_ key: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("x", key: key))]"))
  }
}

@Test(arguments: [#"{}"#, #"[{"item": "x", "title": "T"}]"#, #"[3]"#])
func aMenuItemsValueOfTheWrongShapeIsRefused(_ value: String) {
  #expect(throws: DecodingError.self) { try decodeSettings(withMenu(value)) }
}

@Test(arguments: MenuItemSpec.fixedKeys)
func aMenuItemKeyAFixedMenuAlreadyUsesIsRefused(_ key: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withMenu("[\(entry("x", key: key))]"))
  }
}

@Test func everyLetterNoFixedMenuUsesDecodesAsAKey() throws {
  let free = "abcdefghijklmnopqrstuvwxyz".map(String.init).filter {
    !MenuItemSpec.fixedKeys.contains($0)
  }
  for key in free {
    #expect(try decodeSettings(withMenu("[\(entry("x", key: key))]")).menuItems.first?.key == key)
  }
}

// `settings_menu` and `open_file_extensions`: optional keys, defaulted when absent and
// validated at launch.

/// Settings text with extra top-level JSON fields appended.
private func withExtra(_ extra: String) -> String {
  #"{"name": "t", "display_name": "T", "python": "/p", "actions": {}, \#(extra)}"#
}

@Test func settingsMenuDefaultsToFalseAndDecodesBooleans() throws {
  #expect(try decodeSettings(withMenu(nil)).settingsMenu == false)
  #expect(try decodeSettings(withExtra(#""settings_menu": true"#)).settingsMenu == true)
  #expect(try decodeSettings(withExtra(#""settings_menu": false"#)).settingsMenu == false)
}

@Test(arguments: ["1", "0", #""true""#, "[]", "{}"])
func settingsMenuOfNonBoolTypeIsRefused(_ value: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""settings_menu": \#(value)"#))
  }
}

@Test func openFileExtensionsDefaultsToEmptyAndDecodesValidList() throws {
  #expect(try decodeSettings(withMenu(nil)).openFileExtensions.isEmpty)
  let maxExt = "." + String(repeating: "z", count: 16)
  let list = #"["\#(".toml")", ".json", ".txt2", ".a", "\#(maxExt)"]"#
  let settings = try decodeSettings(withExtra(#""open_file_extensions": \#(list)"#))
  #expect(settings.openFileExtensions == [".toml", ".json", ".txt2", ".a", maxExt])
}

@Test func sixteenOpenFileExtensionsDecodeAndSeventeenAreRefused() throws {
  let sixteen = (0..<16).map { #"".e\#($0)""# }.joined(separator: ",")
  #expect(
    try decodeSettings(withExtra(#""open_file_extensions": [\#(sixteen)]"#)).openFileExtensions
      .count == 16)
  let seventeen = (0..<17).map { #"".e\#($0)""# }.joined(separator: ",")
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""open_file_extensions": [\#(seventeen)]"#))
  }
}

@Test func duplicateOpenFileExtensionsAreRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""open_file_extensions": [".toml", ".toml"]"#))
  }
}

@Test(arguments: [
  "", ".", "toml", ".TOML", ".Toml", "..toml", ".tar.gz", ".to-ml", ".to_ml", ".é",
  "." + String(repeating: "a", count: 17),
])
func malformedOpenFileExtensionIsRefused(_ ext: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""open_file_extensions": ["\#(ext)"]"#))
  }
}

@Test(arguments: [#"".toml""#, "{}", "true", "[1]"])
func openFileExtensionsOfWrongShapeIsRefused(_ value: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""open_file_extensions": \#(value)"#))
  }
}

@Test(arguments: AppSettings.deniedOpenFileExtensions)
func deniedOpenFileExtensionIsRefused(_ ext: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""open_file_extensions": ["\#(ext)"]"#))
  }
}

@Test func documentKindAndAcceptExtensionsDecodeForFileDocuments() throws {
  let defaults = try decodeSettings(withMenu(nil))
  #expect(defaults.documentKind == "folder")
  #expect(defaults.newTitle == "New")
  #expect(defaults.acceptExtensions.isEmpty)

  let fileDoc = try decodeSettings(
    withExtra(
      #""document_kind": "file", "new_title": "Open Resume", "accept_extensions": [".pdf", ".docx", ".txt"]"#
    ))
  #expect(fileDoc.documentKind == "file")
  #expect(fileDoc.newTitle == "Open Resume")
  #expect(fileDoc.acceptExtensions == [".pdf", ".docx", ".txt"])
}

@Test(arguments: [
  "", String(repeating: "x", count: 41), #"tab\there"#, #"line\nbreak"#, #"bad\u202etitle"#,
])
func malformedNewTitleIsRefused(_ title: String) {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""new_title": "\#(title)""#))
  }
}

@Test func fileDocumentKindWithoutAcceptExtensionsIsRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""document_kind": "file""#))
  }
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""document_kind": "file", "accept_extensions": []"#))
  }
}

@Test func unknownDocumentKindOrMalformedAcceptExtensionsAreRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""document_kind": "archive""#))
  }
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""accept_extensions": [".PDF"]"#))
  }
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""accept_extensions": [".pdf", ".pdf"]"#))
  }
  let seventeen = (0..<17).map { #"".e\#($0)""# }.joined(separator: ",")
  #expect(throws: DecodingError.self) {
    try decodeSettings(withExtra(#""accept_extensions": [\#(seventeen)]"#))
  }
}
