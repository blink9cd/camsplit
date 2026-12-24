import Foundation
import Testing

@testable import PageAppCore

// Portable Homebrew runtime settings, prefix resolution, PATH synthesis, and relative script
// argument resolution.

/// Portable settings JSON with the given `homebrew` JSON fragment and optional `python`.
private func portableJSON(
  python: String? = nil,
  homebrew: String? =
    #"{"formula": "example-tool", "python_rel": "libexec/venv/bin/python", "root_rel": "libexec"}"#,
  command: String = #"["{python}", "./backend/run.py", "--request", "{request}"]"#
) -> String {
  var fields = [
    #""name": "example-tool""#,
    #""display_name": "Example Tool""#,
    #""actions": {"fill": {"command": \#(command), "timeout_seconds": 30, "cancelable": false}}"#,
  ]
  if let python { fields.append(#""python": "\#(python)""#) }
  if let homebrew { fields.append(#""homebrew": \#(homebrew)"#) }
  return "{\(fields.joined(separator: ", "))}"
}

@Test func portableSettingsDecodeWithHomebrewAndNilPython() throws {
  let settings = try decodeSettings(portableJSON())
  #expect(settings.python == nil)
  #expect(
    settings.homebrew
      == HomebrewSpec(
        formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec"))
}

@Test func settingsWithBothPythonAndHomebrewAreRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(portableJSON(python: "/opt/example/bin/python3"))
  }
}

@Test func settingsWithNeitherPythonNorHomebrewAreRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(portableJSON(python: nil, homebrew: nil))
  }
}

@Test func settingsWithEmptyPythonAreRefused() {
  #expect(throws: DecodingError.self) {
    try decodeSettings(portableJSON(python: "", homebrew: nil))
  }
}

@Test(arguments: [
  "", "Example", "1tool", "-tool", "tool-", "tool--name", "tool_name", "tool/name", "tool name",
])
func malformedHomebrewFormulaIsRefused(_ formula: String) {
  let specJSON =
    #"{"formula": "\#(formula)", "python_rel": "libexec/venv/bin/python", "root_rel": "libexec"}"#
  #expect(throws: DecodingError.self) {
    try decodeSettings(portableJSON(homebrew: specJSON))
  }
}

@Test(arguments: [
  "", "/opt/homebrew/bin/python", "../libexec/python", "libexec/../etc", "libexec//python",
  "./libexec/python", "libexec/.", #"libexec\\python"#, #"libexec\npython"#,
])
func malformedHomebrewRelativePathsAreRefused(_ badPath: String) {
  let badPy =
    #"{"formula": "example-tool", "python_rel": "\#(badPath)", "root_rel": "libexec"}"#
  let badRoot =
    #"{"formula": "example-tool", "python_rel": "libexec/venv/bin/python", "#
    + #""root_rel": "\#(badPath)"}"#
  #expect(throws: DecodingError.self) { try decodeSettings(portableJSON(homebrew: badPy)) }
  #expect(throws: DecodingError.self) { try decodeSettings(portableJSON(homebrew: badRoot)) }
}

@Test func resolvePrefersAppleSiliconPrefixOverIntelPrefix() {
  let spec = HomebrewSpec(
    formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec")
  let dirs: Set<String> = [
    "/opt/homebrew/opt/example-tool",
    "/opt/homebrew/opt/example-tool/libexec",
    "/usr/local/opt/example-tool",
    "/usr/local/opt/example-tool/libexec",
  ]
  let execs: Set<String> = [
    "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
    "/usr/local/opt/example-tool/libexec/venv/bin/python",
  ]
  let result = HomebrewRuntime.resolve(
    spec, isDirectory: { dirs.contains($0) }, isExecutable: { execs.contains($0) })
  #expect(
    result
      == .success(
        ResolvedHomebrewRuntime(
          prefix: "/opt/homebrew/opt/example-tool",
          homebrewBin: "/opt/homebrew/bin",
          pythonPath: "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
          scriptRoot: "/opt/homebrew/opt/example-tool/libexec")))
}

@Test func resolveFallsBackToIntelPrefixWhenArmPrefixIsAbsent() {
  let spec = HomebrewSpec(
    formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec/app")
  let dirs: Set<String> = [
    "/usr/local/opt/example-tool",
    "/usr/local/opt/example-tool/libexec/app",
  ]
  let execs: Set<String> = [
    "/usr/local/opt/example-tool/libexec/venv/bin/python"
  ]
  let result = HomebrewRuntime.resolve(
    spec, isDirectory: { dirs.contains($0) }, isExecutable: { execs.contains($0) })
  #expect(
    result
      == .success(
        ResolvedHomebrewRuntime(
          prefix: "/usr/local/opt/example-tool",
          homebrewBin: "/usr/local/bin",
          pythonPath: "/usr/local/opt/example-tool/libexec/venv/bin/python",
          scriptRoot: "/usr/local/opt/example-tool/libexec/app")))
}

@Test func resolveReturnsActionableBrewInstallErrorWhenFormulaIsAbsent() {
  let spec = HomebrewSpec(
    formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec")
  let result = HomebrewRuntime.resolve(
    spec, isDirectory: { _ in false }, isExecutable: { _ in false })
  guard case .failure(let error) = result else {
    Issue.record("expected formulaNotInstalled failure")
    return
  }
  #expect(
    error
      == .formulaNotInstalled(
        formula: "example-tool",
        searchedPrefixes: ["/opt/homebrew/opt/example-tool", "/usr/local/opt/example-tool"]))
  #expect(error.description.contains("brew install example-tool"))
}

