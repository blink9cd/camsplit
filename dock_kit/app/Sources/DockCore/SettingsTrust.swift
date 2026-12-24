import Foundation

/// Which settings file the app reads, and when it trusts the bundled one.
///
/// The settings name the interpreter and entry the app runs, so they must be the ones the
/// install sealed into the bundle. `Bundle.main` alone cannot tell: for an executable
/// copied out of its bundle it is the executable's own folder, where a plain
/// `dock-app.json` passes for the bundled resource, and a hand-made bundle around the copy
/// can carry a resource of its own. So a release build, the one the install signs, reads
/// the bundled file only once the live layer has checked its own signature, resources
/// included (``Seal``), and then decodes only bytes it read once and found to be the ones
/// that signature seals (``accepts(digest:isRelease:seal:)``): a file renamed into the
/// bundle between the check and the read is refused. A debug build checks nothing: it is
/// never signed, and its `--settings` option exists for runs from the build folder.
public enum SettingsTrust {
  /// The settings file's name in the bundle's `Contents/Resources`.
  public static let resourceName = "dock-app.json"
  /// Every dock app's bundle id is this followed by its manifest's `name`.
  public static let bundleIDPrefix = "local.dockkit."
  /// The failure when there is no settings file to read.
  public static let missingMessage = "This app has no settings file; reinstall it."
  /// The failure when the bundled file is not the one this app's signature seals.
  public static let unsealedMessage = "This app's signature does not check out; reinstall it."
  /// The most bytes of settings read: the file is a few hundred bytes, so anything past
  /// this is not the install's.
  public static let maxBytes = 1_048_576
  /// The length of a SHA-256 digest, the hash the signature seals each resource with.
  public static let digestLength = 32
  /// The settings file's key in the signature's resource directory, under `files2`.
  public static let sealedResourceKey = "Resources/" + resourceName
  /// The resource directory's table of sealed files, each a dictionary.
  static let sealedFilesKey = "files2"
  /// A sealed file's SHA-256 in its `files2` entry.
  static let sealedHashKey = "hash2"

  /// What the live layer found when it checked this process's own signature.
  public struct Seal: Equatable, Sendable {
    /// The signature, its sealed resources included, checks out.
    public let signatureValid: Bool
    /// The signed bundle's id, when it is a dock app's and its Info.plist and signing
    /// identifier agree (``bundleID(infoPlist:signing:)``); else nil.
    public let bundleID: String?
    /// The bundled settings file is the signed bundle's own
    /// (``isSealedResource(_:inBundle:)``).
    public let resourceInsideBundle: Bool
    /// The SHA-256 the signature seals for the settings file
    /// (``sealedDigest(resourceDirectory:)``), or nil when it seals none.
    public let sealedDigest: Data?

    /// A seal with every part as given.
    public init(
      signatureValid: Bool, bundleID: String?, resourceInsideBundle: Bool, sealedDigest: Data?
    ) {
      self.signatureValid = signatureValid
      self.bundleID = bundleID
      self.resourceInsideBundle = resourceInsideBundle
      self.sealedDigest = sealedDigest
    }

    /// No seal: nothing checked, or nothing signed.
    public static let unchecked = Seal(
      signatureValid: false, bundleID: nil, resourceInsideBundle: false, sealedDigest: nil)

    /// Whether every part holds.
    var holds: Bool {
      signatureValid && bundleID != nil && resourceInsideBundle && sealedDigest != nil
    }
  }

  /// The file to read, or why none may be.
  public enum Choice: Equatable, Sendable {
    case read(String)
    case refused(String)
  }

  /// The settings file to read. A debug build reads *bundled*, else the file `--settings`
  /// names in *arguments* (``LaunchOptions/settingsSource(arguments:bundled:)``). A release
  /// build never reads the option, and reads *bundled* only while *seal* holds.
  public static func choose(
    isRelease: Bool, seal: Seal, bundled: String?, arguments: [String]
  ) -> Choice {
    guard isRelease else {
      let path = LaunchOptions.settingsSource(arguments: arguments, bundled: bundled)
      return path.map(Choice.read) ?? .refused(missingMessage)
    }
    guard let bundled else { return .refused(missingMessage) }
    return seal.holds ? .read(bundled) : .refused(unsealedMessage)
  }

  /// Whether bytes read from the chosen file, whose SHA-256 is *digest*, may be decoded:
  /// in a release build only when they are the bytes *seal*'s signature seals, so what is
  /// decoded is what was signed, whatever was renamed into the bundle after the check.
  public static func accepts(digest: Data, isRelease: Bool, seal: Seal) -> Bool {
    !isRelease || (seal.holds && seal.sealedDigest == digest)
  }

  /// The SHA-256 a signature's resource directory seals for the settings file: its
  /// `files2` entry for ``sealedResourceKey``, a dictionary whose `hash2` is the digest.
  /// Nil for any other shape, a missing entry included, which reads as unsealed.
  public static func sealedDigest(resourceDirectory: Any?) -> Data? {
    guard let directory = resourceDirectory as? [String: Any],
      let files = directory[sealedFilesKey] as? [String: Any],
      let entry = files[sealedResourceKey] as? [String: Any],
      let digest = entry[sealedHashKey] as? Data, digest.count == digestLength
    else { return nil }
    return digest
  }

  /// Whether settings whose manifest `name` is *name* may run: in a release build only
  /// when they name the bundle that sealed them, `local.dockkit.<name>`.
  public static func admits(name: String, isRelease: Bool, seal: Seal) -> Bool {
    !isRelease || seal.bundleID == bundleIDPrefix + name
  }

  /// The signed bundle's id: its Info.plist's `CFBundleIdentifier` when the signature's
  /// own identifier is the same and it is a dock app's (``bundleIDPrefix`` and a name);
  /// else nil.
  public static func bundleID(infoPlist: String?, signing: String?) -> String? {
    guard let infoPlist, infoPlist == signing, infoPlist.hasPrefix(bundleIDPrefix),
      infoPlist.count > bundleIDPrefix.count
    else { return nil }
    return infoPlist
  }

  /// Whether *resource* is exactly the settings file in *bundle*'s `Contents/Resources`.
  /// Both are compared as given, with no file read, so the caller resolves their links.
  public static func isSealedResource(_ resource: String, inBundle bundle: String) -> Bool {
    resource == (bundle as NSString).appendingPathComponent("Contents/Resources/" + resourceName)
  }
}
