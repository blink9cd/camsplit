import Foundation
import Testing

@testable import PageAppCore

// A native action's request, typed for the live layer: the fields the contract names, and a
// `native` error for anything else.

/// The request bytes of a fixture's message.
private func requestData(_ file: String) throws -> Data {
  let body = try fixtureDictionary(file)
  return try JSONSerialization.data(withJSONObject: try #require(body["request"]))
}

@Test(arguments: [
  ("choose-folder.json", NativeAction.chooseFolder, NativeRequest.chooseFolder),
  ("choose-file.json", .chooseFile, .chooseFile(extensions: ["json", "txt"])),
  (
    "save-file.json", .saveFile,
    .saveFile(
      source: "/path/My Crossword/rounds/001/preview.svg", suggestedName: "crossword.svg")
  ),
  ("reveal.json", .reveal, .reveal(path: "/path/My Crossword")),
  ("open-recent.json", .openRecent, .openRecent(path: "/path/My Crossword")),
  ("cancel.json", .cancel, .cancel),
])
func eachNativeFixtureDecodesToItsTypedRequest(
  file: String, action: NativeAction, expected: NativeRequest
) throws {
  #expect(NativeRequest.decode(action, request: try requestData(file)) == .success(expected))
}

@Test func chooseFileWithNoExtensionsTakesAnyFile() {
  let decoded = NativeRequest.decode(.chooseFile, request: Data("{}".utf8))
  #expect(decoded == .success(.chooseFile(extensions: [])))
}

@Test(arguments: [
  "", ".", ".pdf", "PDF", "Pdf", "a/b", "a.b", "a-b", "a_b", "é",
  String(repeating: "a", count: 17),
])
func chooseFileRefusesMalformedExtensions(_ ext: String) throws {
  let data = try JSONSerialization.data(withJSONObject: ["extensions": [ext]])
  let decoded = NativeRequest.decode(.chooseFile, request: data)
  #expect(decoded == .failure(.native(NativeRequest.chooseFileExtensionsProblem)))
}

@Test func saveFileAcceptsValidSuggestedNameUpToLimit() throws {
  let exactMax = String(repeating: "a", count: 255)
  let data = try JSONSerialization.data(
    withJSONObject: ["source": "/tmp/a.pdf", "suggested_name": exactMax])
  let decoded = NativeRequest.decode(.saveFile, request: data)
  #expect(decoded == .success(.saveFile(source: "/tmp/a.pdf", suggestedName: exactMax)))

  let exactMaxUTF8 = String(repeating: "é", count: 127) + "a"
  #expect(exactMaxUTF8.utf8.count == 255)
  let utf8Data = try JSONSerialization.data(
    withJSONObject: ["source": "/tmp/a.pdf", "suggested_name": exactMaxUTF8])
  let decodedUTF8 = NativeRequest.decode(.saveFile, request: utf8Data)
  #expect(decodedUTF8 == .success(.saveFile(source: "/tmp/a.pdf", suggestedName: exactMaxUTF8)))
}

@Test(arguments: [
  "",
  ".",
  "..",
  String(repeating: "a", count: 256),
  String(repeating: "é", count: 128),
  "sub/file.pdf",
  "sub\\file.pdf",
  "bad\tname.pdf",
  "bad\nname.pdf",
  "bad\u{0}name.pdf",
])
func saveFileRefusesUnsafeSuggestedName(_ name: String) throws {
  let data = try JSONSerialization.data(
    withJSONObject: ["source": "/tmp/a.pdf", "suggested_name": name])
  let decoded = NativeRequest.decode(.saveFile, request: data)
  #expect(decoded == .failure(.native(NativeRequest.suggestedNameProblem)))
}

@Test(arguments: formatScalars)
func saveFileRefusesFormatScalarInSuggestedName(_ scalar: String) throws {
  let data = try JSONSerialization.data(
    withJSONObject: ["source": "/tmp/a.pdf", "suggested_name": "a\(scalar)b.pdf"])
  let decoded = NativeRequest.decode(.saveFile, request: data)
  #expect(decoded == .failure(.native(NativeRequest.suggestedNameProblem)))
}

@Test func chooseFileSupportsDirectoriesOption() {
  let both = NativeRequest.decode(
    .chooseFile, request: Data(#"{"extensions": ["zip"], "directories": true}"#.utf8))
  #expect(both == .success(.chooseFileOrDirectory(extensions: ["zip"])))

  let anyBoth = NativeRequest.decode(.chooseFile, request: Data(#"{"directories": true}"#.utf8))
  #expect(anyBoth == .success(.chooseFileOrDirectory(extensions: [])))

  let explicitFalse = NativeRequest.decode(
    .chooseFile, request: Data(#"{"extensions": ["zip"], "directories": false}"#.utf8))
  #expect(explicitFalse == .success(.chooseFile(extensions: ["zip"])))

  let badType = NativeRequest.decode(
    .chooseFile, request: Data(#"{"extensions": ["zip"], "directories": "yes"}"#.utf8))
  #expect(badType == .failure(.native(NativeRequest.badRequest(.chooseFile))))
}

@Test(arguments: [
  (NativeAction.chooseFile, #"{"extensions": "json"}"#),
  (.saveFile, #"{"source": "/a"}"#),
  (.reveal, #"{}"#),
  (.openRecent, #"{"path": 3}"#),
  (.reveal, #"[]"#),
])
func aNativeRequestMissingItsFieldsIsANativeError(action: NativeAction, text: String) {
  let decoded = NativeRequest.decode(action, request: Data(text.utf8))
  #expect(decoded == .failure(.native(NativeRequest.badRequest(action))))
}

// `confirm`: a warning sheet's words, each within its limit, or a `native` error and no
// sheet.

@Test func theConfirmFixtureDecodesToItsWords() throws {
  let decoded = NativeRequest.decode(.confirm, request: try requestData("confirm.json"))
  let expected = ConfirmRequest(
    title: "Hand over the Goodreads import files?",
    message: "goodreads-001.csv: 9 rows\n\nThe upload cannot be undone.",
    confirm: "Hand Over Files")
  #expect(decoded == .success(.confirm(expected)))
}

@Test func theTooLongConfirmFixtureIsANativeError() throws {
  let decoded = NativeRequest.decode(.confirm, request: try requestData("confirm-too-long.json"))
  #expect(decoded == .failure(.native(ConfirmRequest.titleProblem)))
}

/// A confirm request's bytes with the given words.
private func confirmData(title: String, message: String, confirm: String) throws -> Data {
  try JSONSerialization.data(
    withJSONObject: ["title": title, "message": message, "confirm": confirm])
}

/// What decoding a confirm request with the given words gives.
private func decodeConfirm(
  title: String = "T", message: String = "M", confirm: String = "Go"
) throws -> Result<NativeRequest, BridgeError> {
  NativeRequest.decode(
    .confirm, request: try confirmData(title: title, message: message, confirm: confirm))
}

/// Format characters (category Cf) that can hide or reorder a sheet's words: zero-width
/// ones, the bidirectional marks, embeddings and overrides, and the isolates.
let formatScalars = [
  "\u{200B}", "\u{200D}", "\u{200F}", "\u{202A}", "\u{202E}", "\u{2066}", "\u{2069}",
  "\u{FEFF}",
]

@Test(arguments: formatScalars)
func aConfirmHoldingAFormatCharacterIsANativeError(_ scalar: String) throws {
  #expect(
    try decodeConfirm(title: "a\(scalar)b")
      == .failure(.native(ConfirmRequest.titleProblem)))
  #expect(
    try decodeConfirm(message: "c\(scalar)d")
      == .failure(.native(ConfirmRequest.messageProblem)))
  #expect(
    try decodeConfirm(confirm: "e\(scalar)f")
      == .failure(.native(ConfirmRequest.confirmProblem)))
}

@Test func eachConfirmLimitIsInclusive() throws {
  let decoded = try decodeConfirm(
    title: String(repeating: "é", count: 120), message: String(repeating: "m", count: 2000),
    confirm: String(repeating: "c", count: 40))
  #expect((try? decoded.get()) != nil)
}

@Test(arguments: ["", String(repeating: "t", count: 121), "tab\there", "new\nline"])
func aConfirmTitleOutsideItsLimitsIsANativeError(_ title: String) throws {
  #expect(try decodeConfirm(title: title) == .failure(.native(ConfirmRequest.titleProblem)))
}

@Test(arguments: ["", String(repeating: "m", count: 2001), "tab\there", "bell\u{7}", "cr\r\n"])
func aConfirmMessageOutsideItsLimitsIsANativeError(_ message: String) throws {
  #expect(
    try decodeConfirm(message: message) == .failure(.native(ConfirmRequest.messageProblem)))
}

@Test(arguments: ["", String(repeating: "c", count: 41), "Go\n"])
func aConfirmButtonOutsideItsLimitsIsANativeError(_ confirm: String) throws {
  #expect(
    try decodeConfirm(confirm: confirm) == .failure(.native(ConfirmRequest.confirmProblem)))
}

@Test(arguments: [
  #"{"title": "T", "message": "M"}"#, #"{"title": 1, "message": "M", "confirm": "C"}"#,
])
func aConfirmRequestMissingItsFieldsIsANativeError(_ text: String) {
  let decoded = NativeRequest.decode(.confirm, request: Data(text.utf8))
  #expect(decoded == .failure(.native(NativeRequest.badRequest(.confirm))))
}

@Test(arguments: [(UInt16(36), true), (76, true), (53, true), (49, false), (14, false)])
func onlyReturnEnterAndEscapeAnswerTheConfirmSheetsCancel(code: UInt16, cancels: Bool) {
  #expect(confirmSheetCancels(keyCode: code, modified: false) == cancels)
  #expect(!confirmSheetCancels(keyCode: code, modified: true))
}

@Test func aConfirmRequestOutsideItsLimitsCannotBeDecodedAtAll() throws {
  let data = try confirmData(title: "", message: "M", confirm: "Go")
  #expect(throws: (any Error).self) { try JSONDecoder().decode(ConfirmRequest.self, from: data) }
}

@Test func aConfirmRequestWithinItsLimitsDecodesDirectly() throws {
  let data = try confirmData(title: "T", message: "line\nbreak", confirm: "Go")
  let decoded = try JSONDecoder().decode(ConfirmRequest.self, from: data)
  #expect(decoded == ConfirmRequest(title: "T", message: "line\nbreak", confirm: "Go"))
}

@Test func confirmJSONThatIsNotJSONIsTheBadRequestError() {
  let decoded = NativeRequest.decode(.confirm, request: Data("{".utf8))
  #expect(decoded == .failure(.native(NativeRequest.badRequest(.confirm))))
}

// `open-file`: decode path and enforce pure path/extension/mode safety policy.

@Test func openFileDecodesPathAndRefusesMissingOrWrongType() {
  let decoded = NativeRequest.decode(
    .openFile, request: Data(#"{"path": "/tmp/config.toml"}"#.utf8))
  #expect(decoded == .success(.openFile(path: "/tmp/config.toml")))
  let missing = NativeRequest.decode(.openFile, request: Data("{}".utf8))
  #expect(missing == .failure(.native(NativeRequest.badRequest(.openFile))))
  let wrongType = NativeRequest.decode(.openFile, request: Data(#"{"path": 42}"#.utf8))
  #expect(wrongType == .failure(.native(NativeRequest.badRequest(.openFile))))
}

@Test func openFileInputValidationEnforcesAllowlistAndAbsolutePlainPath() {
  #expect(OpenFilePolicy.validateInputPath("/tmp/a.toml", allowedExtensions: []) != nil)
  #expect(OpenFilePolicy.validateInputPath("", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("a.toml", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("./a.toml", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("/", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("/tmp/a.toml/", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("/tmp/a\u{0}.toml", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("/tmp/a\n.toml", allowedExtensions: [".toml"]) != nil)
  #expect(OpenFilePolicy.validateInputPath("/tmp/a\t.toml", allowedExtensions: [".toml"]) != nil)
  for scalar in formatScalars {
    #expect(
      OpenFilePolicy.validateInputPath("/tmp/a\(scalar).toml", allowedExtensions: [".toml"]) != nil)
  }
  #expect(OpenFilePolicy.validateInputPath("/tmp/a.toml", allowedExtensions: [".toml"]) == nil)
}

@Test func openFileResolvedValidationAcceptsAllowedExtensions() {
  let allow = [".toml", ".k"]
  let valid = ResolvedFileFacts(
    path: "/tmp/a.toml", isRegularFile: true, mode: 0o644, isExecutableByAccess: false,
    isFilePackage: false, isAliasFile: false)
  #expect(OpenFilePolicy.validateResolved(valid, allowedExtensions: allow) == nil)
  let upper = ResolvedFileFacts(
    path: "/tmp/a.TOML", isRegularFile: true, mode: 0o600, isExecutableByAccess: false,
    isFilePackage: false, isAliasFile: false)
  #expect(OpenFilePolicy.validateResolved(upper, allowedExtensions: allow) == nil)
}

@Test func openFileResolvedValidationRefusesUnsafeFilesWithoutLeakingPath() throws {
  let allow = [".toml", ".k"]
  let refusedCases = [
    ResolvedFileFacts(
      path: "/tmp/secret-slash.toml/", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-nonreg.toml", isRegularFile: false, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-alias.toml", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: true),
    ResolvedFileFacts(
      path: "/tmp/secret-wrong.sh", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/.toml", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-kelvin.\u{212A}", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-nonascii.t\u{00E9}", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-pkg.toml", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: false, isFilePackage: true, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-uexec.toml", isRegularFile: true, mode: 0o744,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-gexec.toml", isRegularFile: true, mode: 0o654,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-oexec.toml", isRegularFile: true, mode: 0o645,
      isExecutableByAccess: false, isFilePackage: false, isAliasFile: false),
    ResolvedFileFacts(
      path: "/tmp/secret-access.toml", isRegularFile: true, mode: 0o644,
      isExecutableByAccess: true, isFilePackage: false, isAliasFile: false),
  ]
  for facts in refusedCases {
    let message = try #require(OpenFilePolicy.validateResolved(facts, allowedExtensions: allow))
    #expect(!message.contains(facts.path))
  }
}

// `open-settings`: optional target (null or string, <= 64 scalars, no Cc/Cf), no unknown keys.

@Test func openSettingsDecodesAbsentNullAndValidTargets() {
  #expect(
    NativeRequest.decode(.openSettings, request: Data("{}".utf8))
      == .success(.openSettings(target: nil)))
  #expect(
    NativeRequest.decode(.openSettings, request: Data(#"{"target": null}"#.utf8))
      == .success(.openSettings(target: nil)))
  #expect(
    NativeRequest.decode(.openSettings, request: Data(#"{"target": "sources"}"#.utf8))
      == .success(.openSettings(target: "sources")))
  let exactMax = String(repeating: "a", count: 64)
  #expect(
    NativeRequest.decode(.openSettings, request: Data(#"{"target": "\#(exactMax)"}"#.utf8))
      == .success(.openSettings(target: exactMax)))
}

@Test func openSettingsRefusesUnknownKeysWrongTypeOversizeAndControlOrFormatScalars() throws {
  let badPayloads = [
    "[]",
    #"{"extra": 1}"#,
    #"{"target": "ok", "extra": 1}"#,
    #"{"target": 42}"#,
    #"{"target": "\#(String(repeating: "a", count: 65))"}"#,
    #"{"target": "bad\ttarget"}"#,
    #"{"target": "bad\ntarget"}"#,
  ]
  for payload in badPayloads {
    if case .failure(.native) = NativeRequest.decode(.openSettings, request: Data(payload.utf8)) {
    } else {
      Issue.record("expected .native refusal for \(payload)")
    }
  }
  for scalar in formatScalars {
    let data = try JSONSerialization.data(withJSONObject: ["target": "a\(scalar)b"])
    if case .failure(.native) = NativeRequest.decode(.openSettings, request: data) {
    } else {
      Issue.record("expected .native refusal for format scalar")
    }
  }
}

// `sync-window`: required JSON object `state`, serialized UTF-8 <= 262,144 bytes, no unknown keys.

@Test func syncWindowDecodesValidStateObjectAndEnforcesExactSizeCap() throws {
  let decoded = NativeRequest.decode(
    .syncWindow, request: Data(#"{"state": {"b": 2, "a": 1}}"#.utf8))
  #expect(decoded == .success(.syncWindow(state: Data(#"{"a":1,"b":2}"#.utf8))))

  let empty = NativeRequest.decode(.syncWindow, request: Data(#"{"state": {}}"#.utf8))
  #expect(empty == .success(.syncWindow(state: Data("{}".utf8))))

  let base = Data(#"{"p":""}"#.utf8).count
  let projectPad = String(repeating: "x", count: 131_072 - base)
  let projectReq = try JSONSerialization.data(withJSONObject: ["state": ["p": projectPad]])
  #expect(
    NativeRequest.decode(.syncWindow, request: projectReq)
      == .success(.syncWindow(state: Data(#"{"p":"\#(projectPad)"}"#.utf8))))

  let exactPad = String(repeating: "x", count: 262_144 - base)
  let exactReq = try JSONSerialization.data(withJSONObject: ["state": ["p": exactPad]])
  #expect(
    NativeRequest.decode(.syncWindow, request: exactReq)
      == .success(.syncWindow(state: Data(#"{"p":"\#(exactPad)"}"#.utf8))))

  let overPad = String(repeating: "x", count: 262_145 - base)
  let overReq = try JSONSerialization.data(withJSONObject: ["state": ["p": overPad]])
  #expect(
    NativeRequest.decode(.syncWindow, request: overReq)
      == .failure(.native("the sync-window state is larger than 262144 bytes")))
}

@Test(arguments: [
  "[]",
  "{}",
  #"{"state": [1, 2]}"#,
  #"{"state": "text"}"#,
  #"{"state": null}"#,
  #"{"state": {}, "extra": true}"#,
])
func syncWindowRefusesMissingWrongTypeOrUnknownKeys(_ payload: String) {
  if case .failure(.native) = NativeRequest.decode(.syncWindow, request: Data(payload.utf8)) {
  } else {
    Issue.record("expected .native refusal for \(payload)")
  }
}
