import Foundation

/// The environment the app's commands run in. An app opened from the Dock inherits
/// launchd's short `PATH`, so a tool that finds its helpers on the shell's `PATH` would not
/// find them; the install records the shell's `PATH` in the settings, and it is used here.
public enum ChildEnvironment {
  /// The `PATH` variable's name.
  static let pathKey = "PATH"

  /// *inherited* with `PATH` updated for the active runtime: in portable Homebrew mode,
  /// `<prefix>/bin` and Homebrew's `bin` are prepended ahead of *inherited*'s `PATH`; in
  /// local mode, `settings.path` replaces `PATH` when non-empty. Every other variable
  /// passes through as it is.
  public static func make(
    inherited: [String: String],
    settings: AppSettings,
    runtime: ResolvedRuntime? = nil
  ) -> [String: String] {
    var environment = inherited
    if let active = runtime ?? settings.resolvedHomebrew {
      let existing = inherited[pathKey] ?? ""
      let parts = active.pathEntries + (existing.isEmpty ? [] : [existing])
      environment[pathKey] = parts.joined(separator: ":")
      return environment
    }
    if let path = settings.path, !path.isEmpty { environment[pathKey] = path }
    return environment
  }
}
