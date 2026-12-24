import Foundation
import Testing

@testable import DockCore

// Portable Homebrew runtime discovery: AppSettings XOR decoding, prefix search order,
// path validation, actionable missing-formula errors, and ChildEnvironment PATH synthesis.

private let portableJSON = """
  {
    "name": "example-tool",
    "display_name": "Example Tool",
    "scheme": "example-tool-dock",
    "homebrew": {
      "formula": "example-tool",
      "python_rel": "libexec/venv/bin/python",
      "entry_rel": "libexec/dock/dock.py"
    },
    "accepts": {
      "folders": true,
      "extensions": [".mp3"]
    }
  }
  """

private func decodeSettings(_ text: String) throws -> AppSettings {
  try JSONDecoder().decode(AppSettings.self, from: Data(text.utf8))
}

@Test func portableSettingsDecodeWithoutInterpreterOrEntry() throws {
  let settings = try decodeSettings(portableJSON)
  #expect(settings.name == "example-tool")
  #expect(settings.interpreter == nil)
  #expect(settings.entry == nil)
  #expect(settings.path == nil)
  #expect(
    settings.homebrew
      == HomebrewSettings(
        formula: "example-tool",
        pythonRel: "libexec/venv/bin/python",
        entryRel: "libexec/dock/dock.py"))
}

@Test func settingsRejectBothLocalAndHomebrew() {
  let both = """
    {
      "name": "example-tool",
      "display_name": "Example Tool",
      "scheme": "example-tool-dock",
      "interpreter": "/opt/example/bin/python3",
      "entry": "/opt/example/dock.py",
      "homebrew": {
        "formula": "example-tool",
        "python_rel": "libexec/venv/bin/python",
        "entry_rel": "libexec/dock/dock.py"
      },
      "accepts": { "folders": true, "extensions": [] }
    }
    """
  #expect(throws: DecodingError.self) {
    _ = try decodeSettings(both)
  }
}

@Test func settingsRejectNeitherLocalNorHomebrew() {
  let neither = """
    {
      "name": "example-tool",
      "display_name": "Example Tool",
      "scheme": "example-tool-dock",
      "accepts": { "folders": true, "extensions": [] }
    }
    """
  #expect(throws: DecodingError.self) {
    _ = try decodeSettings(neither)
  }
}

@Test func settingsRejectPartialOrEmptyLocalPaths() {
  let cases = [
    """
    {
      "name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
      "interpreter": "/opt/example/bin/python3",
      "accepts": { "folders": true, "extensions": [] }
    }
    """,
    """
    {
      "name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
      "entry": "/opt/example/dock.py",
      "accepts": { "folders": true, "extensions": [] }
    }
    """,
    """
    {
      "name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
      "interpreter": "", "entry": "/opt/example/dock.py",
      "accepts": { "folders": true, "extensions": [] }
    }
    """,
  ]
  for text in cases {
    #expect(throws: DecodingError.self) {
      _ = try decodeSettings(text)
    }
  }
}

@Test func resolvePrefersAppleSiliconPrefixOverIntel() {
  let config = HomebrewSettings(
    formula: "sampletool",
    pythonRel: "libexec/venv/bin/python",
    entryRel: "libexec/dock/dock.py")
  let result = HomebrewRuntime.resolve(
    config,
    directoryExists: { $0 == "/opt/homebrew/opt/sampletool" || $0 == "/usr/local/opt/sampletool" },
    isExecutable: { $0 == "/opt/homebrew/opt/sampletool/libexec/venv/bin/python" },
    fileExists: { $0 == "/opt/homebrew/opt/sampletool/libexec/dock/dock.py" })
  #expect(
    result
      == .success(
        ResolvedRuntime(
          prefix: "/opt/homebrew/opt/sampletool",
          homebrewBin: "/opt/homebrew/bin",
          interpreter: "/opt/homebrew/opt/sampletool/libexec/venv/bin/python",
          entry: "/opt/homebrew/opt/sampletool/libexec/dock/dock.py")))
}

