import Foundation
import Testing

@testable import PageAppCore

// Page-to-Swift messages, from the kit's fixtures: an allowlisted backend action, the eight
// native actions, and every way a message is refused.

/// Decode a body against the example settings.
private func decode(_ body: Any) throws -> Result<PageMessage, BridgeError> {
  decodeMessage(body, settings: try exampleSettings())
}

/// The refusal a body earns, or nil when it decodes.
private func refusal(_ body: Any) throws -> BridgeError? {
  if case .failure(let error) = try decode(body) { return error }
  return nil
}

@Test func theFillFixtureIsABackendMessage() throws {
  let message = try decode(try fixtureBody("fill.json")).get()
  guard case .backend(let id, let action, let request) = message else {
    Issue.record("not a backend message: \(message)")
    return
  }
  #expect(id == "r-17")
  #expect(action == "fill")
  let object = try JSONSerialization.jsonObject(with: request) as? [String: String]
  #expect(object == ["folder": "/path/My Crossword"])
}

@Test(arguments: [
  ("choose-folder.json", NativeAction.chooseFolder, "r-18"),
  ("choose-file.json", .chooseFile, "r-19"),
  ("save-file.json", .saveFile, "r-20"),
  ("reveal.json", .reveal, "r-21"),
  ("open-recent.json", .openRecent, "r-22"),
  ("cancel.json", .cancel, "r-23"),
  ("confirm.json", .confirm, "r-9"),
])
func eachNativeFixtureIsANativeMessage(file: String, expected: NativeAction, expectedID: String)
  throws
{
  let message = try decode(try fixtureBody(file)).get()
  guard case .native(let id, let action, _) = message else {
    Issue.record("not a native message: \(message)")
    return
  }
  #expect(id == expectedID)
  #expect(action == expected)
}

@Test func theBadIDFixtureIsABadMessage() throws {
  #expect(try refusal(try fixtureBody("bad-id.json")) == .badMessage(MessageRule.badID))
}

@Test(arguments: ["", "a/b", "caf\u{E9}", "\u{0661}23", String(repeating: "a", count: 65)])
func anIDOutsideThePatternIsABadMessage(_ id: String) throws {
  var body = try fixtureDictionary("fill.json")
  body["id"] = id
  #expect(try refusal(body) == .badMessage(MessageRule.badID))
}

@Test func anIDOfSixtyFourAllowedCharactersIsAccepted() throws {
  var body = try fixtureDictionary("fill.json")
  body["id"] = "Az09-" + String(repeating: "x", count: 59)
  #expect(try refusal(body) == nil)
}

@Test func anActionOutsideTheAllowlistIsUnknown() throws {
  var body = try fixtureDictionary("fill.json")
  body["action"] = "format-disk"
  #expect(try refusal(body) == .unknownAction("format-disk"))
}

@Test(arguments: ["id", "action", "request"])
func aMissingFieldIsABadMessage(_ key: String) throws {
  var body = try fixtureDictionary("fill.json")
  body.removeValue(forKey: key)
  #expect(try refusal(body) != nil)
  if case .badMessage = try refusal(body) {} else { Issue.record("not bad-message") }
}

@Test func aNonStringIDIsABadMessage() throws {
  var body = try fixtureDictionary("fill.json")
  body["id"] = 17
  #expect(try refusal(body) == .badMessage(MessageRule.badID))
}

@Test func aNonStringActionIsABadMessage() throws {
  var body = try fixtureDictionary("fill.json")
  body["action"] = ["fill"]
  #expect(try refusal(body) == .badMessage(MessageRule.badAction))
}

@Test func aRequestThatIsNotAnObjectIsABadMessage() throws {
  var body = try fixtureDictionary("fill.json")
  body["request"] = "folder"
  #expect(try refusal(body) == .badMessage(MessageRule.badRequest))
}

@Test func aBodyThatIsNotAnObjectIsABadMessage() throws {
  for body: Any in ["a string", [1, 2], 3] {
    #expect(try refusal(body) == .badMessage(MessageRule.notAnObject))
  }
}

@Test func aBodyThatIsNotJSONIsABadMessage() throws {
  var body = try fixtureDictionary("fill.json")
  body["request"] = ["when": Date()]
  #expect(try refusal(body) == .badMessage(MessageRule.notAnObject))
}

/// The fill fixture with its request padded so the encoded message is `size` bytes.
private func paddedFill(toEncodedSize size: Int) throws -> [String: Any] {
  var body = try fixtureDictionary("fill.json")
  body["request"] = ["folder": "/path/My Crossword", "pad": ""]
  let base = try #require(encodedSize(body))
  let pad = String(repeating: "a", count: size - base)
  body["request"] = ["folder": "/path/My Crossword", "pad": pad]
  #expect(encodedSize(body) == size)
  return body
}