@Test func resolveReportsMissingInterpreterAndMissingScriptRoot() {
  let spec = HomebrewSpec(
    formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec")
  let prefixOnly: Set<String> = ["/opt/homebrew/opt/example-tool"]
  let missingPy = HomebrewRuntime.resolve(
    spec, isDirectory: { prefixOnly.contains($0) }, isExecutable: { _ in false })
  guard case .failure(let pyErr) = missingPy else {
    Issue.record("expected missingInterpreter")
    return
  }
  #expect(
    pyErr
      == .missingInterpreter(
        formula: "example-tool",
        expectedPath: "/opt/homebrew/opt/example-tool/libexec/venv/bin/python"))
  #expect(pyErr.description.contains("brew reinstall example-tool"))

  let missingRoot = HomebrewRuntime.resolve(
    spec,
    isDirectory: { prefixOnly.contains($0) },
    isExecutable: { $0 == "/opt/homebrew/opt/example-tool/libexec/venv/bin/python" })
  guard case .failure(let rootErr) = missingRoot else {
    Issue.record("expected missingScriptRoot")
    return
  }
  #expect(
    rootErr
      == .missingScriptRoot(
        formula: "example-tool", expectedPath: "/opt/homebrew/opt/example-tool/libexec"))
  #expect(rootErr.description.contains("brew reinstall example-tool"))
}

@Test func resolveRejectsDirectTraversalAndBadFormula() {
  let badSpec = HomebrewSpec(
    formula: "example-tool", pythonRel: "../bin/python", rootRel: "libexec")
  let result = HomebrewRuntime.resolve(
    badSpec, isDirectory: { _ in true }, isExecutable: { _ in true })
  guard case .failure(let error) = result else {
    Issue.record("expected invalidRelativePath")
    return
  }
  #expect(error.description.contains("relative"))

  let badFormula = HomebrewSpec(
    formula: "../escape", pythonRel: "libexec/venv/bin/python", rootRel: "libexec")
  let formulaResult = HomebrewRuntime.resolve(
    badFormula, isDirectory: { _ in true }, isExecutable: { _ in true })
  if case .failure(.invalidRelativePath) = formulaResult {
  } else {
    Issue.record("expected invalidRelativePath for bad formula")
  }

  let badRoot = HomebrewSpec(
    formula: "example-tool", pythonRel: "libexec/venv/bin/python", rootRel: "libexec/../etc")
  let rootResult = HomebrewRuntime.resolve(
    badRoot, isDirectory: { _ in true }, isExecutable: { _ in true })
  if case .failure(.invalidRelativePath) = rootResult {
  } else {
    Issue.record("expected invalidRelativePath for bad root_rel")
  }
}

@Test func childPathPrependsFormulaAndHomebrewBinWithoutDuplicates() {
  let runtime = ResolvedHomebrewRuntime(
    prefix: "/opt/homebrew/opt/example-tool",
    homebrewBin: "/opt/homebrew/bin",
    pythonPath: "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
    scriptRoot: "/opt/homebrew/opt/example-tool/libexec")
  #expect(
    HomebrewRuntime.childPath(for: runtime, inheritedPath: "/usr/bin:/opt/homebrew/bin:/bin")
      == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin:/bin")
  #expect(
    HomebrewRuntime.childPath(for: runtime, inheritedPath: nil)
      == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin")
  #expect(
    HomebrewRuntime.childPath(for: runtime, inheritedPath: "")
      == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin")
  #expect(
    HomebrewRuntime.childPath(for: runtime, inheritedPath: ":::")
      == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin")
}

@Test func buildArgvInPortableModeResolvesPythonAndRelativeScripts() throws {
  let settings = try decodeSettings(portableJSON())
  let spec = try #require(settings.actions["fill"])
  let runtime = ResolvedHomebrewRuntime(
    prefix: "/opt/homebrew/opt/example-tool",
    homebrewBin: "/opt/homebrew/bin",
    pythonPath: "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
    scriptRoot: "/opt/homebrew/opt/example-tool/libexec")
  let requestPath = "./not-a-script/req $(x).json"
  let result = buildArgv(spec, runtime: runtime, requestPath: requestPath)
  #expect(
    result
      == .success([
        "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
        "/opt/homebrew/opt/example-tool/libexec/backend/run.py",
        "--request",
        requestPath,
      ]))
}

@Test func buildArgvInPortableModeRejectsTraversalInRelativeScriptArgument() throws {
  let settings = try decodeSettings(
    portableJSON(command: #"["{python}", "./../escape.py", "{request}"]"#))
  let spec = try #require(settings.actions["fill"])
  let runtime = ResolvedHomebrewRuntime(
    prefix: "/opt/homebrew/opt/example-tool",
    homebrewBin: "/opt/homebrew/bin",
    pythonPath: "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
    scriptRoot: "/opt/homebrew/opt/example-tool/libexec")
  let result = buildArgv(spec, runtime: runtime, requestPath: "/tmp/req.json")
  guard case .failure(.invalidRelativePath) = result else {
    Issue.record("expected invalidRelativePath")
    return
  }
}
