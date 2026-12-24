import Foundation
import Testing

@testable import PageAppCore

// The launch-time trust decision: a release build reads its bundled settings only while its
// own signature checks out, seals both the settings file and the web folder, names a page
// app's bundle id, and seals the very bytes read. A debug build checks nothing.

/// A digest of the right length, every byte `byte`.
private func digest(_ byte: UInt8) -> Data {
  Data(repeating: byte, count: SettingsTrust.digestLength)
}

/// A seal where every part holds, for the bundle `local.pageappkit.example-tool`.
private let holding = SettingsTrust.Seal(
  signatureValid: true, bundleID: "local.pageappkit.example-tool", resourceInsideBundle: true,
  webSealed: true, sealedDigest: digest(1))

/// `holding` with one part changed.
private func seal(
  valid: Bool = true, bundleID: String? = "local.pageappkit.example-tool",
  inside: Bool = true, web: Bool = true, sealed: Data? = digest(1)
) -> SettingsTrust.Seal {
  SettingsTrust.Seal(
    signatureValid: valid, bundleID: bundleID, resourceInsideBundle: inside, webSealed: web,
    sealedDigest: sealed)
}

@Test func aHoldingSealChoosesTheBundledFile() {
  #expect(SettingsTrust.choose(isRelease: true, seal: holding, bundled: "/b/s") == .read("/b/s"))
}

@Test(arguments: [
  seal(valid: false), seal(bundleID: nil), seal(inside: false), seal(web: false),
  seal(sealed: nil),
])
func aReleaseBuildRefusesWhenAnyPartFails(_ broken: SettingsTrust.Seal) {
  #expect(
    SettingsTrust.choose(isRelease: true, seal: broken, bundled: "/b/s")
      == .refused(SettingsTrust.unsealedMessage))
}

@Test func noBundledFileIsMissingInEitherBuild() {
  for isRelease in [true, false] {
    #expect(
      SettingsTrust.choose(isRelease: isRelease, seal: holding, bundled: nil)
        == .refused(SettingsTrust.missingMessage))
  }
}

@Test func aDebugBuildReadsTheBundledFileUnchecked() {
  #expect(
    SettingsTrust.choose(isRelease: false, seal: .unchecked, bundled: "/b/s") == .read("/b/s"))
}

@Test func theSealedDigestIsReadFromFilesTwo() {
  let directory: [String: Any] = [
    "files2": [SettingsTrust.sealedResourceKey: ["hash2": digest(7)]]
  ]
  #expect(SettingsTrust.sealedDigest(resourceDirectory: directory) == digest(7))
}

@Test(arguments: [0, 1, 2, 3, 4])
func anyOtherShapeHasNoSealedDigest(_ shape: Int) {
  let shapes: [Any?] = [
    nil, ["files2": "x"], ["files2": [:] as [String: Any]],
    ["files2": [SettingsTrust.sealedResourceKey: ["hash2": Data([1])]]],
    ["files2": [SettingsTrust.sealedResourceKey: "x"]],
  ]
  #expect(SettingsTrust.sealedDigest(resourceDirectory: shapes[shape]) == nil)
}

@Test func theWebFolderIsSealedWhenItsIndexIs() {
  let sealed: [String: Any] = ["files2": [SettingsTrust.sealedWebIndexKey: ["hash2": digest(2)]]]
  #expect(SettingsTrust.webSealed(resourceDirectory: sealed))
  let other: [String: Any] = ["files2": [SettingsTrust.sealedResourceKey: ["hash2": digest(2)]]]
  #expect(!SettingsTrust.webSealed(resourceDirectory: other))
  #expect(!SettingsTrust.webSealed(resourceDirectory: nil))
}

@Test func theBundleIDMustAgreeAndBeAPageApps() {
  let id = "local.pageappkit.example-tool"
  #expect(SettingsTrust.bundleID(infoPlist: id, signing: id) == id)
  #expect(SettingsTrust.bundleID(infoPlist: id, signing: "other") == nil)
  #expect(SettingsTrust.bundleID(infoPlist: nil, signing: id) == nil)
  #expect(SettingsTrust.bundleID(infoPlist: "local.other.x", signing: "local.other.x") == nil)
  let bare = SettingsTrust.bundleIDPrefix
  #expect(SettingsTrust.bundleID(infoPlist: bare, signing: bare) == nil)
}

@Test func theResourceMustBeTheBundlesOwn() {
  #expect(
    SettingsTrust.isSealedResource("/A.app/Contents/Resources/page-app.json", inBundle: "/A.app"))
  #expect(!SettingsTrust.isSealedResource("/A.app/page-app.json", inBundle: "/A.app"))
}

@Test func admitDecodesSealedBytesNamingTheBundle() throws {
  let data = Data(settingsText.utf8)
  let admitted = try SettingsTrust.admit(data, digest: digest(1), isRelease: true, seal: holding)
    .get()
  #expect(admitted.name == "example-tool")
}

@Test func admitRefusesBytesTheSignatureDoesNotSeal() {
  let result = SettingsTrust.admit(
    Data(settingsText.utf8), digest: digest(9), isRelease: true, seal: holding)
  #expect(refusal(result) == SettingsTrust.unsealedMessage)
}

@Test func admitRefusesSettingsNamingAnotherBundle() {
  let other = seal(bundleID: "local.pageappkit.other")
  let result = SettingsTrust.admit(
    Data(settingsText.utf8), digest: digest(1), isRelease: true, seal: other)
  #expect(refusal(result) == SettingsTrust.unsealedMessage)
}

@Test func admitRefusesOversizeAndUndecodableBytes() {
  let big = Data(count: SettingsTrust.maxBytes + 1)
  #expect(
    refusal(SettingsTrust.admit(big, digest: digest(1), isRelease: false, seal: .unchecked))
      == SettingsTrust.oversizeMessage)
  let bad = SettingsTrust.admit(Data("{}".utf8), digest: digest(1), isRelease: false, seal: holding)
  #expect(refusal(bad)?.hasPrefix(SettingsTrust.unreadableMessage) == true)
}

@Test func aDebugBuildAdmitsAnyDecodableSettings() throws {
  let result = SettingsTrust.admit(
    Data(settingsText.utf8), digest: digest(5), isRelease: false, seal: .unchecked)
  #expect(try result.get().displayName == "Example Tool")
}

/// The refusal's message, or nil when the settings were admitted.
private func refusal(_ result: Result<AppSettings, SettingsTrust.Refusal>) -> String? {
  if case .failure(let refusal) = result { return refusal.message }
  return nil
}
