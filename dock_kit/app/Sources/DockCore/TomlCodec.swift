import Foundation

// Shared TOML line scanner and entry editor used by both `SecretCodec` (`toml_key`
// secrets) and `TomlSwitchSpec` (`toml_switches`). Tracks multiline string delimiters
// (`"""` and `'''`) and array bracket depth so lines inside multiline values are never
// mistaken for section headers or key assignments.

enum TomlHeader {
  case table(String)
  case arrayTable
}

enum TomlLineKind {
  case continuation
  case header(TomlHeader)
  case statement
}

/// Stateful line-by-line TOML scanner tracking the active table header, array-of-tables
/// state, multiline string delimiters, and array bracket depth.
struct TomlScanner {
  var currentSection: String?
  var inArrayTable = false
  private var multilineDelimiter: String?
  private var bracketDepth = 0

  mutating func step(_ line: String) -> TomlLineKind {
    if multilineDelimiter != nil || bracketDepth > 0 {
      advanceState(over: line)
      return .continuation
    }
    if let header = SecretCodec.tomlHeader(line) {
      SecretCodec.applyHeader(
        header, currentSection: &currentSection, inArrayTable: &inArrayTable)
      return .header(header)
    }
    advanceState(over: line)
    return .statement
  }

  private mutating func advanceState(over line: String) {
    var inDouble = false
    var inSingle = false
    var escaped = false
    var index = line.startIndex
    while index < line.endIndex {
      if let delim = multilineDelimiter {
        index = advanceInsideMultiline(line, from: index, delimiter: delim, escaped: &escaped)
      } else if inDouble {
        index = advanceInsideDoubleQuoted(
          line, from: index, inDouble: &inDouble, escaped: &escaped)
      } else if inSingle {
        if line[index] == "'" { inSingle = false }
        index = line.index(after: index)
      } else {
        guard
          let next = advanceOutsideQuotes(
            line, from: index, inDouble: &inDouble, inSingle: &inSingle)
        else { break }
        index = next
      }
    }
  }

  private mutating func advanceInsideMultiline(
    _ line: String, from index: String.Index, delimiter: String, escaped: inout Bool
  ) -> String.Index {
    if delimiter == "\"\"\"" {
      if escaped {
        escaped = false
        return line.index(after: index)
      }
      if line[index] == "\\" {
        escaped = true
        return line.index(after: index)
      }
    }
    if line[index...].hasPrefix(delimiter) {
      multilineDelimiter = nil
      return line.index(index, offsetBy: 3)
    }
    return line.index(after: index)
  }

  private func advanceInsideDoubleQuoted(
    _ line: String, from index: String.Index, inDouble: inout Bool, escaped: inout Bool
  ) -> String.Index {
    let char = line[index]
    if escaped {
      escaped = false
    } else if char == "\\" {
      escaped = true
    } else if char == "\"" {
      inDouble = false
    }
    return line.index(after: index)
  }

  private mutating func advanceOutsideQuotes(
    _ line: String, from index: String.Index, inDouble: inout Bool, inSingle: inout Bool
  ) -> String.Index? {
    let char = line[index]
    if char == "#" { return nil }
    if line[index...].hasPrefix("\"\"\"") {
      multilineDelimiter = "\"\"\""
      return line.index(index, offsetBy: 3)
    }
    if line[index...].hasPrefix("'''") {
      multilineDelimiter = "'''"
      return line.index(index, offsetBy: 3)
    }
    if char == "\"" {
      inDouble = true
    } else if char == "'" {
      inSingle = true
    } else if char == "[" {
      bracketDepth += 1
    } else if char == "]" {
      bracketDepth = max(0, bracketDepth - 1)
    }
    return line.index(after: index)
  }
}

extension SecretCodec {
  private static func isTrailingHeaderComment(_ suffix: Substring) -> Bool {
    let rest = suffix.drop(while: { $0 == " " || $0 == "\t" })
    return rest.isEmpty || rest.hasPrefix("#")
  }

