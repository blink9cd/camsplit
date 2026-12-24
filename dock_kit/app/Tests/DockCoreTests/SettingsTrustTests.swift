import DockCore
import Foundation
import Testing

// Which settings file the app reads, and when it trusts the bundled one. A release
// executable copied out of its bundle finds a plain `dock-app.json` beside it as its
// "bundled" settings, so a release build reads the bundled file only once its own
// signature, resources included, checks out, the file lies in the sealed bundle's
// `Contents/Resources`, and the bundle is a dock app's.

private let bundledPath = "/Applications/Example.app/Contents/Resources/dock-app.json"
private let optionArguments = ["app", "--settings", "/s/dock-app.json"]
private let sealedDigest = Data(repeating: 0xAB, count: SettingsTrust.digestLength)
private let sealed = SettingsTrust.Seal(
  signatureValid: true, bundleID: "local.dockkit.example-tool", resourceInsideBundle: true,
  sealedDigest: sealedDigest)

@Test func aReleaseBuildReadsTheBundledFileOnlyWhenItsSealHolds() {
  #expect(choose(release: true, seal: sealed, bundled: bundledPath) == .read(bundledPath))
}

@Test func aReleaseBuildRefusesTheBundledFileWhenAnyPartOfTheSealFails() {
  let broken = [
    SettingsTrust.Seal(
      signatureValid: false, bundleID: "local.dockkit.example-tool", resourceInsideBundle: true,
      sealedDigest: sealedDigest),
    SettingsTrust.Seal(
      signatureValid: true, bundleID: nil, resourceInsideBundle: true, sealedDigest: sealedDigest),
    SettingsTrust.Seal(
      signatureValid: true, bundleID: "local.dockkit.example-tool", resourceInsideBundle: false,
      sealedDigest: sealedDigest),
    SettingsTrust.Seal(
      signatureValid: true, bundleID: "local.dockkit.example-tool", resourceInsideBundle: true,
      sealedDigest: nil),
    SettingsTrust.Seal.unchecked,
  ]
  for seal in broken {
    #expect(
      choose(release: true, seal: seal, bundled: bundledPath)
        == .refused(SettingsTrust.unsealedMessage))
  }
}

@Test func aReleaseBuildWithNoBundledFileNeverReadsTheOption() {
  for seal in [sealed, SettingsTrust.Seal.unchecked] {
    #expect(
      choose(release: true, seal: seal, bundled: nil) == .refused(SettingsTrust.missingMessage))
  }
}

@Test func aDebugBuildReadsTheBundledFileOrTheOptionWithoutASeal() {
  let unchecked = SettingsTrust.Seal.unchecked
  #expect(choose(release: false, seal: unchecked, bundled: bundledPath) == .read(bundledPath))
  #expect(choose(release: false, seal: unchecked, bundled: nil) == .read("/s/dock-app.json"))
  #expect(
    SettingsTrust.choose(isRelease: false, seal: unchecked, bundled: nil, arguments: ["app"])
      == .refused(SettingsTrust.missingMessage))
}

@Test func theMessagesSayToReinstall() {
  #expect(SettingsTrust.missingMessage == "This app has no settings file; reinstall it.")
  #expect(SettingsTrust.unsealedMessage == "This app's signature does not check out; reinstall it.")
}

// The settings read must name the bundle that sealed them: `local.dockkit.<name>`.
@Test func aReleaseBuildAdmitsOnlySettingsNamingTheSealedBundle() {
  #expect(SettingsTrust.admits(name: "example-tool", isRelease: true, seal: sealed))
  #expect(!SettingsTrust.admits(name: "other-tool", isRelease: true, seal: sealed))
  #expect(!SettingsTrust.admits(name: "example-tool", isRelease: true, seal: .unchecked))
  #expect(SettingsTrust.admits(name: "other-tool", isRelease: false, seal: .unchecked))
}

