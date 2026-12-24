import Foundation
import Testing

@testable import PageAppCore

// The text handed to `pageApp.receive`: a backend reply passed through only when it is one
// JSON object with `schema` 1; every other outcome a typed error with the stderr tail.

/// The backend envelope a successful run prints.
private let envelope = """
  {"schema": 1, "action": "fill", "exit": 0, "report": "ok \\/ done", "warnings": [],
   "result": {"round": 3, "ratio": 0.25}}
  """

/// An outcome with the given parts and the rest of a clean exit.
private func outcome(
  exit: Int32 = 0, stdout: String = envelope, stderr: String = "",
  timedOut: Bool = false, canceled: Bool = false, cap: Int = .max
) -> OutcomeFacts {
  OutcomeFacts(
    exit: exit, stdout: Data(stdout.utf8), stderrTail: stderr, timedOut: timedOut,
    canceled: canceled, timeoutSeconds: 900, outputCap: cap)
}

@Test func exitZeroWithTheEnvelopeIsPassedThrough() throws {
  let reply = try parsed(shapeReply(id: "r-17", outcome: outcome()))
  #expect(reply["id"] as? String == "r-17")
  #expect(reply["ok"] as? Bool == true)
  let body = try #require(reply["reply"] as? [String: Any])
  #expect(body["schema"] as? Int == 1)
  #expect(body["report"] as? String == "ok / done")
  let result = try #require(body["result"] as? [String: Any])
  #expect(result["round"] as? Int == 3)
  #expect(reply["error"] == nil)
}

@Test func aNonZeroExitWithTheEnvelopeIsStillPassedThrough() throws {
  // A backend's near miss and refusal travel inside the envelope's own `exit`.
  let reply = try parsed(shapeReply(id: "r-1", outcome: outcome(exit: 2)))
  #expect(reply["ok"] as? Bool == true)
}

@Test(arguments: [
  "Traceback (most recent call last):", "", "[1, 2]", #"{"schema": 2}"#, #"{"schema": true}"#,
  #"{"schema": "1"}"#, #"{"action": "fill"}"#, #"{"schema": 1} trailing"#,
])
func stdoutThatIsNotTheEnvelopeIsABackendErrorWithTheStderrTail(_ stdout: String) throws {
  let reply = shapeReply(id: "r-2", outcome: outcome(exit: 1, stdout: stdout, stderr: "boom"))
  #expect(try parsed(reply)["ok"] as? Bool == false)
  #expect(try parsed(reply)["id"] as? String == "r-2")
  let error = try errorObject(reply)
  #expect(error["kind"] as? String == "backend")
  #expect(error["detail"] as? String == "boom")
}

@Test func aBackendErrorWithNoStderrNamesTheExitStatus() throws {
  let reply = shapeReply(id: "r-3", outcome: outcome(exit: 3, stdout: "", stderr: "  \n"))
  #expect(try errorObject(reply)["detail"] as? String == ReplyText.noOutput(exit: 3))
  #expect(ReplyText.noOutput(exit: 3).contains("3"))
}

@Test func aTimeoutIsATimeoutErrorNamingTheLimit() throws {
  let reply = shapeReply(id: "r-4", outcome: outcome(stdout: "", timedOut: true))
  let error = try errorObject(reply)
  #expect(error["kind"] as? String == "timeout")
  #expect(error["detail"] as? String == BridgeError.timeout(900).detail)
  #expect(BridgeError.timeout(900).detail.contains("900-second"))
}

@Test func aCancelIsACanceledError() throws {
  let reply = shapeReply(id: "r-5", outcome: outcome(stdout: "", canceled: true))
  #expect(try errorObject(reply)["kind"] as? String == "canceled")
}

@Test func aCancelThatAlsoTimedOutIsReportedAsCanceled() throws {
  let reply = shapeReply(id: "r-6", outcome: outcome(timedOut: true, canceled: true))
  #expect(try errorObject(reply)["kind"] as? String == "canceled")
}

@Test(arguments: [
  (BridgeError.busy("fill"), "busy", "fill is running"),
  (.unknownAction("x"), "unknown-action", "no action named x"),
  (.badMessage("why"), "bad-message", "why"),
  (.timeout(0.5), "timeout", "stopped after its 0.5-second timeout"),
  (.canceled, "canceled", "stopped"),
  (.backend("tail"), "backend", "tail"),
  (.native("panel"), "native", "panel"),
])
func everyBridgeErrorShapesToItsKindAndDetail(error: BridgeError, kind: String, detail: String)
  throws
{
  let reply = shapeError(id: "r-7", error: error)
  let object = try parsed(reply)
  #expect(object["id"] as? String == "r-7")
  #expect(object["ok"] as? Bool == false)
  #expect(object.keys.sorted() == ["error", "id", "ok"])
  #expect(try errorObject(reply)["kind"] as? String == kind)
  #expect(try errorObject(reply)["detail"] as? String == detail)
}

@Test func anErrorForAMessageWithNoUsableIDCarriesANullID() throws {
  let reply = shapeError(id: nil, error: .badMessage(MessageRule.badID))
  #expect(try parsed(reply)["id"] is NSNull)
}

@Test func aNativeReplyCarriesAPathOrNull() throws {
  let chosen = try parsed(shapeNativeReply(id: "r-8", reply: .path("/path/A Folder")))
  #expect(chosen["ok"] as? Bool == true)
  #expect((chosen["reply"] as? [String: Any])?["path"] as? String == "/path/A Folder")
  let none = try parsed(shapeNativeReply(id: "r-9", reply: .path(nil)))
  #expect((none["reply"] as? [String: Any])?["path"] is NSNull)
  let done = try parsed(shapeNativeReply(id: "r-10", reply: .done))
  #expect((done["reply"] as? [String: Any])?.isEmpty == true)
}

