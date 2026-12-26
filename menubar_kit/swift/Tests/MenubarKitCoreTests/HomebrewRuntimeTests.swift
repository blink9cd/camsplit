import Foundation
import MenubarKitCore
import XCTest

final class HomebrewRuntimeDecodeTests: XCTestCase {
  func testDecodeValidSpecWithOptionalScriptsAndTap() throws {
    let json = """
      {
        "formula": "example-tool",
        "python_rel": "libexec/venv/bin/python",
        "script_rel": "libexec/menubar/menubar.py",
        "scripts": {
          "Helper_1": "libexec/helper/helper.py"
        },
        "tap": "Example-Owner/tap"
      }
      """
    let spec = try HomebrewRuntimeSpec.decode(Data(json.utf8)).get()
    XCTAssertEqual(spec.formula, "example-tool")
    XCTAssertEqual(spec.pythonRel, "libexec/venv/bin/python")
    XCTAssertEqual(spec.scriptRel, "libexec/menubar/menubar.py")
    XCTAssertEqual(spec.scripts, ["Helper_1": "libexec/helper/helper.py"])
    XCTAssertEqual(spec.tap, "Example-Owner/tap")
  }

  func testDecodeRejectsOversizedMalformedAndInvalidFormulaOrPaths() {
    let huge = Data(repeating: 0x20, count: HomebrewRuntimeSpec.maxBytes + 1)
    XCTAssertEqual(HomebrewRuntimeSpec.decode(huge), .failure(.tooLarge))
    XCTAssertEqual(HomebrewRuntimeSpec.decode(Data("{".utf8)), .failure(.malformed))
    XCTAssertEqual(HomebrewRuntimeSpec.decode(Data("{}".utf8)), .failure(.malformed))

    let badFormula = """
      {"formula": "../bad", "python_rel": "libexec/venv/bin/python", "script_rel": "libexec/a.py"}
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badFormula.utf8)),
      .failure(.invalidFormula("../bad")))
    XCTAssertThrowsError(
      try JSONDecoder().decode(HomebrewRuntimeSpec.self, from: Data(badFormula.utf8)))

    let badPython = """
      {"formula": "good", "python_rel": "/usr/bin/python3", "script_rel": "libexec/a.py"}
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badPython.utf8)),
      .failure(.invalidRelativePath("/usr/bin/python3")))

    let badTraversal = """
      {"formula": "good", "python_rel": "libexec/venv/bin/python", "script_rel": "libexec/../a.py"}
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badTraversal.utf8)),
      .failure(.invalidRelativePath("libexec/../a.py")))
  }

  func testDecodeRejectsInvalidScriptsAndTap() {
    let badScriptMap = """
      {
        "formula": "good",
        "python_rel": "libexec/venv/bin/python",
        "script_rel": "libexec/a.py",
        "scripts": {"h": "bin/escape.py"}
      }
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badScriptMap.utf8)),
      .failure(.invalidRelativePath("bin/escape.py")))

    let badScriptKey = """
      {
        "formula": "good",
        "python_rel": "libexec/venv/bin/python",
        "script_rel": "libexec/a.py",
        "scripts": {"bad key": "libexec/x.py"}
      }
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badScriptKey.utf8)),
      .failure(.invalidScriptKey("bad key")))

    let badTap = """
      {
        "formula": "good",
        "python_rel": "libexec/venv/bin/python",
        "script_rel": "libexec/a.py",
        "tap": "owner/../bad"
      }
      """
    XCTAssertEqual(
      HomebrewRuntimeSpec.decode(Data(badTap.utf8)),
      .failure(.invalidTap("owner/../bad")))
    XCTAssertThrowsError(
      try JSONDecoder().decode(HomebrewRuntimeSpec.self, from: Data(badTap.utf8)))
  }

  func testValidationEdgeCasesAndErrorDescriptions() {
    XCTAssertTrue(HomebrewRuntime.isValidFormula("tool-3"))
    let badFormulas = [
      "", "-leading-dash", "foo_bar", "foo.bar", "foo--bar", "foo-", "1tool", "bad!name",
    ]
    for bad in badFormulas {
      XCTAssertFalse(HomebrewRuntime.isValidFormula(bad), "expected \(bad) to fail")
    }
    XCTAssertFalse(HomebrewRuntime.isValidRelativePath("libexec"))
    XCTAssertFalse(HomebrewRuntime.isValidRelativePath("libexec/"))
    XCTAssertFalse(HomebrewRuntime.isValidRelativePath("libexec/bad\u{00}path"))
    XCTAssertFalse(HomebrewRuntime.isValidTap("no-slash"))
    XCTAssertFalse(HomebrewRuntime.isValidScriptKey(""))

    XCTAssertFalse(HomebrewRuntimeError.tooLarge.description.isEmpty)
    XCTAssertFalse(HomebrewRuntimeError.malformed.description.isEmpty)
    XCTAssertTrue(HomebrewRuntimeError.invalidFormula("x").description.contains("x"))
    XCTAssertTrue(HomebrewRuntimeError.invalidRelativePath("y").description.contains("y"))
    XCTAssertTrue(HomebrewRuntimeError.invalidScriptKey("k").description.contains("k"))
    XCTAssertTrue(HomebrewRuntimeError.invalidTap("t").description.contains("t"))
    XCTAssertTrue(
      HomebrewRuntimeError.formulaNotInstalled(formula: "foo", tap: nil).description
        .contains("brew install foo"))
    XCTAssertTrue(
      HomebrewRuntimeError.formulaNotInstalled(formula: "foo", tap: "o/t").description
        .contains("brew install o/t/foo"))
    XCTAssertTrue(HomebrewRuntimeError.missingExecutable("/a").description.contains("/a"))
    XCTAssertTrue(HomebrewRuntimeError.missingScript("/b").description.contains("/b"))
  }
}

final class HomebrewRuntimeResolveTests: XCTestCase {
  func testResolvePrefersArm64PrefixOverIntelPrefix() throws {
    let spec = HomebrewRuntimeSpec(
      formula: "example-tool",
      pythonRel: "libexec/venv/bin/python",
      scriptRel: "libexec/menubar/menubar.py",
      scripts: ["helper": "libexec/helper/helper.py"],
      tap: "example-owner/tap"
    )
    let armPrefix = "/opt/homebrew/opt/example-tool"
    let intelPrefix = "/usr/local/opt/example-tool"
    let dirs: Set<String> = [armPrefix, intelPrefix]
    let files: Set<String> = [
      "\(armPrefix)/libexec/menubar/menubar.py",
      "\(armPrefix)/libexec/helper/helper.py",
    ]
    let execs: Set<String> = ["\(armPrefix)/libexec/venv/bin/python"]
    let probes = HomebrewProbes(
      isDirectory: { dirs.contains($0) },
      fileExists: { files.contains($0) },
      isExecutable: { execs.contains($0) }
    )

    let resolved = try HomebrewRuntime.resolve(
      spec,
      inheritedPath: "/usr/bin:/bin",
      probes: probes
    ).get()

    XCTAssertEqual(resolved.prefix, armPrefix)
    XCTAssertEqual(resolved.python, "\(armPrefix)/libexec/venv/bin/python")
    XCTAssertEqual(resolved.script, "\(armPrefix)/libexec/menubar/menubar.py")
    XCTAssertEqual(resolved.scripts, ["helper": "\(armPrefix)/libexec/helper/helper.py"])
    XCTAssertEqual(resolved.path, "\(armPrefix)/bin:/opt/homebrew/bin:/usr/bin:/bin")
  }

  func testResolveFallsBackToIntelPrefix() throws {
    let spec = HomebrewRuntimeSpec(
      formula: "example-tool",
      pythonRel: "libexec/venv/bin/python",
      scriptRel: "libexec/menubar/menubar.py"
    )
    let intelPrefix = "/usr/local/opt/example-tool"
    let probes = HomebrewProbes(
      isDirectory: { $0 == intelPrefix },
      fileExists: { $0 == "\(intelPrefix)/libexec/menubar/menubar.py" },
      isExecutable: { $0 == "\(intelPrefix)/libexec/venv/bin/python" }
    )

    let resolved = try HomebrewRuntime.resolve(spec, inheritedPath: nil, probes: probes).get()
    XCTAssertEqual(resolved.prefix, intelPrefix)
    XCTAssertEqual(resolved.path, "\(intelPrefix)/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")
  }

  func testResolveRejectsFileAtPrefixAndDirAtPython() {
    let spec = HomebrewRuntimeSpec(
      formula: "example-tool",
      pythonRel: "libexec/venv/bin/python",
      scriptRel: "libexec/menubar/menubar.py",
      tap: "example-owner/tap"
    )
    let armPrefix = "/opt/homebrew/opt/example-tool"

    let fileAtPrefix = HomebrewRuntime.resolve(
      spec,
      probes: HomebrewProbes(
        isDirectory: { _ in false },
        fileExists: { $0 == armPrefix },
        isExecutable: { _ in false }
      )
    )
    XCTAssertEqual(
      fileAtPrefix,
      .failure(.formulaNotInstalled(formula: "example-tool", tap: "example-owner/tap")))

    let dirAtPython = HomebrewRuntime.resolve(
      spec,
      probes: HomebrewProbes(
        isDirectory: { $0 == armPrefix || $0 == "\(armPrefix)/libexec/venv/bin/python" },
        fileExists: { _ in false },
        isExecutable: { _ in false }
      )
    )
    XCTAssertEqual(
      dirAtPython,
      .failure(.missingExecutable("\(armPrefix)/libexec/venv/bin/python")))
  }

  func testResolveRejectsDirAtScriptMissingHelperAndInvalidSpec() {
    let spec = HomebrewRuntimeSpec(
      formula: "example-tool",
      pythonRel: "libexec/venv/bin/python",
      scriptRel: "libexec/menubar/menubar.py",
      scripts: ["helper": "libexec/helper/helper.py"]
    )
    let armPrefix = "/opt/homebrew/opt/example-tool"

    let dirAtScript = HomebrewRuntime.resolve(
      spec,
      probes: HomebrewProbes(
        isDirectory: { $0 == armPrefix || $0 == "\(armPrefix)/libexec/menubar/menubar.py" },
        fileExists: { _ in false },
        isExecutable: { $0 == "\(armPrefix)/libexec/venv/bin/python" }
      )
    )
    XCTAssertEqual(
      dirAtScript,
      .failure(.missingScript("\(armPrefix)/libexec/menubar/menubar.py")))

    let missingHelper = HomebrewRuntime.resolve(
      spec,
      probes: HomebrewProbes(
        isDirectory: { $0 == armPrefix },
        fileExists: { $0 == "\(armPrefix)/libexec/menubar/menubar.py" },
        isExecutable: { $0 == "\(armPrefix)/libexec/venv/bin/python" }
      )
    )
    XCTAssertEqual(
      missingHelper,
      .failure(.missingScript("\(armPrefix)/libexec/helper/helper.py")))

    let invalidSpec = HomebrewRuntimeSpec(
      formula: "foo_bar",
      pythonRel: "libexec/venv/bin/python",
      scriptRel: "libexec/a.py"
    )
    let allTrue = HomebrewProbes(
      isDirectory: { _ in true },
      fileExists: { _ in true },
      isExecutable: { _ in true }
    )
    XCTAssertEqual(
      HomebrewRuntime.resolve(invalidSpec, probes: allTrue),
      .failure(.invalidFormula("foo_bar")))
  }

  func testBuildPathAndLoadWithFallback() {
    let built = HomebrewRuntime.buildPath(
      prefix: "/opt/homebrew/opt/tool",
      homebrewBin: "/opt/homebrew/bin",
      inherited: "/opt/homebrew/bin:/usr/bin::/bin"
    )
    XCTAssertEqual(built, "/opt/homebrew/opt/tool/bin:/opt/homebrew/bin:/usr/bin:/bin")

    let colonOnly = HomebrewRuntime.buildPath(
      prefix: "/opt/homebrew/opt/tool",
      homebrewBin: "/opt/homebrew/bin",
      inherited: ":::"
    )
    XCTAssertEqual(
      colonOnly,
      "/opt/homebrew/opt/tool/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin")

    var bundledCalled = false
    let fromSettings: Result<String, HomebrewRuntimeError> = HomebrewRuntime.loadWithFallback(
      settingsExists: true,
      loadSettings: { .success("local") },
      loadBundledRuntime: {
        bundledCalled = true
        return .success("bundled")
      }
    )
    XCTAssertEqual(fromSettings, .success("local"))
    XCTAssertFalse(bundledCalled)

    let fromBundled: Result<String, HomebrewRuntimeError> = HomebrewRuntime.loadWithFallback(
      settingsExists: false,
      loadSettings: { .success("local") },
      loadBundledRuntime: { .success("bundled") }
    )
    XCTAssertEqual(fromBundled, .success("bundled"))
  }

  func testChildPathAppendsMissingHomebrewBinsWithoutShadowingSystemBins() {
    // Finder/Spotlight launches provide only system directories; Homebrew bins are appended so
    // non-system tools resolve without letting user-writable bins shadow /usr/bin or /bin.
    XCTAssertEqual(
      HomebrewRuntime.childPath(inherited: "/usr/bin:/bin:/usr/sbin:/sbin"),
      "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin")

    // Missing or colon-only PATH falls back to defaultSystemPath ahead of Homebrew bins.
    XCTAssertEqual(
      HomebrewRuntime.childPath(inherited: nil),
      "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin")
    XCTAssertEqual(
      HomebrewRuntime.childPath(inherited: ":::"),
      "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin")

    // LaunchAgent or shell PATH that already includes Homebrew preserves original order and
    // drops empty segments and duplicates.
    XCTAssertEqual(
      HomebrewRuntime.childPath(
        inherited: "/opt/homebrew/bin::/usr/local/bin:/usr/bin:/opt/homebrew/bin:/bin"),
      "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")

    // Partial Homebrew PATH appends only the missing prefix without reordering existing ones,
    // splits on raw ':' scalars, and drops relative, whitespace, and control-character segments.
    let messyPath =
      ".:./bin: :/opt/homebrew/bin:/bad\0dir:/bad\ndir:/bad\u{7F}dir:/usr/bin:\u{0301}/bin"
    XCTAssertEqual(
      HomebrewRuntime.childPath(inherited: messyPath),
      "/opt/homebrew/bin:/usr/bin:/usr/local/bin")
    XCTAssertEqual(
      HomebrewRuntime.childPath(inherited: ".: ./rel"),
      "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin")
  }

  func testChildEnvironmentAugmentsPathAndDropsMalformedEntries() {
    let env = HomebrewRuntime.childEnvironment(from: [
      "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
      "CUSTOM": "value",
      "": "empty-key",
      "BAD=KEY": "equals-in-key",
      "COMB=\u{0338}KEY": "combining-equals-in-key",
      "NUL\0KEY": "nul-in-key",
      "NUL_VAL": "before\0after",
    ])
    XCTAssertEqual(
      env,
      [
        "CUSTOM=value",
        "PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
      ])

    let withoutPath = HomebrewRuntime.childEnvironment(from: ["HOME": "/var/empty"])
    XCTAssertEqual(
      withoutPath,
      [
        "HOME=/var/empty",
        "PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
      ])
  }
}
