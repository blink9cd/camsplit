import Foundation

/// Portable Homebrew runtime metadata sealed into `page-app.json` for Cask distributions.
///
/// Portable bundles carry zero build-machine paths. At launch they resolve `formula` under
/// `/opt/homebrew/opt/<formula>` (Apple Silicon) or `/usr/local/opt/<formula>` (Intel) and
/// expand `{python}` and `./...` script arguments against the resolved prefix.
public struct HomebrewSpec: Decodable, Equatable, Sendable {
  /// Homebrew formula token (`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`).
  public let formula: String
  /// Formula-relative path to the Python interpreter (for example `libexec/venv/bin/python`).
  public let pythonRel: String
  /// Formula-relative directory holding the manifest's `./` scripts (for example `libexec`).
  public let rootRel: String

  enum CodingKeys: String, CodingKey {
    case formula
    case pythonRel = "python_rel"
    case rootRel = "root_rel"
  }

  /// Create a spec directly (callers validating at runtime use ``HomebrewRuntime/resolve``).
  public init(formula: String, pythonRel: String, rootRel: String) {
    self.formula = formula
    self.pythonRel = pythonRel
    self.rootRel = rootRel
  }

  /// Decode and strictly validate `formula`, `python_rel`, and `root_rel`.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    formula = try container.decode(String.self, forKey: .formula)
    pythonRel = try container.decode(String.self, forKey: .pythonRel)
    rootRel = try container.decode(String.self, forKey: .rootRel)
    if !HomebrewRuntime.isValidFormula(formula) {
      throw DecodingError.dataCorruptedError(
        forKey: .formula, in: container,
        debugDescription: "homebrew.formula must match ^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
    }
    if !HomebrewRuntime.isValidRelativePath(pythonRel) {
      throw DecodingError.dataCorruptedError(
        forKey: .pythonRel, in: container,
        debugDescription: "homebrew.python_rel must be a clean relative path")
    }
    if !HomebrewRuntime.isValidRelativePath(rootRel) {
      throw DecodingError.dataCorruptedError(
        forKey: .rootRel, in: container,
        debugDescription: "homebrew.root_rel must be a clean relative path")
    }
  }
}

/// A resolved Homebrew formula prefix and the concrete paths derived from it.
public struct ResolvedHomebrewRuntime: Equatable, Sendable {
  /// The resolved formula prefix (for example `/opt/homebrew/opt/<formula>`).
  public let prefix: String
  /// The Homebrew root's `bin` directory (`/opt/homebrew/bin` or `/usr/local/bin`).
  public let homebrewBin: String
  /// The concrete executable path for `{python}`.
  public let pythonPath: String
  /// The concrete directory that `./...` script arguments resolve against.
  public let scriptRoot: String

  /// Create a resolved runtime with concrete paths.
  public init(prefix: String, homebrewBin: String, pythonPath: String, scriptRoot: String) {
    self.prefix = prefix
    self.homebrewBin = homebrewBin
    self.pythonPath = pythonPath
    self.scriptRoot = scriptRoot
  }
}

/// Why portable Homebrew runtime resolution or script path expansion failed.
public enum HomebrewRuntimeError: Error, Equatable, Sendable, CustomStringConvertible {
  /// A formula token or relative path failed validation or attempted `..` traversal.
  case invalidRelativePath(String)
  /// Neither Homebrew prefix contains the formula.
  case formulaNotInstalled(formula: String, searchedPrefixes: [String])
  /// The formula prefix exists, but the expected Python interpreter is missing or non-executable.
  case missingInterpreter(formula: String, expectedPath: String)
  /// The formula prefix and interpreter exist, but the script root directory is missing.
  case missingScriptRoot(formula: String, expectedPath: String)

  public var description: String {
    switch self {
    case .invalidRelativePath(let detail):
      return "invalid portable relative path: \(detail)"
    case .formulaNotInstalled(let formula, let searchedPrefixes):
      let searched = searchedPrefixes.joined(separator: ", ")
      return
        "Homebrew formula '\(formula)' is not installed (checked \(searched)). "
        + "Run: brew install \(formula)"
    case .missingInterpreter(let formula, let expectedPath):
      return
        "Homebrew formula '\(formula)' is missing an executable interpreter at \(expectedPath). "
        + "Run: brew reinstall \(formula)"
    case .missingScriptRoot(let formula, let expectedPath):
      return
        "Homebrew formula '\(formula)' is missing its script folder at \(expectedPath). "
        + "Run: brew reinstall \(formula)"
    }
  }
}

/// Pure Homebrew prefix discovery, relative script resolution, and child `PATH` synthesis.
public enum HomebrewRuntime {
  /// Homebrew installation roots checked in order: Apple Silicon first, then Intel fallback.
  public static let defaultRoots: [String] = ["/opt/homebrew", "/usr/local"]
  /// Baseline system `PATH` when the app inherits none from Finder or Spotlight.
  public static let defaultInheritedPath = "/usr/bin:/bin:/usr/sbin:/sbin"
  /// Prefix marking a manifest-relative script argument.
  static let relativePrefix = "./"