  static func tomlHeader(_ line: String) -> TomlHeader? {
    let trimmed = line.trimmingCharacters(in: .whitespaces)
    if trimmed.hasPrefix("[[") {
      let afterOpen = trimmed.index(trimmed.startIndex, offsetBy: 2)
      guard let close = trimmed.range(of: "]]", range: afterOpen..<trimmed.endIndex),
        isTrailingHeaderComment(trimmed[close.upperBound...])
      else { return nil }
      let name = trimmed[afterOpen..<close.lowerBound].trimmingCharacters(in: .whitespaces)
      guard !name.isEmpty else { return nil }
      return .arrayTable
    }
    guard trimmed.hasPrefix("["), let close = trimmed.firstIndex(of: "]"),
      isTrailingHeaderComment(trimmed[trimmed.index(after: close)...])
    else { return nil }
    let name = trimmed[trimmed.index(after: trimmed.startIndex)..<close]
      .trimmingCharacters(in: .whitespaces)
    guard !name.isEmpty else { return nil }
    return .table(name)
  }

  static func tomlAssignment(_ line: String, key: String) -> Substring? {
    let trimmed = line.drop(while: { $0 == " " || $0 == "\t" })
    guard trimmed.hasPrefix(key) else { return nil }
    let afterKey = trimmed.dropFirst(key.count).drop(while: { $0 == " " || $0 == "\t" })
    guard afterKey.hasPrefix("=") else { return nil }
    return afterKey.dropFirst()
  }

  static func applyHeader(
    _ header: TomlHeader, currentSection: inout String?, inArrayTable: inout Bool
  ) {
    switch header {
    case .table(let name):
      currentSection = name
      inArrayTable = false
    case .arrayTable:
      currentSection = nil
      inArrayTable = true
    }
  }

  static func tomlValuePresent(in text: String, section: String?, key: String) -> Bool {
    var scanner = TomlScanner()
    for line in splitLines(text) {
      guard case .statement = scanner.step(line),
        !scanner.inArrayTable, scanner.currentSection == section,
        let rhs = tomlAssignment(line, key: key)
      else { continue }
      let cleaned = stripInlineComment(rhs)
      if !stripQuotes(cleaned).isEmpty { return true }
    }
    return false
  }

  static func updateToml(
    _ text: String, section: String?, key: String, value: String
  ) -> String {
    updateTomlEntry(text, section: section, key: key, entry: "\(key) = \"\(escapeQuoted(value))\"")
  }

  static func updateTomlEntry(
    _ text: String, section: String?, key: String, entry: String
  ) -> String {
    var scanner = TomlScanner()
    var result: [String] = []
    var replaced = false
    var sectionEnd: Int?

    for line in splitLines(text) {
      let prevMatches = !scanner.inArrayTable && scanner.currentSection == section
      switch scanner.step(line) {
      case .continuation:
        result.append(line)
      case .header:
        if prevMatches && sectionEnd == nil { sectionEnd = result.count }
        result.append(line)
      case .statement:
        let isMatch =
          !scanner.inArrayTable && scanner.currentSection == section
          && tomlAssignment(line, key: key) != nil
        if isMatch {
          if !replaced {
            result.append(entry)
            replaced = true
          }
        } else {
          result.append(line)
        }
      }
    }
    if replaced { return joinLines(result) }
    return joinLines(
      insertMissingEntry(
        result, entry: entry, section: section, sectionEnd: sectionEnd,
        endsInSection: !scanner.inArrayTable && scanner.currentSection == section))
  }

  private static func insertMissingEntry(
    _ lines: [String], entry: String, section: String?, sectionEnd: Int?, endsInSection: Bool
  ) -> [String] {
    var result = lines
    guard let section else {
      result.insert(entry, at: sectionEnd ?? result.count)
      return result
    }
    if endsInSection {
      result.append(entry)
      return result
    }
    if let insertAt = sectionEnd {
      result.insert(entry, at: insertAt)
      return result
    }
    if !result.isEmpty && !result[result.count - 1].isEmpty { result.append("") }
    result.append("[\(section)]")
    result.append(entry)
    return result
  }

  static func removeToml(_ text: String, section: String?, key: String) -> String {
    var scanner = TomlScanner()
    var kept: [String] = []
    for line in splitLines(text) {
      switch scanner.step(line) {
      case .continuation, .header:
        kept.append(line)
      case .statement:
        if !scanner.inArrayTable, scanner.currentSection == section,
          tomlAssignment(line, key: key) != nil
        {
          continue
        }
        kept.append(line)
      }
    }
    return joinLines(kept)
  }
}