@Test(arguments: [true, false])
func aConfirmReplyCarriesTheAnswer(_ confirmed: Bool) {
  let text = shapeNativeReply(id: "r-9", reply: .confirmed(confirmed))
  #expect(text == #"{"id":"r-9","ok":true,"reply":{"confirmed":\#(confirmed)}}"#)
}

@Test func theFixedMenuItemsAndOpenRecentAreReserved() {
  #expect(MenuItem.reservedIDs == ["new", "open", "open-recent", "close", "settings", "doctor"])
}

@Test(arguments: [
  (PageEvent.menu(item: MenuItem.new.rawValue), #"{"event":"menu","item":"new"}"#),
  (.menu(item: MenuItem.open.rawValue), #"{"event":"menu","item":"open"}"#),
  (.menu(item: MenuItem.close.rawValue), #"{"event":"menu","item":"close"}"#),
  (.menu(item: MenuItem.settings.rawValue), #"{"event":"menu","item":"settings"}"#),
  (
    .menu(item: MenuItem.doctor.rawValue, target: "preflight"),
    #"{"event":"menu","item":"doctor","target":"preflight"}"#
  ),
  (
    .menu(item: MenuItem.settings.rawValue, target: "sources"),
    #"{"event":"menu","item":"settings","target":"sources"}"#
  ),
  (.menu(item: "export-svg"), #"{"event":"menu","item":"export-svg"}"#),
  (.recentMissing(path: "/path/Gone"), #"{"event":"recent-missing","path":"/path/Gone"}"#),
  (
    .recentChosen(path: "/path/My Project"),
    #"{"event":"menu","item":"open-recent","path":"/path/My Project"}"#
  ),
  (
    .windowSync(stateJSON: Data(#"{"count":2,"theme":"dark"}"#.utf8)),
    #"{"event":"window-sync","state":{"count":2,"theme":"dark"}}"#
  ),
])
func eventsShapeToTheContractText(event: PageEvent, text: String) {
  #expect(shapeEvent(event) == text)
}

@Test func aWindowSyncEventWithInvalidStateJSONFallsBackToUnencodableError() throws {
  let reply = shapeEvent(.windowSync(stateJSON: Data("[]".utf8)))
  #expect(try parsed(reply)["id"] is NSNull)
  #expect(try errorObject(reply)["kind"] as? String == "backend")
  #expect(try errorObject(reply)["detail"] as? String == ReplyText.unencodable)
}

@Test func theReplyTextIsCompactSortedAndKeepsSlashes() {
  let text = shapeNativeReply(id: "r-11", reply: .path("/a/b"))
  #expect(text == #"{"id":"r-11","ok":true,"reply":{"path":"/a/b"}}"#)
}

@Test func anObjectJSONCannotHoldBecomesABackendErrorCarryingAValidID() throws {
  let reply = encodeJSON(["when": Date()], id: "r-12")
  #expect(
    reply == #"{"error":{"detail":"the reply could not be encoded","kind":"backend"},"#
      + #""id":"r-12","ok":false}"#)
  let object = try parsed(reply)
  #expect(object["id"] as? String == "r-12")
  #expect(object["ok"] as? Bool == false)
  #expect(try errorObject(reply)["kind"] as? String == "backend")
  #expect(try errorObject(reply)["detail"] as? String == ReplyText.unencodable)
}

@Test(arguments: [nil, "bad id\"", ""] as [String?])
func anUnencodableReplyCarriesANullIDWhenTheIDIsNotWellFormed(_ id: String?) throws {
  let reply = encodeJSON(["when": Date()], id: id)
  #expect(try parsed(reply)["id"] is NSNull)
  #expect(try errorObject(reply)["kind"] as? String == "backend")
}

// Output that reached the runner's cap was cut there, so its envelope cannot parse; the
// detail says the reply was too large rather than that none was printed (finding M3).

@Test func outputCutAtTheCapIsAReplyTooLargeError() throws {
  let cut = String(envelope.prefix(16))
  let reply = shapeReply(id: "r-1", outcome: outcome(stdout: cut, stderr: "a warning", cap: 16))
  #expect(
    try errorObject(reply)["detail"] as? String
      == "the reply is larger than 16 bytes, the most the app reads")
}

@Test func aCapOfWholeMebibytesIsNamedInMebibytes() throws {
  let cap = 1 << 20
  let cut = String(repeating: "{", count: cap)
  let reply = shapeReply(id: "r-1", outcome: outcome(stdout: cut, cap: cap))
  #expect(
    try errorObject(reply)["detail"] as? String
      == "the reply is larger than 1 MiB, the most the app reads")
}

@Test func anEnvelopeThatExactlyFillsTheCapStillPassesThrough() throws {
  let reply = try parsed(
    shapeReply(id: "r-1", outcome: outcome(cap: Data(envelope.utf8).count)))
  #expect(reply["ok"] as? Bool == true)
}

@Test func shortOutputThatIsNoEnvelopeIsNotCalledTooLarge() throws {
  let reply = shapeReply(id: "r-1", outcome: outcome(exit: 3, stdout: "oops", cap: 16))
  #expect(try errorObject(reply)["detail"] as? String == ReplyText.noOutput(exit: 3))
}
