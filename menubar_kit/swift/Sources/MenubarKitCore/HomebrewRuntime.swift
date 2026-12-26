import Foundation

/// Errors raised when decoding or resolving `Contents/Resources/homebrew-runtime.json`.
public enum HomebrewRuntimeError: Error, Equatable, Sendable, CustomStringConvertible {
  /// The bundled runtime file exceeded `HomebrewRuntimeSpec.maxBytes`.
  case tooLarge
  /// The bundled runtime file could not be decoded as JSON with the required keys.
  case malformed
  /// The formula token is empty or contains disallowed characters.
  case invalidFormula(String)
  /// A relative path escapes `libexec/` or contains forbidden segments.
  case invalidRelativePath(String)
  /// A `scripts` map key contains disallowed characters.
  case invalidScriptKey(String)
  /// The optional `tap` identifier does not match `<owner>/<tap>`.
  case invalidTap(String)
  /// Neither Homebrew prefix contains the required formula.
  case formulaNotInstalled(formula: String, tap: String?)
  /// The resolved Python interpreter does not exist or is not executable.
  case missingExecutable(String)
  /// A resolved entry or helper script does not exist.
  case missingScript(String)

  /// A user-facing explanation of the failure.
  public var description: String {
    switch self {
    case .tooLarge:
      return "Bundled homebrew-runtime.json exceeds the size limit."
    case .malformed:
      return "Bundled homebrew-runtime.json is malformed."
    case .invalidFormula(let formula):
      return "Invalid Homebrew formula name: \(formula)."
    case .invalidRelativePath(let path):
      return "Invalid Homebrew runtime relative path: \(path)."
    case .invalidScriptKey(let key):
      return "Invalid Homebrew runtime script key: \(key)."
    case .invalidTap(let tap):
      return "Invalid Homebrew tap identifier: \(tap)."
    case .formulaNotInstalled(let formula, let tap):
      let target = tap.map { "\($0)/\(formula)" } ?? formula
      return "Homebrew formula '\(formula)' not found. Run: brew install \(target)"
    case .missingExecutable(let path):
      return "Homebrew Python executable not found at \(path)."
    case .missingScript(let path):
      return "Homebrew script not found at \(path)."
    }
  }
}

/// Sealed portable runtime metadata read from `Contents/Resources/homebrew-runtime.json`.
public struct HomebrewRuntimeSpec: Decodable, Equatable, Sendable {
  /// The resource file name inside `Contents/Resources/`.
  public static let resourceName = "homebrew-runtime.json"
  /// The maximum accepted size of `homebrew-runtime.json` in bytes.
  public static let maxBytes = 64 * 1024

  /// The backing Homebrew formula name (for example, `apple-music-toolbox`).
  public let formula: String
  /// Path to the formula's Python interpreter relative to the formula prefix.
  public let pythonRel: String
  /// Path to the primary menubar script relative to the formula prefix.
  public let scriptRel: String
  /// Additional named scripts relative to the formula prefix.
  public let scripts: [String: String]
  /// Optional `<owner>/<tap>` name used to format install instructions.
  public let tap: String?

  /// Construct a runtime specification from explicit fields.
  public init(
    formula: String,
    pythonRel: String,
    scriptRel: String,
    scripts: [String: String] = [:],
    tap: String? = nil
  ) {
    self.formula = formula
    self.pythonRel = pythonRel
    self.scriptRel = scriptRel
    self.scripts = scripts
    self.tap = tap
  }

  private enum CodingKeys: String, CodingKey {
    case formula
    case pythonRel = "python_rel"
    case scriptRel = "script_rel"
    case scripts
    case tap
  }

  /// Decode and validate `HomebrewRuntimeSpec` from a decoder, throwing
  /// `DecodingError.dataCorrupted` when any field fails validation.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    formula = try container.decode(String.self, forKey: .formula)
    pythonRel = try container.decode(String.self, forKey: .pythonRel)
    scriptRel = try container.decode(String.self, forKey: .scriptRel)
    scripts = try container.decodeIfPresent([String: String].self, forKey: .scripts) ?? [:]
    tap = try container.decodeIfPresent(String.self, forKey: .tap)
    if let error = HomebrewRuntime.validate(self) {
      throw DecodingError.dataCorrupted(
        DecodingError.Context(
          codingPath: decoder.codingPath,
          debugDescription: error.description,
          underlyingError: error
        ))
    }
  }

  /// Decode and validate `data` under `maxBytes`.
  public static func decode(_ data: Data) -> Result<HomebrewRuntimeSpec, HomebrewRuntimeError> {
    guard data.count <= maxBytes else { return .failure(.tooLarge) }
    do {
      return .success(try JSONDecoder().decode(HomebrewRuntimeSpec.self, from: data))
    } catch {
      if case DecodingError.dataCorrupted(let context) = error,
        let runtimeError = context.underlyingError as? HomebrewRuntimeError
      {
        return .failure(runtimeError)
      }
      return .failure(.malformed)
    }
  }
}

