import Foundation
import JavaScriptCore
import Testing

@testable import PageAppCore

// The script that hands a reply to the page: the JSON text travels as one string literal for
// `pageApp.receive` to parse, never as an object literal the engine reads (finding M2), so a
// `__proto__` key arrives as an own property and no character ends the literal early.

/// The argument `pageApp.receive` got when `script` ran in a fresh JavaScript context.
private func received(_ script: String) throws -> JSValue {
  let context = try #require(JSContext())
  context.evaluateScript("var got; var pageApp = { receive(m) { got = m; } };")
  context.evaluateScript(script)
  #expect(context.exception == nil)
  return try #require(context.objectForKeyedSubscript("got"))
}

@Test func theReplyArrivesAsTheSameJSONText() throws {
  let json = #"{"id":"r-1","reply":{"text":"a \"quote\", a \\ and </script>"}}"#
  let got = try received(receiveScript(json))
  #expect(got.isString)
  #expect(got.toString() == json)
}

@Test func aProtoKeyArrivesAsAnOwnPropertyOnceParsed() throws {
  let json = #"{"id":"r-1","ok":true,"reply":{"__proto__":{"polluted":true}}}"#
  let context = try #require(JSContext())
  context.evaluateScript(
    "var own, polluted; var pageApp = { receive(m) { var o = JSON.parse(m).reply;"
      + " own = Object.hasOwn(o, '__proto__'); polluted = o.polluted === true; } };")
  context.evaluateScript(receiveScript(json))
  #expect(context.exception == nil)
  #expect(context.objectForKeyedSubscript("own").toBool())
  #expect(!context.objectForKeyedSubscript("polluted").toBool())
}

@Test func controlCharactersAndLineSeparatorsAreEscaped() throws {
  let text = "a\nb\u{0}c\u{1F}d\u{2028}e\u{2029}f\té"
  let script = receiveScript(text)
  #expect(script == #"pageApp.receive("a\u000ab\u0000c\u001fd\u2028e\u2029f\u0009é");"#)
  #expect(try received(script).toString() == text)
}
