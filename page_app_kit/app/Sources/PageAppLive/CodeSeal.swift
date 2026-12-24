// The check a release build makes on its own signature before it trusts its bundled
// settings and page (`SettingsTrust`, in PageAppCore, decides from what this finds).
//
// Excluded from coverage as a real-host seam: it only hands this process, or a path, to the
// Security framework. PageAppLiveTests prove it on bundles signed ad hoc in a temporary
// folder, on an executable copied out of one, and on a plain folder.
import Foundation
import PageAppCore
import Security

/// This process's own signature, read from the running code and the code on disk.
public enum CodeSeal {
  /// The code on disk's check: strict validation of every architecture, resources
  /// included. The default validity check seals the bundle's resources (the web folder and
  /// the settings among them), and no flag here turns that off: `kSecCSDoNotValidateResources`
  /// is never passed, so a changed or added file in the web folder fails it. No requirement
  /// is given: the install signs with a local identity, and what matters here is that the
  /// bundle is unchanged since it was signed.
  static let flags = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures)

  /// The running code's check. `kSecCSCheckAllArchitectures` is a static-code flag, and
  /// `SecCodeCheckValidity` refuses it with `errSecCSInvalidFlags` before validating
  /// anything, so the dynamic check takes strict validation alone.
  static let runningFlags = SecCSFlags(rawValue: kSecCSStrictValidate)

  /// The signing information that carries the resource directory; only the internal
  /// information holds it.
  static let informationFlags = SecCSFlags(rawValue: kSecCSInternalInformation)

  /// The resource directory's key in the signing information. The SDK declares no public
  /// constant for it, so its value is named here; a dictionary without it reads as unsealed.
  static let resourceDirectoryKey = "ResourceDirectory"

  /// The seal of the code this process runs from, for the settings file `resource`: the
  /// running code must be valid (`SecCodeCheckValidity`) as well as its code on disk
  /// (`SecStaticCodeCheckValidity`, resources included).
  public static func ofSelf(resource: String) -> SettingsTrust.Seal {
    var running: SecCode?
    var code: SecStaticCode?
    guard SecCodeCopySelf([], &running) == errSecSuccess, let running,
      SecCodeCopyStaticCode(running, [], &code) == errSecSuccess, let code
    else { return .unchecked }
    let found = seal(of: code, resource: resource)
    let runningValid = SecCodeCheckValidity(running, runningFlags, nil) == errSecSuccess
    return SettingsTrust.Seal(
      signatureValid: found.signatureValid && runningValid, bundleID: found.bundleID,
      resourceInsideBundle: found.resourceInsideBundle, webSealed: found.webSealed,
      sealedDigest: found.sealedDigest)
  }

  /// The seal of the code at `path` (a bundle or an executable), for `resource`; none when
  /// the path holds no code.
  public static func ofCode(at path: String, resource: String) -> SettingsTrust.Seal {
    var code: SecStaticCode?
    guard SecStaticCodeCreateWithPath(URL(filePath: path) as CFURL, [], &code) == errSecSuccess,
      let code
    else { return .unchecked }
    return seal(of: code, resource: resource)
  }

  /// What `code`'s signature says: whether it checks out, its bundle id, whether `resource`
  /// is its bundle's own settings file (both paths with every link resolved), whether it
  /// seals the web folder, and the SHA-256 it seals for the settings. The digest comes from
  /// the same `SecStaticCode` the validity check just passed.
  private static func seal(of code: SecStaticCode, resource: String) -> SettingsTrust.Seal {
    let valid = SecStaticCodeCheckValidity(code, flags, nil) == errSecSuccess
    var information: CFDictionary?
    SecCodeCopySigningInformation(code, informationFlags, &information)
    let info = information as? [String: Any] ?? [:]
    let plist = info[kSecCodeInfoPList as String] as? [String: Any]
    var location: CFURL?
    SecCodeCopyPath(code, [], &location)
    let bundle = (location as URL?).flatMap(canonicalPath)
    let file = canonicalPath(URL(filePath: resource))
    let directory = info[resourceDirectoryKey]
    return SettingsTrust.Seal(
      signatureValid: valid,
      bundleID: SettingsTrust.bundleID(
        infoPlist: plist?["CFBundleIdentifier"] as? String,
        signing: info[kSecCodeInfoIdentifier as String] as? String),
      resourceInsideBundle: bundle.flatMap { bundle in
        file.map { SettingsTrust.isSealedResource($0, inBundle: bundle) }
      } ?? false,
      webSealed: SettingsTrust.webSealed(resourceDirectory: directory),
      sealedDigest: SettingsTrust.sealedDigest(resourceDirectory: directory))
  }

  /// `url`'s path with every link resolved, or nil when it does not exist.
  static func canonicalPath(_ url: URL) -> String? {
    guard let resolved = realpath(url.path(percentEncoded: false), nil) else { return nil }
    defer { free(resolved) }
    return String(cString: resolved)
  }
}
