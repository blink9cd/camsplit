/// The script that hands `json`, one JSON text from this core, to the page's
/// `pageApp.receive`.
///
/// The text travels as one JavaScript string literal, which the page parses with
/// `JSON.parse`; it is never spliced in as an object literal for the engine to read, since
/// the two differ: in a literal a `__proto__` key sets the object's prototype, where
/// `JSON.parse` makes it an own property like any other key.
public func receiveScript(_ json: String) -> String {
  "pageApp.receive(\(javaScriptStringLiteral(json)));"
}

/// `text` as a double-quoted JavaScript string literal.
///
/// The quote and the backslash are escaped, and so is every control character and both line
/// separators (U+2028, U+2029), which older engines refuse inside a literal: the literal is
/// then one line of plain characters that only its closing quote can end.
func javaScriptStringLiteral(_ text: String) -> String {
  var literal = "\""
  for scalar in text.unicodeScalars {
    switch scalar {
    case "\"": literal += "\\\""
    case "\\": literal += "\\\\"
    case _ where scalar.value < firstPlainScalar || lineSeparators.contains(scalar.value):
      let hex = String(scalar.value, radix: 16)
      literal += "\\u" + String(repeating: "0", count: unicodeEscapeDigits - hex.count) + hex
    default: literal.unicodeScalars.append(scalar)
    }
  }
  return literal + "\""
}

/// The first scalar that is not a control character (U+0020, the space).
private let firstPlainScalar: UInt32 = 0x20
/// The line and paragraph separators, escaped so the literal stays one line everywhere.
private let lineSeparators: Set<UInt32> = [0x2028, 0x2029]
/// The hex digits of a `\uXXXX` escape.
private let unicodeEscapeDigits = 4
