// Reads the baked settings behind the bundle's own signature.
//
// Excluded from coverage as a real-host seam: it reads one file and hashes it. What may be
// read and decoded is `SettingsTrust`'s, in PageAppCore at 100%; PageAppLiveTests prove this
// file on signed bundles, a swapped file, and a link.
import CryptoKit
import Foundation
import PageAppCore

/// The settings this process runs from, or why it may not run.
public enum SettingsFile {
  /// Whether this is a release build, the one the install signs. SwiftPM defines `DEBUG`
  /// in its debug configuration only, and the install builds `-c release`.
  #if DEBUG
    public static let isRelease = false
  #else
    public static let isRelease = true
  #endif

  /// The bundle's settings, admitted only when a release build's own signature seals them
  /// and its page (``CodeSeal``).
  public static func load() -> Result<AppSettings, SettingsTrust.Refusal> {
    let bundled = Bundle.main.url(
      forResource: SettingsTrust.resourceName, withExtension: nil)?.path
    let seal = isRelease ? bundled.map { CodeSeal.ofSelf(resource: $0) } ?? .unchecked : .unchecked
    return load(bundled: bundled, isRelease: isRelease, seal: seal)
  }

  /// The settings in the file ``SettingsTrust/choose(isRelease:seal:bundled:)`` picks, read
  /// once, and admitted from those bytes alone (``SettingsTrust/admit(_:digest:isRelease:seal:)``),
  /// so a file renamed into the bundle after the signature check is refused.
  public static func load(
    bundled: String?, isRelease: Bool, seal: SettingsTrust.Seal
  ) -> Result<AppSettings, SettingsTrust.Refusal> {
    switch SettingsTrust.choose(isRelease: isRelease, seal: seal, bundled: bundled) {
    case .refused(let message):
      return .failure(SettingsTrust.Refusal(message: message))
    case .read(let path):
      guard let data = bytes(at: path, isRelease: isRelease) else {
        return .failure(SettingsTrust.Refusal(message: SettingsTrust.missingMessage))
      }
      let digest = Data(SHA256.hash(data: data))
      return SettingsTrust.admit(data, digest: digest, isRelease: isRelease, seal: seal)
    }
  }

  /// The regular file at `path`, read once and no further than one byte past the limit; a
  /// release build opens it without following a final link. Nil when it cannot be read.
  static func bytes(at path: String, isRelease: Bool) -> Data? {
    let descriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | (isRelease ? O_NOFOLLOW : 0))
    guard descriptor >= 0 else { return nil }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    var status = stat()
    guard fstat(descriptor, &status) == 0, status.st_mode & S_IFMT == S_IFREG else { return nil }
    return try? handle.read(upToCount: SettingsTrust.maxBytes + 1) ?? Data()
  }
}
