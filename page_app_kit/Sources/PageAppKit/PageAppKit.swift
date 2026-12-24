// Public bundle resource helpers re-exported by the root `PageAppKit` library manifest.
import PageAppCore

/// Convenience entry point for consumers linking `PageAppKit` from a package named `app`.
public enum PageAppKitManifest {
  /// The sealed settings filename and web folder name in `Contents/Resources`.
  public static func resourceNames() -> (settings: String, web: String) {
    (SettingsTrust.resourceName, SettingsTrust.webFolder)
  }
}
