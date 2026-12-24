import Foundation

/// When the app trusts its bundled settings, decided from what the live layer found when it
/// checked the app's own signature.
///
/// The settings name the interpreter and the commands the app runs, and the web folder is
/// the page that asks for them, so both must be the ones the install sealed into the bundle.
/// `Bundle.main` alone cannot tell: for an executable copied out of its bundle it is the
/// executable's own folder, where a plain `page-app.json` passes for the bundled resource. So
/// a release build, the one the install signs, reads the bundled file only once the live
/// layer has checked its own signature, resources included (``Seal``), and then decodes only
/// bytes it read once and found to be the ones that signature seals
/// (``admit(_:digest:isRelease:seal:)``): a file renamed into the bundle between the check
/// and the read is refused. A debug build checks nothing: it is never signed.
public enum SettingsTrust {
  /// The settings file's name in the bundle's `Contents/Resources`.
  public static let resourceName = "page-app.json"
  /// The page's folder in the bundle's `Contents/Resources`.
  public static let webFolder = "web"
  /// Every page app's bundle id is this followed by its manifest's `name`.
  public static let bundleIDPrefix = "local.pageappkit."
  /// The failure when there is no settings file to read.
  public static let missingMessage = "This app has no settings file; reinstall it."
  /// The failure when the bundled file is not the one this app's signature seals.
  public static let unsealedMessage = "This app's signature does not check out; reinstall it."
  /// The failure when the settings file is past ``maxBytes``.
  public static let oversizeMessage = "The app's settings file is too large; reinstall it."
  /// The start of the failure when the settings do not decode.
  public static let unreadableMessage = "The app's settings could not be read; reinstall it."
  /// The most bytes of settings read: the file is a few hundred bytes, so anything past
  /// this is not the install's.
  public static let maxBytes = 1_048_576
  /// The length of a SHA-256 digest, the hash the signature seals each resource with.
  public static let digestLength = 32
  /// The settings file's key in the signature's resource directory, under `files2`.
  public static let sealedResourceKey = "Resources/" + resourceName
  /// The page's key there: the web folder is sealed when its `index.html` is.
  public static let sealedWebIndexKey = "Resources/" + webFolder + "/index.html"
  /// The resource directory's table of sealed files, each a dictionary.
  static let sealedFilesKey = "files2"
  /// A sealed file's SHA-256 in its `files2` entry.
  static let sealedHashKey = "hash2"

  /// What the live layer found when it checked this process's own signature.
  public struct Seal: Equatable, Sendable {
    /// The signature, its sealed resources included, checks out, for the running code and
    /// for the code on disk.
    public let signatureValid: Bool
    /// The signed bundle's id, when it is a page app's and its Info.plist and signing
    /// identifier agree (``bundleID(infoPlist:signing:)``); else nil.
    public let bundleID: String?
    /// The bundled settings file is the signed bundle's own
    /// (``isSealedResource(_:inBundle:)``).
    public let resourceInsideBundle: Bool
    /// The signature seals the web folder's page (``webSealed(resourceDirectory:)``), so a
    /// valid signature vouches for the page as well as the settings.
    public let webSealed: Bool
    /// The SHA-256 the signature seals for the settings file
    /// (``sealedDigest(resourceDirectory:)``), or nil when it seals none.
    public let sealedDigest: Data?

    /// A seal with every part as given.
    public init(
      signatureValid: Bool, bundleID: String?, resourceInsideBundle: Bool, webSealed: Bool,
      sealedDigest: Data?
    ) {
      self.signatureValid = signatureValid
      self.bundleID = bundleID
      self.resourceInsideBundle = resourceInsideBundle
      self.webSealed = webSealed
      self.sealedDigest = sealedDigest
    }

    /// No seal: nothing checked, or nothing signed.
    public static let unchecked = Seal(
      signatureValid: false, bundleID: nil, resourceInsideBundle: false, webSealed: false,
      sealedDigest: nil)

    /// Whether every part holds.
    var holds: Bool {
      signatureValid && bundleID != nil && resourceInsideBundle && webSealed
        && sealedDigest != nil
    }
  }

  /// The file to read, or why none may be.
  public enum Choice: Equatable, Sendable {
    /// Read the settings at this path.
    case read(String)
    /// Read nothing, for the reason given.
    case refused(String)
  }

  /// Why the settings were not admitted.
  public struct Refusal: Error, Equatable, Sendable {
    /// The line the app shows before it quits.
    public let message: String

    /// A refusal saying `message`.
    public init(message: String) {
      self.message = message
    }
  }

  /// The settings file to read: `bundled`, in a release build only while `seal` holds.
  public static func choose(isRelease: Bool, seal: Seal, bundled: String?) -> Choice {
    guard let bundled else { return .refused(missingMessage) }
    return !isRelease || seal.holds ? .read(bundled) : .refused(unsealedMessage)
  }

  /// The settings in `data`, bytes read once from the chosen file, whose SHA-256 is
  /// `digest`; or why they are refused. A release build admits only the bytes `seal`'s
  /// signature seals, and only settings naming the bundle that sealed them.
  public static func admit(
    _ data: Data, digest: Data, isRelease: Bool, seal: Seal
  ) -> Result<AppSettings, Refusal> {
    guard data.count <= maxBytes else { return .failure(Refusal(message: oversizeMessage)) }
    guard !isRelease || (seal.holds && seal.sealedDigest == digest) else {
      return .failure(Refusal(message: unsealedMessage))
    }
    let settings: AppSettings
    do {
      settings = try JSONDecoder().decode(AppSettings.self, from: data)
    } catch {
      return .failure(Refusal(message: "\(unreadableMessage) (\(error))"))
    }
    guard !isRelease || seal.bundleID == bundleIDPrefix + settings.name else {
      return .failure(Refusal(message: unsealedMessage))
    }
    return .success(settings)
  }

  /// The SHA-256 a signature's resource directory seals for the settings file. Nil for any
  /// other shape, a missing entry included, which reads as unsealed.
  public static func sealedDigest(resourceDirectory: Any?) -> Data? {
    sealedHash(resourceDirectory, key: sealedResourceKey)
  }

  /// Whether a signature's resource directory seals the web folder's page.
  public static func webSealed(resourceDirectory: Any?) -> Bool {
    sealedHash(resourceDirectory, key: sealedWebIndexKey) != nil
  }

  /// The `hash2` of `key`'s `files2` entry in `resourceDirectory`, when it is a SHA-256.
  private static func sealedHash(_ resourceDirectory: Any?, key: String) -> Data? {
    guard let directory = resourceDirectory as? [String: Any],
      let files = directory[sealedFilesKey] as? [String: Any],
      let entry = files[key] as? [String: Any],
      let digest = entry[sealedHashKey] as? Data, digest.count == digestLength
    else { return nil }
    return digest
  }

  /// The signed bundle's id: its Info.plist's `CFBundleIdentifier` when the signature's
  /// own identifier is the same and it is a page app's (``bundleIDPrefix`` and a name);
  /// else nil.
  public static func bundleID(infoPlist: String?, signing: String?) -> String? {
    guard let infoPlist, infoPlist == signing, infoPlist.hasPrefix(bundleIDPrefix),
      infoPlist.count > bundleIDPrefix.count
    else { return nil }
    return infoPlist
  }

  /// Whether `resource` is exactly the settings file in `bundle`'s `Contents/Resources`.
  /// Both are compared as given, with no file read, so the caller resolves their links.
  public static func isSealedResource(_ resource: String, inBundle bundle: String) -> Bool {
    resource == (bundle as NSString).appendingPathComponent("Contents/Resources/" + resourceName)
  }
}
