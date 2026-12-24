import Foundation
import Testing

@testable import PageAppCore

// The argv a backend action runs with: the template, with `{python}` and `{request}` each
// replaced by one whole element. Nothing is joined, quoted, or split, so a path with spaces
// or shell metacharacters stays one argument.

@Test func theTemplateBecomesArgvElementForElement() throws {
  let spec = try #require(try exampleSettings().actions["fill"])
  let argv = buildArgv(spec, python: "/opt/example/bin/python3", requestPath: "/r/req-1.json")
  #expect(
    argv == [
      "/opt/example/bin/python3", "/opt/example/app.py", "--action", "fill", "--request",
      "/r/req-1.json",
    ])
}

@Test func noElementIsEverJoinedOrShellQuoted() throws {
  let spec = try #require(try exampleSettings().actions["fill"])
  let python = "/Apps/My Python $(x)/bin/python3"
  let request = "/state/it's \"quoted\"; rm -rf ~/req.json"
  let argv = buildArgv(spec, python: python, requestPath: request)
  #expect(argv.count == spec.command.count)
  #expect(argv[0] == python)
  #expect(argv[5] == request)
  #expect(!argv.contains { $0.contains("'\(python)'") || $0.contains("\"\(request)\"") })
  #expect(Array(argv[1...4]) == Array(spec.command[1...4]))
}
