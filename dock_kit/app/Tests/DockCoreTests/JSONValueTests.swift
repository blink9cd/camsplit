import Foundation
import Testing

@testable import DockCore

// The whole-JSON value the record is read through, and how a value reads as text.

/// A JSON text decoded as a value; a failure fails the test.
private func value(_ text: String) throws -> JSONValue {
  try JSONDecoder().decode(JSONValue.self, from: json(text))
}

@Test func everyKindDecodes() throws {
  let decoded = try value(#"{"a": [null, true, 2, "x", {"b": false}]}"#)
  #expect(
    decoded
      == .object([
        "a": .array([.null, .bool(true), .number(2), .string("x"), .object(["b": .bool(false)])])
      ]))
}

@Test func aDottedPathWalksObjectsOnly() throws {
  let decoded = try value(#"{"after": {"check": {"flags": ["x"]}}, "gone": null, "list": [1]}"#)
  #expect(decoded.value(at: "after.check.flags") == .array([.string("x")]))
  #expect(decoded.value(at: "gone") == .null)
  #expect(decoded.value(at: "gone.status") == nil)
  #expect(decoded.value(at: "list.0") == nil)
  #expect(decoded.value(at: "missing") == nil)
}

@Test func eachKindReadsAsOneLine() {
  #expect(JSONValue.null.shown == "null")
  #expect(JSONValue.bool(false).shown == "false")
  #expect(JSONValue.number(-3).shown == "-3")
  #expect(JSONValue.number(0.25).shown == "0.25")
  #expect(JSONValue.array([.number(1), .string("a")]).shown == "[1, a]")
  #expect(JSONValue.object(["b": .number(1), "a": .null]).shown == "{a: null, b: 1}")
}

@Test func aWholeNumberPastExactRangeKeepsItsFloatingForm() {
  #expect(JSONValue.number(1e20).shown == "1e+20")
  #expect(JSONValue.number(9_007_199_254_740_991).shown == "9007199254740991")
}