@Test func resolveFallsBackToIntelPrefixWhenArm64Missing() {
  let config = HomebrewSettings(
    formula: "camsplit",
    pythonRel: "libexec/venv/bin/python",
    entryRel: "libexec/dock/dock.py")
  let result = HomebrewRuntime.resolve(
    config,
    directoryExists: { $0 == "/usr/local/opt/camsplit" },
    isExecutable: { $0 == "/usr/local/opt/camsplit/libexec/venv/bin/python" },
    fileExists: { $0 == "/usr/local/opt/camsplit/libexec/dock/dock.py" })
  #expect(
    result
      == .success(
        ResolvedRuntime(
          prefix: "/usr/local/opt/camsplit",
          homebrewBin: "/usr/local/bin",
          interpreter: "/usr/local/opt/camsplit/libexec/venv/bin/python",
          entry: "/usr/local/opt/camsplit/libexec/dock/dock.py")))
}

@Test func resolveReturnsActionableErrorWhenFormulaMissing() {
  let config = HomebrewSettings(
    formula: "sampletool",
    pythonRel: "libexec/venv/bin/python",
    entryRel: "libexec/dock/dock.py")
  let result = HomebrewRuntime.resolve(
    config,
    directoryExists: { _ in false },
    isExecutable: { _ in false },
    fileExists: { _ in false })
  guard case .failure(let error) = result else {
    Issue.record("expected failure when formula is missing")
    return
  }
  #expect(error == .formulaNotInstalled(formula: "sampletool"))
  #expect(error.message.contains("brew install sampletool"))
}

@Test func resolveReportsMissingInterpreterOrEntry() {
  let config = HomebrewSettings(
    formula: "sampletool",
    pythonRel: "libexec/venv/bin/python",
    entryRel: "libexec/dock/dock.py")
  let noPython = HomebrewRuntime.resolve(
    config,
    directoryExists: { $0 == "/opt/homebrew/opt/sampletool" },
    isExecutable: { _ in false },
    fileExists: { _ in true })
  guard case .failure(let pyErr) = noPython else {
    Issue.record("expected missing interpreter failure")
    return
  }
  #expect(
    pyErr
      == .missingRuntimeFile(
        formula: "sampletool", path: "/opt/homebrew/opt/sampletool/libexec/venv/bin/python"))
  #expect(pyErr.message.contains("brew reinstall sampletool"))

  let noEntry = HomebrewRuntime.resolve(
    config,
    directoryExists: { $0 == "/opt/homebrew/opt/sampletool" },
    isExecutable: { _ in true },
    fileExists: { _ in false })
  guard case .failure(let entryErr) = noEntry else {
    Issue.record("expected missing entry failure")
    return
  }
  #expect(
    entryErr
      == .missingRuntimeFile(
        formula: "sampletool", path: "/opt/homebrew/opt/sampletool/libexec/dock/dock.py"))
}

@Test func resolveRejectsInvalidFormulaTokens() {
  for badFormula in ["", "Bad", "1abc", "a_b", "a--b", "a-", "-a"] {
    let config = HomebrewSettings(
      formula: badFormula,
      pythonRel: "libexec/venv/bin/python",
      entryRel: "libexec/dock/dock.py")
    let result = HomebrewRuntime.resolve(
      config,
      directoryExists: { _ in true },
      isExecutable: { _ in true },
      fileExists: { _ in true })
    guard case .failure(let error) = result else {
      Issue.record("expected invalidFormula for \(badFormula)")
      continue
    }
    #expect(error == .invalidFormula(badFormula))
    #expect(error.message.contains("'\(badFormula)'"))
  }
}

@Test func resolveRejectsUnsafeRelativePaths() {
  let badPaths = [
    "",
    "/opt/homebrew/bin/python",
    "~/libexec/dock.py",
    "../libexec/dock.py",
    "libexec/../dock.py",
    "libexec/./dock.py",
    "libexec//dock.py",
    "libexec/dock.py/",
    "libexec\\dock.py",
    "libexec/dock\n.py",
    "libexec/dock\u{7f}.py",
  ]
  for bad in badPaths {
    let badPy = HomebrewSettings(
      formula: "example-tool", pythonRel: bad, entryRel: "libexec/dock/dock.py")
    let pyRes = HomebrewRuntime.resolve(
      badPy,
      directoryExists: { _ in true },
      isExecutable: { _ in true },
      fileExists: { _ in true })
    guard case .failure(let pyErr) = pyRes else {
      Issue.record("expected invalidRelativePath for pythonRel \(bad)")
      continue
    }
    #expect(pyErr == .invalidRelativePath(bad))
    #expect(pyErr.message.contains("'\(bad)'"))
  }

  for badEntry in ["libexec", "bin/dock.py"] {
    let outsideLibexec = HomebrewSettings(
      formula: "example-tool",
      pythonRel: "libexec/venv/bin/python",
      entryRel: badEntry)
    let entryRes = HomebrewRuntime.resolve(
      outsideLibexec,
      directoryExists: { _ in true },
      isExecutable: { _ in true },
      fileExists: { _ in true })
    #expect(entryRes == .failure(.invalidRelativePath(badEntry)))
  }
}

