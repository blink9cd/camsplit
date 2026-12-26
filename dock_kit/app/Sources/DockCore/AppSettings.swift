import Foundation

/// What the installed app knows about its tool, baked at install into
/// `Contents/Resources/dock-app.json`: its names, its URL scheme, the argv prefix every
/// command starts with, and the items it takes.
public struct AppSettings: Decodable, Sendable {
  /// The manifest's `name`.
  public let name: String
  /// The window's title and the bundle's name.
  public let displayName: String
  /// The URL scheme the runner hands results back through, `<name>-dock`.
  public let scheme: String
  /// The interpreter that runs the tool's entry, as an absolute path; nil in an unresolved
  /// portable Homebrew settings document.
  public let interpreter: String?
  /// The tool's dock entry script, as an absolute path; nil in an unresolved portable
  /// Homebrew settings document.
  public let entry: String?
  /// Portable Homebrew discovery metadata, present instead of local `interpreter`/`entry`.
  public let homebrew: HomebrewSettings?
  /// Resolved Homebrew runtime when `resolvingRuntime` has completed for a portable bundle.
  public let resolvedHomebrew: ResolvedRuntime?
  /// The items a drop may hold.
  public let accepts: Accepts
  /// The shell's `PATH`, recorded at install so the commands find what the tool calls;
  /// nil in settings written before it was recorded or in portable bundles.
  public let path: String?
  /// The tool settings the manifest declares, in declaration order; none when it declares
  /// none, as every app installed before tool settings existed.
  public let toolSettings: [SettingSpec]
  /// The titles of the groups the Settings window opens collapsed.
  public let collapsedGroups: [String]
  /// The secrets the manifest declares, in declaration order; none when undeclared.
  public let secrets: [SecretSpec]
  /// The TOML boolean switches the manifest declares, in declaration order; none when undeclared.
  public let tomlSwitches: [TomlSwitchSpec]

  enum CodingKeys: String, CodingKey {
    case name, scheme, interpreter, entry, homebrew, accepts, path, secrets
    case displayName = "display_name"
    case toolSettings = "settings"
    case collapsedGroups = "collapsed_groups"
    case tomlSwitches = "toml_switches"
  }

  /// `path`, `settings`, and `collapsed_groups` may be absent: the kit writes each only
  /// when it has one. Local `interpreter`/`entry` and portable `homebrew` are mutually
  /// exclusive, and exactly one form must be present.
  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    name = try keyed.decode(String.self, forKey: .name)
    displayName = try keyed.decode(String.self, forKey: .displayName)
    scheme = try keyed.decode(String.self, forKey: .scheme)
    let decodedInterpreter = try keyed.decodeIfPresent(String.self, forKey: .interpreter)
    let decodedEntry = try keyed.decodeIfPresent(String.self, forKey: .entry)
    let decodedHomebrew = try keyed.decodeIfPresent(HomebrewSettings.self, forKey: .homebrew)
    let hasLocal = decodedInterpreter != nil || decodedEntry != nil
    if decodedHomebrew != nil {
      guard !hasLocal else {
        throw DecodingError.dataCorruptedError(
          forKey: .homebrew, in: keyed,
          debugDescription:
            "dock-app.json cannot specify both homebrew and local interpreter/entry")
      }
      interpreter = nil
      entry = nil
      homebrew = decodedHomebrew
    } else {
      guard
        let localInterpreter = decodedInterpreter, !localInterpreter.isEmpty,
        let localEntry = decodedEntry, !localEntry.isEmpty
      else {
        throw DecodingError.dataCorruptedError(
          forKey: .interpreter, in: keyed,
          debugDescription:
            "dock-app.json must specify either homebrew or non-empty interpreter and entry")
      }
      interpreter = localInterpreter
      entry = localEntry
      homebrew = nil
    }
    resolvedHomebrew = nil
    accepts = try keyed.decode(Accepts.self, forKey: .accepts)
    path = try keyed.decodeIfPresent(String.self, forKey: .path)
    toolSettings = try keyed.decodeIfPresent([SettingSpec].self, forKey: .toolSettings) ?? []
    collapsedGroups = try keyed.decodeIfPresent([String].self, forKey: .collapsedGroups) ?? []
    secrets = try keyed.decodeIfPresent([SecretSpec].self, forKey: .secrets) ?? []
    tomlSwitches =
      try keyed.decodeIfPresent([TomlSwitchSpec].self, forKey: .tomlSwitches) ?? []
  }

  private init(
    copying other: AppSettings,
    interpreter: String?,
    entry: String?,
    resolvedHomebrew: ResolvedRuntime?
  ) {
    name = other.name
    displayName = other.displayName
    scheme = other.scheme
    self.interpreter = interpreter
    self.entry = entry
    homebrew = other.homebrew
    self.resolvedHomebrew = resolvedHomebrew
    accepts = other.accepts
    path = other.path
    toolSettings = other.toolSettings
    collapsedGroups = other.collapsedGroups
    secrets = other.secrets
    tomlSwitches = other.tomlSwitches
  }

  /// Resolve portable Homebrew metadata if present; local settings return unchanged.
  public func resolvingRuntime(
    roots: [String] = HomebrewRuntime.defaultRoots,
    directoryExists: (String) -> Bool,
    isExecutable: (String) -> Bool,
    fileExists: (String) -> Bool
  ) -> Result<AppSettings, HomebrewRuntimeError> {
    guard let homebrew else { return .success(self) }
    switch HomebrewRuntime.resolve(
      homebrew,
      roots: roots,
      directoryExists: directoryExists,
      isExecutable: isExecutable,
      fileExists: fileExists
    ) {
    case .failure(let error):
      return .failure(error)
    case .success(let resolved):
      return .success(
        AppSettings(
          copying: self,
          interpreter: resolved.interpreter,
          entry: resolved.entry,
          resolvedHomebrew: resolved))
    }
  }
}

/// The manifest's `accepts`: folders, files by extension, or both.
public struct Accepts: Decodable, Sendable, Equatable {
  /// Whether a folder is an item.
  public let folders: Bool
  /// Lowercase extensions with their leading dot (`.mp3`, `.tar.gz`).
  public let extensions: [String]

  /// Whether a file or folder URL names an item. A folder is known by its URL's directory
  /// form, since this layer reads no file: the live layer hands folders over that way.
  public func takes(_ url: URL) -> Bool {
    if url.hasDirectoryPath { return folders }
    // The manifest's rule: the name ends with an extension, compared without regard to case.
    let name = url.lastPathComponent.lowercased()
    return extensions.contains { name.hasSuffix($0) }
  }

  /// The status line after a drop holding nothing *displayName* takes, naming what it does
  /// take: `Example Tool takes folders; nothing dropped was one.`
  public func refusal(displayName: String) -> String {
    var kinds: [String] = folders ? ["folders"] : []
    if !extensions.isEmpty { kinds.append(DropRun.list(extensions) + " files") }
    guard !kinds.isEmpty else { return "\(displayName) can't open what was dropped." }
    return "\(displayName) takes \(DropRun.list(kinds)); nothing dropped was one."
  }
}
