import Foundation

/// Portable Homebrew runtime metadata sealed into `Contents/Resources/dock-app.json`.
public struct HomebrewSettings: Decodable, Sendable, Equatable {
  /// The Homebrew formula token, the name `brew install` takes.
  public let formula: String
  /// Prefix-relative path to the formula's Python interpreter.
  public let pythonRel: String
  /// Prefix-relative path to the tool's dock entry script under `libexec/`.
  public let entryRel: String

  enum CodingKeys: String, CodingKey {
    case formula
    case pythonRel = "python_rel"
    case entryRel = "entry_rel"
  }

  public init(formula: String, pythonRel: String, entryRel: String) {
    self.formula = formula
    self.pythonRel = pythonRel
    self.entryRel = entryRel
  }

  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    let decodedFormula = try keyed.decode(String.self, forKey: .formula)
    let decodedPythonRel = try keyed.decode(String.self, forKey: .pythonRel)
    let decodedEntryRel = try keyed.decode(String.self, forKey: .entryRel)
    guard HomebrewRuntime.isValidFormula(decodedFormula) else {
      throw DecodingError.dataCorruptedError(
        forKey: .formula, in: keyed,
        debugDescription: "Invalid Homebrew formula token '\(decodedFormula)'")
    }
    guard HomebrewRuntime.isSafeRelativePath(decodedPythonRel) else {
      throw DecodingError.dataCorruptedError(
        forKey: .pythonRel, in: keyed,
        debugDescription: "Invalid Homebrew python_rel '\(decodedPythonRel)'")
    }
    guard HomebrewRuntime.isLibexecEntryPath(decodedEntryRel) else {
      throw DecodingError.dataCorruptedError(
        forKey: .entryRel, in: keyed,
        debugDescription: "Invalid Homebrew entry_rel '\(decodedEntryRel)'")
    }
    formula = decodedFormula
    pythonRel = decodedPythonRel
    entryRel = decodedEntryRel
  }
}

/// Concrete paths discovered from a Homebrew installation for a portable bundle.
public struct ResolvedRuntime: Sendable, Equatable {
  /// The formula's stable `opt` prefix (e.g. `/opt/homebrew/opt/<formula>`).
  public let prefix: String
  /// The Homebrew prefix's shared `bin` directory (`/opt/homebrew/bin` or `/usr/local/bin`).
  public let homebrewBin: String
  /// The resolved executable Python interpreter path.
  public let interpreter: String
  /// The resolved dock entry script path under `<prefix>/libexec`.
  public let entry: String

  /// Directories prepended to a child process's `PATH` in portable mode.
  public var pathEntries: [String] {
    ["\(prefix)/bin", homebrewBin]
  }

  public init(prefix: String, homebrewBin: String, interpreter: String, entry: String) {
    self.prefix = prefix
    self.homebrewBin = homebrewBin
    self.interpreter = interpreter
    self.entry = entry
  }
}

/// Why a portable Homebrew runtime could not be resolved.
public enum HomebrewRuntimeError: Error, Equatable, Sendable {
  case invalidFormula(String)
  case invalidRelativePath(String)
  case formulaNotInstalled(formula: String)
  case missingRuntimeFile(formula: String, path: String)

  /// User-facing guidance suitable for display in the app window.
  public var message: String {
    switch self {
    case .invalidFormula(let formula):
      return "Invalid Homebrew formula name '\(formula)' in app settings."
    case .invalidRelativePath(let path):
      return "Invalid relative path '\(path)' in Homebrew app settings."
    case .formulaNotInstalled(let formula):
      return
        "The Homebrew formula '\(formula)' is not installed. "
        + "Run 'brew install \(formula)' in Terminal, then open this app again."
    case .missingRuntimeFile(let formula, let path):
      return
        "The Homebrew runtime for '\(formula)' is missing '\(path)'. "
        + "Reinstall it with 'brew reinstall \(formula)'."
    }
  }
}

/// Pure Homebrew prefix discovery and validation for portable Dock apps.
public enum HomebrewRuntime {
  /// Apple Silicon Homebrew root, checked first.
  public static let arm64Root = "/opt/homebrew"
  /// Intel Homebrew root fallback.
  public static let intelRoot = "/usr/local"
  /// Default Homebrew roots in deterministic lookup order.
  public static let defaultRoots = [arm64Root, intelRoot]
  /// Required leading directory for entry scripts inside a formula prefix.
  static let libexecPrefix = "libexec"

  /// Resolve *config* against *roots* using injectable filesystem probes.
  public static func resolve(
    _ config: HomebrewSettings,
    roots: [String] = defaultRoots,
    directoryExists: (String) -> Bool,
    isExecutable: (String) -> Bool,
    fileExists: (String) -> Bool
  ) -> Result<ResolvedRuntime, HomebrewRuntimeError> {
    guard isValidFormula(config.formula) else {
      return .failure(.invalidFormula(config.formula))
    }
    guard isSafeRelativePath(config.pythonRel) else {
      return .failure(.invalidRelativePath(config.pythonRel))
    }
    guard isLibexecEntryPath(config.entryRel) else {
      return .failure(.invalidRelativePath(config.entryRel))
    }
    for root in roots {
      let prefix = "\(root)/opt/\(config.formula)"
      guard directoryExists(prefix) else { continue }
      let interpreter = "\(prefix)/\(config.pythonRel)"
      guard isExecutable(interpreter) else {
        return .failure(.missingRuntimeFile(formula: config.formula, path: interpreter))
      }
      let entry = "\(prefix)/\(config.entryRel)"
      guard fileExists(entry) else {
        return .failure(.missingRuntimeFile(formula: config.formula, path: entry))
      }
      return .success(
        ResolvedRuntime(
          prefix: prefix,
          homebrewBin: "\(root)/bin",
          interpreter: interpreter,
          entry: entry))
    }
    return .failure(.formulaNotInstalled(formula: config.formula))
  }

  /// Whether *formula* matches `^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`.
  public static func isValidFormula(_ formula: String) -> Bool {
    let scalars = Array(formula.unicodeScalars)
    guard let first = scalars.first, isLowerASCII(first) else { return false }
    var previousHyphen = false
    for scalar in scalars.dropFirst() {
      if scalar == "-" {
        if previousHyphen { return false }
        previousHyphen = true
      } else if isLowerASCII(scalar) || isDigitASCII(scalar) {
        previousHyphen = false
      } else {
        return false
      }
    }
    return !previousHyphen
  }

  /// Whether *path* is a non-empty relative POSIX path free of traversal and control chars.
  public static func isSafeRelativePath(_ path: String) -> Bool {
    guard !path.isEmpty, !path.hasPrefix("/"), !path.hasPrefix("~"), !path.contains("\\") else {
      return false
    }
    for scalar in path.unicodeScalars where scalar.value < 32 || scalar.value == 127 {
      return false
    }
    let segments = path.split(separator: "/", omittingEmptySubsequences: false)
    for segment in segments where segment.isEmpty || segment == "." || segment == ".." {
      return false
    }
    return true
  }

  /// Whether *path* is a safe relative path to a file inside `libexec/`.
  public static func isLibexecEntryPath(_ path: String) -> Bool {
    guard isSafeRelativePath(path) else { return false }
    let segments = path.split(separator: "/")
    return segments.count >= 2 && segments[0] == Substring(libexecPrefix)
  }

  private static func isLowerASCII(_ scalar: UnicodeScalar) -> Bool {
    scalar.value >= 97 && scalar.value <= 122
  }

  private static func isDigitASCII(_ scalar: UnicodeScalar) -> Bool {
    scalar.value >= 48 && scalar.value <= 57
  }
}