@Test func portableSettingsRejectInvalidHomebrewValuesOnDecode() {
  let badCases = [
    ("BAD_FORMULA", "libexec/venv/bin/python", "libexec/dock/dock.py"),
    ("example-tool", "../venv/bin/python", "libexec/dock/dock.py"),
    ("example-tool", "libexec/venv/bin/python", "libexec"),
    ("example-tool", "libexec/venv/bin/python", "bin/dock.py"),
    ("example-tool", "libexec/venv/bin/python", "libexec/../dock.py"),
  ]
  for (formula, pythonRel, entryRel) in badCases {
    let text = """
      {
        "name": "example-tool",
        "display_name": "Example Tool",
        "scheme": "example-tool-dock",
        "homebrew": {
          "formula": "\(formula)",
          "python_rel": "\(pythonRel)",
          "entry_rel": "\(entryRel)"
        },
        "accepts": { "folders": true, "extensions": [] }
      }
      """
    #expect(throws: DecodingError.self) {
      _ = try decodeSettings(text)
    }
  }
}

@Test func resolvingRuntimeOnSettingsWiresCommandsAndChildEnvironment() throws {
  let portable = try decodeSettings(portableJSON)
  #expect(Commands.base(portable) == [])

  let resolvedResult = portable.resolvingRuntime(
    directoryExists: { $0 == "/opt/homebrew/opt/example-tool" },
    isExecutable: { $0 == "/opt/homebrew/opt/example-tool/libexec/venv/bin/python" },
    fileExists: { $0 == "/opt/homebrew/opt/example-tool/libexec/dock/dock.py" })
  let resolved = try resolvedResult.get()
  #expect(
    Commands.status(resolved, rows: 10) == [
      "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
      "/opt/homebrew/opt/example-tool/libexec/dock/dock.py",
      "--mode", "status", "--format", "json", "--rows", "10",
    ])

  let env = ChildEnvironment.make(
    inherited: ["PATH": "/usr/bin:/bin", "HOME": "<home>"],
    settings: resolved)
  #expect(env["PATH"] == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin:/bin")
  #expect(env["HOME"] == "<home>")

  let envNoInherited = ChildEnvironment.make(inherited: [:], settings: resolved)
  #expect(envNoInherited["PATH"] == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin")

  // Explicit runtime argument also resolves Commands.base and ChildEnvironment.make.
  let runtime = try #require(resolved.resolvedHomebrew)
  #expect(
    Commands.base(portable, runtime: runtime) == [
      "/opt/homebrew/opt/example-tool/libexec/venv/bin/python",
      "/opt/homebrew/opt/example-tool/libexec/dock/dock.py",
    ])
  let envExplicit = ChildEnvironment.make(
    inherited: ["PATH": "/usr/bin"], settings: portable, runtime: runtime)
  #expect(envExplicit["PATH"] == "/opt/homebrew/opt/example-tool/bin:/opt/homebrew/bin:/usr/bin")

  // Local settings pass through resolvingRuntime unchanged.
  let local = try settingsFixture()
  let localResolved = try local.resolvingRuntime(
    directoryExists: { _ in false },
    isExecutable: { _ in false },
    fileExists: { _ in false }
  ).get()
  #expect(localResolved.interpreter == local.interpreter)
  #expect(localResolved.entry == local.entry)

  // Failed portable resolution propagates the error.
  let failed = portable.resolvingRuntime(
    directoryExists: { _ in false },
    isExecutable: { _ in false },
    fileExists: { _ in false })
  guard case .failure(let failedError) = failed else {
    Issue.record("expected failure when formula is absent")
    return
  }
  #expect(failedError == .formulaNotInstalled(formula: "example-tool"))
}