/// Injectable filesystem probes for resolving a Homebrew runtime without touching the real host.
public struct HomebrewProbes: Sendable {
  /// Returns `true` when `path` exists and resolves to a directory.
  public let isDirectory: @Sendable (String) -> Bool
  /// Returns `true` when `path` exists and resolves to a regular (non-directory) file.
  public let fileExists: @Sendable (String) -> Bool
  /// Returns `true` when `path` exists, is not a directory, and is executable.
  public let isExecutable: @Sendable (String) -> Bool

  /// Construct filesystem probes from explicit closures.
  public init(
    isDirectory: @escaping @Sendable (String) -> Bool,
    fileExists: @escaping @Sendable (String) -> Bool,
    isExecutable: @escaping @Sendable (String) -> Bool
  ) {
    self.isDirectory = isDirectory
    self.fileExists = fileExists
    self.isExecutable = isExecutable
  }
}

/// Concrete absolute paths and child `PATH` resolved from a `HomebrewRuntimeSpec`.
public struct ResolvedHomebrewRuntime: Equatable, Sendable {
  /// The backing formula name.
  public let formula: String
  /// The resolved Homebrew opt prefix (for example, `/opt/homebrew/opt/<formula>`).
  public let prefix: String
  /// The resolved executable Python interpreter path.
  public let python: String
  /// The resolved primary script path.
  public let script: String
  /// Resolved paths for every named helper script in the spec.
  public let scripts: [String: String]
  /// Synthesized child `PATH` prepending `<prefix>/bin` and Homebrew's `bin`.
  public let path: String

  /// Construct a resolved runtime from explicit paths.
  public init(
    formula: String,
    prefix: String,
    python: String,
    script: String,
    scripts: [String: String],
    path: String
  ) {
    self.formula = formula
    self.prefix = prefix
    self.python = python
    self.script = script
    self.scripts = scripts
    self.path = path
  }
}

/// Pure Homebrew prefix discovery, path validation, `PATH` synthesis, and fallback precedence.
public enum HomebrewRuntime {
  /// Default Homebrew installation roots searched in order (Apple Silicon, then Intel).
  public static let defaultRoots: [String] = ["/opt/homebrew", "/usr/local"]
  /// Default Homebrew binary directories appended to child `PATH` when absent.
  public static let defaultHomebrewBins: [String] = defaultRoots.map { "\($0)/bin" }
  /// Fallback system `PATH` used when the inherited environment provides no `PATH`.
  public static let defaultSystemPath = "/usr/bin:/bin:/usr/sbin:/sbin"

  /// Validate a Homebrew formula token matching `^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$` (max 64 chars).
  public static func isValidFormula(_ formula: String) -> Bool {
    guard let first = formula.unicodeScalars.first, formula.count <= 64 else { return false }
    guard first >= "a" && first <= "z" else { return false }
    let segments = formula.split(separator: "-", omittingEmptySubsequences: false)
    return segments.allSatisfy { segment in
      !segment.isEmpty
        && segment.unicodeScalars.allSatisfy { scalar in
          (scalar >= "a" && scalar <= "z") || (scalar >= "0" && scalar <= "9")
        }
    }
  }

  /// Validate a POSIX relative path staying strictly under `libexec/` with no `..` segments.
  public static func isValidRelativePath(_ path: String) -> Bool {
    guard path.hasPrefix("libexec/"), !path.contains("\\"), !path.contains(":") else {
      return false
    }
    let hasControl = path.unicodeScalars.contains { $0.value <= 0x1F || $0.value == 0x7F }
    if hasControl { return false }
    let segments = path.split(separator: "/", omittingEmptySubsequences: false)
    return !segments.contains { $0.isEmpty || $0 == "." || $0 == ".." }
  }

  /// Validate an ASCII token matching `^[A-Za-z0-9._-]{1,64}$`.
  public static func isValidScriptKey(_ key: String) -> Bool {
    guard !key.isEmpty, key.count <= 64 else { return false }
    return key.unicodeScalars.allSatisfy { scalar in
      (scalar >= "A" && scalar <= "Z") || (scalar >= "a" && scalar <= "z")
        || (scalar >= "0" && scalar <= "9") || scalar == "." || scalar == "_" || scalar == "-"
    }
  }

  /// Validate an optional Homebrew tap identifier `<owner>/<tap>` with no `..` traversal.
  public static func isValidTap(_ tap: String) -> Bool {
    guard !tap.contains("..") else { return false }
    let parts = tap.split(separator: "/", omittingEmptySubsequences: false)
    guard parts.count == 2 else { return false }
    return isValidScriptKey(String(parts[0])) && isValidScriptKey(String(parts[1]))
  }

  /// Validate every field of `spec`, returning the first error or `nil` when valid.
  static func validate(_ spec: HomebrewRuntimeSpec) -> HomebrewRuntimeError? {
    guard isValidFormula(spec.formula) else { return .invalidFormula(spec.formula) }
    guard isValidRelativePath(spec.pythonRel) else { return .invalidRelativePath(spec.pythonRel) }
    guard isValidRelativePath(spec.scriptRel) else { return .invalidRelativePath(spec.scriptRel) }
    for key in spec.scripts.keys.sorted() {
      guard isValidScriptKey(key) else { return .invalidScriptKey(key) }
      if let rel = spec.scripts[key], !isValidRelativePath(rel) {
        return .invalidRelativePath(rel)
      }
    }
    if let tap = spec.tap, !isValidTap(tap) {
      return .invalidTap(tap)
    }
    return nil
  }