@Test func theBundleIDIsADockAppsOnlyWhenItsInfoAndSigningAgree() {
  let id = "local.dockkit.example-tool"
  #expect(SettingsTrust.bundleID(infoPlist: id, signing: id) == id)
  #expect(SettingsTrust.bundleID(infoPlist: id, signing: "local.dockkit.other") == nil)
  #expect(SettingsTrust.bundleID(infoPlist: nil, signing: id) == nil)
  #expect(SettingsTrust.bundleID(infoPlist: id, signing: nil) == nil)
  #expect(SettingsTrust.bundleID(infoPlist: "com.example.t", signing: "com.example.t") == nil)
  #expect(SettingsTrust.bundleID(infoPlist: "local.dockkit.", signing: "local.dockkit.") == nil)
}

@Test func theResourceMustBeTheSealedBundlesOwnSettingsFile() {
  let bundle = "/Applications/Example.app"
  #expect(SettingsTrust.isSealedResource(bundledPath, inBundle: bundle))
  #expect(SettingsTrust.isSealedResource(bundledPath, inBundle: bundle + "/"))
  #expect(!SettingsTrust.isSealedResource("/tmp/copy/dock-app.json", inBundle: "/tmp/copy/t"))
  #expect(!SettingsTrust.isSealedResource(bundledPath, inBundle: "/Applications/Other.app"))
  #expect(
    !SettingsTrust.isSealedResource(
      "/Applications/Example.app/Contents/Resources/x/dock-app.json", inBundle: bundle))
}

// The bytes decoded are the bytes read once, and a release build decodes them only when
// their digest is the one the signature seals for `Resources/dock-app.json`: a file
// renamed into the bundle after the signature check is refused.
@Test func aReleaseBuildAcceptsOnlyBytesWhoseDigestTheSignatureSeals() {
  #expect(SettingsTrust.accepts(digest: sealedDigest, isRelease: true, seal: sealed))
  let other = Data(repeating: 0xCD, count: SettingsTrust.digestLength)
  #expect(!SettingsTrust.accepts(digest: other, isRelease: true, seal: sealed))
  #expect(!SettingsTrust.accepts(digest: Data(), isRelease: true, seal: sealed))
  #expect(!SettingsTrust.accepts(digest: sealedDigest, isRelease: true, seal: .unchecked))
}

@Test func aDebugBuildAcceptsAnyBytes() {
  #expect(SettingsTrust.accepts(digest: Data(), isRelease: false, seal: .unchecked))
}

// The resource directory's `files2` maps `Resources/dock-app.json` to `{hash2: <SHA-256>}`
// (seen on a bundle signed with `codesign -s -`). Any other shape is unsealed.
@Test func theSealedDigestIsTheSettingsFilesHash2() {
  let directory: [String: Any] = [
    "files2": ["Resources/dock-app.json": ["hash2": sealedDigest]]
  ]
  #expect(SettingsTrust.sealedDigest(resourceDirectory: directory) == sealedDigest)
}

@Test func aResourceDirectoryOfAnotherShapeSealsNothing() {
  let shapes: [Any?] = [
    nil,
    "not a dictionary",
    [String: Any](),
    ["files2": "not a dictionary"],
    ["files2": ["Resources/other.json": ["hash2": sealedDigest]]],
    ["files2": ["Resources/dock-app.json": sealedDigest]],
    ["files2": ["Resources/dock-app.json": ["hash": sealedDigest]]],
    ["files2": ["Resources/dock-app.json": ["hash2": "not data"]]],
    ["files2": ["Resources/dock-app.json": ["hash2": Data(repeating: 1, count: 20)]]],
    ["files": ["Resources/dock-app.json": Data(repeating: 1, count: 20)]],
  ]
  for shape in shapes {
    #expect(SettingsTrust.sealedDigest(resourceDirectory: shape) == nil)
  }
}

@Test func theSettingsFileHasASizeCapAndADigestKey() {
  #expect(SettingsTrust.maxBytes == 1_048_576)
  #expect(SettingsTrust.digestLength == 32)
  #expect(SettingsTrust.sealedResourceKey == "Resources/dock-app.json")
}

/// ``SettingsTrust/choose(isRelease:seal:bundled:arguments:)`` with the option in argv.
private func choose(
  release: Bool, seal: SettingsTrust.Seal, bundled: String?
) -> SettingsTrust.Choice {
  SettingsTrust.choose(
    isRelease: release, seal: seal, bundled: bundled, arguments: optionArguments)
}