  /// Resolve `spec` against `roots` using injectable directory and executable checks.
  public static func resolve(
    _ spec: HomebrewSpec,
    roots: [String] = defaultRoots,
    isDirectory: (String) -> Bool,
    isExecutable: (String) -> Bool
  ) -> Result<ResolvedHomebrewRuntime, HomebrewRuntimeError> {
    guard isValidFormula(spec.formula) else {
      return .failure(.invalidRelativePath("formula '\(spec.formula)' is malformed"))
    }
    guard isValidRelativePath(spec.pythonRel) else {
      return .failure(.invalidRelativePath("python_rel '\(spec.pythonRel)' is malformed"))
    }
    guard isValidRelativePath(spec.rootRel) else {
      return .failure(.invalidRelativePath("root_rel '\(spec.rootRel)' is malformed"))
    }
    var searched: [String] = []
    for root in roots {
      let prefix = "\(root)/opt/\(spec.formula)"
      searched.append(prefix)
      guard isDirectory(prefix) else { continue }
      let pythonPath = "\(prefix)/\(spec.pythonRel)"
      guard isExecutable(pythonPath) else {
        return .failure(.missingInterpreter(formula: spec.formula, expectedPath: pythonPath))
      }
      let scriptRoot = "\(prefix)/\(spec.rootRel)"
      guard isDirectory(scriptRoot) else {
        return .failure(.missingScriptRoot(formula: spec.formula, expectedPath: scriptRoot))
      }
      return .success(
        ResolvedHomebrewRuntime(
          prefix: prefix,
          homebrewBin: "\(root)/bin",
          pythonPath: pythonPath,
          scriptRoot: scriptRoot))
    }
    return .failure(.formulaNotInstalled(formula: spec.formula, searchedPrefixes: searched))
  }

  /// Resolve a single command element: `./...` elements expand inside `scriptRoot`, while
  /// all other elements pass through unchanged.
  public static func resolveScriptArgument(
    _ element: String, scriptRoot: String
  ) -> Result<String, HomebrewRuntimeError> {
    guard element.hasPrefix(relativePrefix) else { return .success(element) }
    let remainder = String(element.dropFirst(relativePrefix.count))
    guard isValidRelativePath(remainder) else {
      return .failure(.invalidRelativePath("script argument '\(element)' is malformed"))
    }
    return .success("\(scriptRoot)/\(remainder)")
  }

  /// Build a child `PATH` prepending `<prefix>/bin` and `<homebrewBin>` ahead of `inheritedPath`
  /// without duplicates.
  public static func childPath(
    for runtime: ResolvedHomebrewRuntime, inheritedPath: String?
  ) -> String {
    let rawEntries = (inheritedPath ?? "").split(separator: ":").map(String.init)
    let inheritedEntries =
      rawEntries.isEmpty
      ? defaultInheritedPath.split(separator: ":").map(String.init)
      : rawEntries
    let candidates = ["\(runtime.prefix)/bin", runtime.homebrewBin] + inheritedEntries
    var seen: Set<String> = []
    var ordered: [String] = []
    for entry in candidates where seen.insert(entry).inserted {
      ordered.append(entry)
    }
    return ordered.joined(separator: ":")
  }

  /// Whether `formula` matches `^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$` in ASCII.
  public static func isValidFormula(_ formula: String) -> Bool {
    let segments = formula.split(separator: "-", omittingEmptySubsequences: false)
    guard let firstSegment = segments.first, let firstScalar = firstSegment.unicodeScalars.first,
      isLowerASCII(firstScalar)
    else { return false }
    return segments.allSatisfy { segment in
      !segment.isEmpty && segment.unicodeScalars.allSatisfy { isLowerASCII($0) || isDigitASCII($0) }
    }
  }

  /// Whether `path` is a non-empty relative POSIX path with no leading `/`, `\`, control
  /// characters, or empty / `.` / `..` segments.
  public static func isValidRelativePath(_ path: String) -> Bool {
    guard !path.isEmpty, !path.hasPrefix("/"), !path.contains("\\") else { return false }
    if path.unicodeScalars.contains(where: isControlOrFormat) { return false }
    let segments = path.split(separator: "/", omittingEmptySubsequences: false)
    return !segments.contains { $0.isEmpty || $0 == "." || $0 == ".." }
  }

  private static func isLowerASCII(_ scalar: Unicode.Scalar) -> Bool {
    ("a"..."z").contains(scalar)
  }

  private static func isDigitASCII(_ scalar: Unicode.Scalar) -> Bool {
    ("0"..."9").contains(scalar)
  }
}