@Test func aMessageExactlyAtTheCapIsAccepted() throws {
  #expect(try refusal(try paddedFill(toEncodedSize: MessageRule.maxBytes)) == nil)
}

@Test func aMessageOneByteOverTheCapIsABadMessage() throws {
  let body = try paddedFill(toEncodedSize: MessageRule.maxBytes + 1)
  #expect(try refusal(body) == .badMessage(MessageRule.oversize))
}

@Test func messageIDGivesBackOnlyAWellFormedID() throws {
  #expect(messageID(try fixtureBody("fill.json")) == "r-17")
  #expect(messageID(try fixtureBody("bad-id.json")) == nil)
  #expect(messageID(["id": 4]) == nil)
  #expect(messageID("r-17") == nil)
}

@Test func openFileDecodesAsANativeMessage() throws {
  let body: [String: Any] = [
    "id": "r-24", "action": "open-file", "request": ["path": "/tmp/config.toml"],
  ]
  let message = try decode(body).get()
  guard case .native(let id, let action, _) = message else {
    Issue.record("not a native message: \(message)")
    return
  }
  #expect(id == "r-24")
  #expect(action == .openFile)
}

@Test(arguments: [
  ("open-settings", NativeAction.openSettings, #"{"target":"sources"}"#),
  ("sync-window", .syncWindow, #"{"state":{"theme":"dark"}}"#),
])
func settingsWindowActionsRequireSettingsMenuEnabled(
  actionName: String, expected: NativeAction, requestJSON: String
) throws {
  let request = try #require(
    try JSONSerialization.jsonObject(with: Data(requestJSON.utf8)) as? [String: Any])
  let body: [String: Any] = ["id": "r-25", "action": actionName, "request": request]
  if case .failure(.native) = try decode(body) {
  } else {
    Issue.record("expected .native refusal when settings_menu is false")
  }
  let enabledData = Data(
    """
    {
      "name": "example-page",
      "display_name": "Example Page",
      "python": "/opt/venv/bin/python",
      "settings_menu": true,
      "actions": {
        "fill": {
          "command": ["{python}", "-m", "example", "--request", "{request}"],
          "timeout_seconds": 60,
          "cancelable": true
        }
      }
    }
    """.utf8)
  let enabled = try JSONDecoder().decode(AppSettings.self, from: enabledData)
  let message = try decodeMessage(body, settings: enabled).get()
  guard case .native(let id, let action, _) = message else {
    Issue.record("not a native message: \(message)")
    return
  }
  #expect(id == "r-25")
  #expect(action == expected)
}

@Test func filterDroppedPathsAcceptsMatchingExtensionsAndRejectsOthers() throws {
  let decision = filterDroppedPaths(
    ["/tmp/large-scanned-resume-8mb.PDF", "/tmp/draft.docx", "/tmp/archive.zip", "/tmp/README"],
    acceptExtensions: [".pdf", ".docx", ".txt"])
  #expect(decision.accepted == ["/tmp/large-scanned-resume-8mb.PDF", "/tmp/draft.docx"])
  #expect(
    decision.rejected == [
      RejectedDrop(path: "/tmp/archive.zip", reason: "unsupported file type .zip"),
      RejectedDrop(path: "/tmp/README", reason: "unsupported file type (no extension)"),
    ])
}

@Test func fileDroppedAndDropRejectedEventsShapeRawPathsCleanly() throws {
  let droppedJSON = shapeEvent(
    .fileDropped(paths: ["/tmp/large-scanned-resume-8mb.pdf"], source: .window))
  let dropped = try #require(
    try JSONSerialization.jsonObject(with: Data(droppedJSON.utf8)) as? [String: Any])
  #expect(dropped["type"] as? String == "fileDropped")
  #expect(dropped["event"] as? String == "file-dropped")
  #expect(dropped["paths"] as? [String] == ["/tmp/large-scanned-resume-8mb.pdf"])
  #expect(dropped["source"] as? String == "window")

  let rejectedJSON = shapeEvent(
    .dropRejected(path: "/tmp/archive.zip", reason: "unsupported file type .zip"))
  let rejected = try #require(
    try JSONSerialization.jsonObject(with: Data(rejectedJSON.utf8)) as? [String: Any])
  #expect(rejected["type"] as? String == "dropRejected")
  #expect(rejected["event"] as? String == "drop-rejected")
  #expect(rejected["path"] as? String == "/tmp/archive.zip")
  #expect(rejected["reason"] as? String == "unsupported file type .zip")
}
