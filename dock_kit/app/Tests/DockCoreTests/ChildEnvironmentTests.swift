import Foundation
import Testing

@testable import DockCore

// The environment the app's commands run in: the inherited one, with the `PATH` the
// install recorded in place of the one a Dock launch gives, and the settings field that
// carries it.

/// The `PATH` an install recorded, in the settings the tests read.
private let recordedPath = "/opt/example/bin:/usr/bin:/bin"

/// The fixture settings with a `path` of *value*, or none when it is nil. The shared
/// fixture holds no `path`, since its shape is held equal to what the Python kit writes.
private func settings(path value: String?) throws -> AppSettings {
  var text = try fixtureText("settings.json")
  if let value {
    let withPath = #""path": "\#(value)", "accepts":"#
    text = text.replacingOccurrences(of: #""accepts":"#, with: withPath)
  }
  return try JSONDecoder().decode(AppSettings.self, from: json(text))
}

/// A Dock launch's environment: a short `PATH` and one other variable.
private let inherited = ["PATH": "/usr/bin:/bin", "HOME": "<home>"]

@Test func pathReplacesTheInheritedPath() throws {
  let recorded = try settings(path: recordedPath)
  let environment = ChildEnvironment.make(inherited: inherited, settings: recorded)
  #expect(environment["PATH"] == recordedPath)
}

@Test func noPathKeepsTheInheritedEnvironment() throws {
  let environment = ChildEnvironment.make(inherited: inherited, settings: try settings(path: nil))
  #expect(environment == inherited)
}

@Test func anEmptyPathKeepsTheInheritedPath() throws {
  let environment = ChildEnvironment.make(inherited: inherited, settings: try settings(path: ""))
  #expect(environment == inherited)
}

@Test func otherVariablesPassThrough() throws {
  let recorded = try settings(path: recordedPath)
  let environment = ChildEnvironment.make(inherited: inherited, settings: recorded)
  #expect(environment["HOME"] == "<home>")
  #expect(environment.count == inherited.count)
}

@Test func settingsDecodeWithoutAPath() throws {
  let decoded = try settings(path: nil)
  #expect(decoded.path == nil)
  #expect(decoded.name == "example-tool")
}

@Test func settingsDecodeAPath() throws {
  #expect(try settings(path: recordedPath).path == recordedPath)
}
