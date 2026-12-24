import CryptoKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// The signature check the release build makes before it trusts its bundled settings,
// at the Security framework. Each bundle is built in a temporary
// folder of the test's own from a copy of `/usr/bin/true` and signed ad hoc with
// `codesign -s -`, which needs no identity and touches nothing outside that folder.

/// The bundle's identifier, as the install forms it: `local.dockkit.<name>`.
private let bundleID = "local.dockkit.example-tool"

/// The Info.plist of a bundle whose executable is `t` and whose identifier is ``bundleID``.
private let infoPlist = """
  <?xml version="1.0" encoding="UTF-8"?>
  <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" \
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
  <plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>\(bundleID)</string>
  <key>CFBundleExecutable</key><string>t</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  </dict></plist>
  """

/// The settings the bundle seals: a dock app's, naming ``bundleID``'s tool.
private let bundledSettings = #"""
  {"name": "example-tool", "display_name": "Example", "scheme": "example-tool-dock",
   "interpreter": "/bin/sh", "entry": "/e/entry.sh",
   "accepts": {"folders": true, "extensions": []}}
  """#

/// `Example.app` in *scratch*: an executable, an Info.plist, and `dock-app.json`, signed
/// ad hoc with resources sealed. Its path.
private func signedBundle(_ scratch: borrowing LiveScratch) throws -> String {
  let bundle = scratch.path("Example.app")
  for folder in ["Contents/MacOS", "Contents/Resources"] {
    try FileManager.default.createDirectory(
      atPath: bundle + "/" + folder, withIntermediateDirectories: true)
  }
  try FileManager.default.copyItem(atPath: "/usr/bin/true", toPath: bundle + "/Contents/MacOS/t")
  try Data(infoPlist.utf8).write(to: URL(filePath: bundle + "/Contents/Info.plist"))
  try Data(bundledSettings.utf8).write(to: URL(filePath: resource(bundle)))
  try codesign(["-f", "-s", "-", "--timestamp=none", bundle])
  return bundle
}

/// The bundle's own settings file.
private func resource(_ bundle: String) -> String {
  bundle + "/Contents/Resources/dock-app.json"
}

/// Run `codesign` with *arguments*, failing the test unless it exits 0 within 30 s.
private func codesign(_ arguments: [String]) throws {
  let process = Process()
  process.executableURL = URL(filePath: "/usr/bin/codesign")
  process.arguments = arguments
  process.standardOutput = FileHandle.nullDevice
  process.standardError = FileHandle.nullDevice
  try process.run()
  let deadline = Date().addingTimeInterval(30)
  while process.isRunning && Date() < deadline {
    Thread.sleep(forTimeInterval: 0.05)
  }
  if process.isRunning { process.terminate() }
  process.waitUntilExit()
  try #require(process.terminationStatus == 0)
}

@Test(.timeLimit(.minutes(1)))
func aSignedBundleSealsItsOwnSettingsFile() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  let expected = SettingsTrust.Seal(
    signatureValid: true, bundleID: bundleID, resourceInsideBundle: true,
    sealedDigest: sha256(Data(bundledSettings.utf8)))
  #expect(seal == expected)
}

// The digest the signature seals for `Resources/dock-app.json` is the SHA-256 of the file
// as it was signed.
@Test(.timeLimit(.minutes(1)))
func theSealedDigestIsTheSHA256OfTheFileAsSigned() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  let signed = try Data(contentsOf: URL(filePath: resource(bundle)))
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  #expect(seal.sealedDigest == sha256(signed))
  #expect(seal.sealedDigest?.count == SettingsTrust.digestLength)
}

@Test(.timeLimit(.minutes(1)))
func aChangedSettingsFileBreaksTheSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try Data(#"{"interpreter": "/bin/sh"}"#.utf8).write(to: URL(filePath: resource(bundle)))
  #expect(!CodeSeal.ofCode(at: bundle, resource: resource(bundle)).signatureValid)
}

// The check-then-read race: the seal is taken while the bundle is intact, then another
// `dock-app.json` is renamed into its `Contents/Resources` before the read. The bytes read
// are not the ones the signature seals, so they are refused, never decoded.
@Test(.timeLimit(.minutes(1)))
func settingsRenamedIntoTheBundleAfterTheCheckAreRefused() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  let intact = SettingsFile.load(
    bundled: resource(bundle), arguments: ["app"], isRelease: true, seal: seal)
  #expect((try? intact.get())?.entry == "/e/entry.sh")
  let swapped = bundledSettings.replacingOccurrences(of: "/e/entry.sh", with: "/e/other.sh")
  try scratch.write(swapped, to: "swap.json")
  #expect(rename(scratch.path("swap.json"), resource(bundle)) == 0)
  let loaded = SettingsFile.load(
    bundled: resource(bundle), arguments: ["app"], isRelease: true, seal: seal)
  guard case .failure(let failure) = loaded else {
    Issue.record("the swapped settings were decoded")
    return
  }
  #expect(failure.message == SettingsTrust.unsealedMessage)
}

/// The SHA-256 of *data*, as bytes.
private func sha256(_ data: Data) -> Data {
  Data(SHA256.hash(data: data))
}

// The executable copied out of its bundle, with a plain settings file beside it, is what
// `Bundle.main` would take for the bundled resource: its signature does not check out
// without its sealed resources, and the file lies in no sealed bundle.
@Test(.timeLimit(.minutes(1)))
func anExecutableCopiedOutOfItsBundleHasNoSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try FileManager.default.createDirectory(
    atPath: scratch.path("copy"), withIntermediateDirectories: false)
  let copy = scratch.path("copy/t")
  try FileManager.default.copyItem(atPath: bundle + "/Contents/MacOS/t", toPath: copy)
  try scratch.write("{}", to: "copy/dock-app.json")
  let seal = CodeSeal.ofCode(at: copy, resource: scratch.path("copy/dock-app.json"))
  #expect(!seal.signatureValid)
  #expect(!seal.resourceInsideBundle)
}

@Test func aPlainFolderHasNoSeal() throws {
  let scratch = try LiveScratch()
  try scratch.write("{}", to: "dock-app.json")
  let seal = CodeSeal.ofCode(at: scratch.folder.path, resource: scratch.path("dock-app.json"))
  #expect(seal == SettingsTrust.Seal.unchecked)
}

// The test runner is no dock app, whatever signs it, so its seal never admits settings.
@Test func theTestRunnerIsNoDockApp() throws {
  let scratch = try LiveScratch()
  try scratch.write("{}", to: "dock-app.json")
  let seal = CodeSeal.ofSelf(resource: scratch.path("dock-app.json"))
  #expect(seal.bundleID == nil)
  #expect(!seal.resourceInsideBundle)
}

/// The running code's check takes flags `SecCodeCheckValidity` accepts: given a static-only
/// flag it refuses before validating, and every release launch would read as unsealed.
@Test func theRunningCodeCheckTakesFlagsItAccepts() throws {
  var running: SecCode?
  #expect(SecCodeCopySelf([], &running) == errSecSuccess)
  let code = try #require(running)
  #expect(SecCodeCheckValidity(code, CodeSeal.runningFlags, nil) != errSecCSInvalidFlags)
}