  /// Prepend `<prefix>/bin` and `homebrewBin` ahead of `inherited` (or `defaultSystemPath`),
  /// dropping empty entries and duplicates while preserving order.
  public static func buildPath(prefix: String, homebrewBin: String, inherited: String?) -> String {
    deduplicatedPath(["\(prefix)/bin", homebrewBin] + basePathEntries(from: inherited))
  }

  /// Append missing Homebrew bin directories after `inherited` (or `defaultSystemPath`),
  /// keeping only absolute paths without ASCII control characters and deduplicating in order.
  ///
  /// Appending keeps SIP-protected system directories ahead of user-writable Homebrew
  /// directories when a tray app starts from Finder or Spotlight with the minimal GUI `PATH`,
  /// while preserving an explicit LaunchAgent or shell `PATH` order when Homebrew is already set.
  public static func childPath(inherited: String?) -> String {
    deduplicatedPath(basePathEntries(from: inherited) + defaultHomebrewBins)
  }

  /// Build sorted `"KEY=VALUE"` entries for `posix_spawn` with `PATH` augmented via
  /// `childPath(inherited:)`, dropping malformed keys or values containing NUL bytes or raw
  /// `=` bytes in keys.
  public static func childEnvironment(from inherited: [String: String]) -> [String] {
    var merged = inherited
    merged["PATH"] = childPath(inherited: inherited["PATH"])
    var entries: [String] = []
    for (key, value) in merged.sorted(by: { $0.key < $1.key }) {
      guard !key.isEmpty,
        !key.utf8.contains(0x3D),
        !key.utf8.contains(0x00),
        !value.utf8.contains(0x00)
      else {
        continue
      }
      entries.append("\(key)=\(value)")
    }
    return entries
  }

  private static func basePathEntries(from inherited: String?) -> [String] {
    let inheritedEntries = (inherited ?? "").unicodeScalars
      .split(separator: ":")
      .map { String(String.UnicodeScalarView($0)) }
      .filter { entry in
        entry.hasPrefix("/")
          && !entry.unicodeScalars.contains { $0.value <= 0x1F || $0.value == 0x7F }
      }
    return inheritedEntries.isEmpty
      ? defaultSystemPath.split(separator: ":").map(String.init)
      : inheritedEntries
  }

  private static func deduplicatedPath(_ raw: [String]) -> String {
    var seen: Set<String> = []
    var result: [String] = []
    for entry in raw where seen.insert(entry).inserted {
      result.append(entry)
    }
    return result.joined(separator: ":")
  }

  /// Resolve `spec` against `roots` using injectable directory, file, and executable probes.
  public static func resolve(
    _ spec: HomebrewRuntimeSpec,
    roots: [String] = defaultRoots,
    inheritedPath: String? = nil,
    probes: HomebrewProbes
  ) -> Result<ResolvedHomebrewRuntime, HomebrewRuntimeError> {
    if let error = validate(spec) { return .failure(error) }
    guard
      let match = findPrefix(formula: spec.formula, roots: roots, isDirectory: probes.isDirectory)
    else {
      return .failure(.formulaNotInstalled(formula: spec.formula, tap: spec.tap))
    }
    let python = "\(match.prefix)/\(spec.pythonRel)"
    guard probes.isExecutable(python) else { return .failure(.missingExecutable(python)) }
    let script = "\(match.prefix)/\(spec.scriptRel)"
    guard probes.fileExists(script) else { return .failure(.missingScript(script)) }
    var resolvedScripts: [String: String] = [:]
    for key in spec.scripts.keys.sorted() {
      if let rel = spec.scripts[key] {
        let full = "\(match.prefix)/\(rel)"
        guard probes.fileExists(full) else { return .failure(.missingScript(full)) }
        resolvedScripts[key] = full
      }
    }
    let path = buildPath(
      prefix: match.prefix,
      homebrewBin: "\(match.root)/bin",
      inherited: inheritedPath
    )
    return .success(
      ResolvedHomebrewRuntime(
        formula: spec.formula,
        prefix: match.prefix,
        python: python,
        script: script,
        scripts: resolvedScripts,
        path: path
      ))
  }

  /// Load local `settings.json` when it exists; otherwise fall back to the bundled runtime.
  public static func loadWithFallback<Settings, Failure>(
    settingsExists: Bool,
    loadSettings: () -> Result<Settings, Failure>,
    loadBundledRuntime: () -> Result<Settings, Failure>
  ) -> Result<Settings, Failure> {
    if settingsExists {
      return loadSettings()
    }
    return loadBundledRuntime()
  }

  private static func findPrefix(
    formula: String,
    roots: [String],
    isDirectory: (String) -> Bool
  ) -> (root: String, prefix: String)? {
    for root in roots {
      let prefix = "\(root)/opt/\(formula)"
      if isDirectory(prefix) {
        return (root, prefix)
      }
    }
    return nil
  }
}
