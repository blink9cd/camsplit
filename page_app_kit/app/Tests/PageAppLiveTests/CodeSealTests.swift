import CryptoKit
import Foundation
import PageAppCore
import Security
import Testing

@testable import PageAppLive

// The signature check a release build makes before it trusts its bundled settings, at the
// Security framework. Each bundle is built in a temporary folder of the test's own from a
// copy of `/usr/bin/true` and signed ad hoc with `codesign -s -`, which needs no identity
// and touches nothing outside that folder.

/// The bundle's identifier, as the install forms it: `local.pageappkit.<name>`.
private let bundleID = "local.pageappkit.example-page"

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

/// The settings the bundle seals, naming ``bundleID``'s client.
private let bundledSettings = #"""
  {"name": "example-page", "display_name": "Example Page", "python": "/bin/sh",
   "actions": {"echo": {"command": ["{python}", "-c", "cat", "sh", "{request}"],
                        "timeout_seconds": 30, "cancelable": true}}}
  """#

/// `Example.app` in `scratch`: an executable, an Info.plist, `page-app.json`, and (unless
/// `withWeb` is false) `web/index.html`, signed ad hoc with resources sealed. Its path.
private func signedBundle(_ scratch: borrowing LiveScratch, withWeb: Bool = true) throws -> String {
  let bundle = scratch.path("Example.app")
  let folders =
    ["Contents/MacOS", "Contents/Resources"] + (withWeb ? ["Contents/Resources/web"] : [])
  for folder in folders {
    try FileManager.default.createDirectory(
      atPath: bundle + "/" + folder, withIntermediateDirectories: true)
  }
  try FileManager.default.copyItem(atPath: "/usr/bin/true", toPath: bundle + "/Contents/MacOS/t")
  try Data(infoPlist.utf8).write(to: URL(filePath: bundle + "/Contents/Info.plist"))
  try Data(bundledSettings.utf8).write(to: URL(filePath: resource(bundle)))
  if withWeb { try Data("<p>page</p>".utf8).write(to: URL(filePath: index(bundle))) }
  try codesign(["-f", "-s", "-", "--timestamp=none", bundle])
  return bundle
}

/// The bundle's own settings file.
private func resource(_ bundle: String) -> String {
  bundle + "/Contents/Resources/page-app.json"
}

/// The bundle's page.
private func index(_ bundle: String) -> String {
  bundle + "/Contents/Resources/web/index.html"
}

/// Run `codesign` with `arguments`, failing the test unless it exits 0 within 30 s.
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

/// The SHA-256 of `data`, as bytes.
private func sha256(_ data: Data) -> Data {
  Data(SHA256.hash(data: data))
}

@Test(.timeLimit(.minutes(1)))
func aSignedBundleSealsItsSettingsAndItsWebFolder() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  let expected = SettingsTrust.Seal(
    signatureValid: true, bundleID: bundleID, resourceInsideBundle: true, webSealed: true,
    sealedDigest: sha256(Data(bundledSettings.utf8)))
  #expect(seal == expected)
}

@Test(.timeLimit(.minutes(1)))
func aChangedPageBreaksTheSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try Data("<p>changed</p>".utf8).write(to: URL(filePath: index(bundle)))
  #expect(!CodeSeal.ofCode(at: bundle, resource: resource(bundle)).signatureValid)
}

@Test(.timeLimit(.minutes(1)))
func aFileAddedToTheWebFolderBreaksTheSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try Data("x".utf8).write(to: URL(filePath: bundle + "/Contents/Resources/web/extra.js"))
  #expect(!CodeSeal.ofCode(at: bundle, resource: resource(bundle)).signatureValid)
}

@Test(.timeLimit(.minutes(1)))
func aBundleWithNoWebFolderDoesNotSealOne() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch, withWeb: false)
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  #expect(seal.signatureValid)
  #expect(!seal.webSealed)
  #expect(
    SettingsTrust.choose(isRelease: true, seal: seal, bundled: resource(bundle))
      == .refused(SettingsTrust.unsealedMessage))
}

@Test(.timeLimit(.minutes(1)))
func aChangedSettingsFileBreaksTheSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try Data(#"{"python": "/bin/sh"}"#.utf8).write(to: URL(filePath: resource(bundle)))
  #expect(!CodeSeal.ofCode(at: bundle, resource: resource(bundle)).signatureValid)
}

// The check-then-read race: the seal is taken while the bundle is intact, then another
// `page-app.json` is renamed into place before the read. The bytes read are not the ones
// the signature seals, so they are refused, never decoded.
@Test(.timeLimit(.minutes(1)))
func settingsRenamedIntoTheBundleAfterTheCheckAreRefused() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  let seal = CodeSeal.ofCode(at: bundle, resource: resource(bundle))
  let intact = SettingsFile.load(bundled: resource(bundle), isRelease: true, seal: seal)
  #expect((try? intact.get())?.name == "example-page")
  let swapped = bundledSettings.replacingOccurrences(of: "/bin/sh", with: "/bin/zsh")
  try Data(swapped.utf8).write(to: URL(filePath: scratch.path("swap.json")))
  #expect(rename(scratch.path("swap.json"), resource(bundle)) == 0)
  let loaded = SettingsFile.load(bundled: resource(bundle), isRelease: true, seal: seal)
  guard case .failure(let refusal) = loaded else {
    Issue.record("the swapped settings were decoded")
    return
  }
  #expect(refusal.message == SettingsTrust.unsealedMessage)
}

@Test(.timeLimit(.minutes(1)))
func aLinkedSettingsFileIsNotReadInARelease() throws {
  let scratch = try LiveScratch()
  try Data(bundledSettings.utf8).write(to: URL(filePath: scratch.path("real.json")))
  let link = scratch.path("page-app.json")
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: "real.json")
  let loaded = SettingsFile.load(bundled: link, isRelease: true, seal: .unchecked)
  #expect((try? loaded.get()) == nil)
  let debug = SettingsFile.load(bundled: link, isRelease: false, seal: .unchecked)
  #expect((try? debug.get())?.name == "example-page")
}

@Test(.timeLimit(.minutes(1)))
func anExecutableCopiedOutOfItsBundleHasNoSeal() throws {
  let scratch = try LiveScratch()
  let bundle = try signedBundle(scratch)
  try FileManager.default.createDirectory(
    atPath: scratch.path("copy"), withIntermediateDirectories: false)
  let copy = scratch.path("copy/t")
  try FileManager.default.copyItem(atPath: bundle + "/Contents/MacOS/t", toPath: copy)
  try Data("{}".utf8).write(to: URL(filePath: scratch.path("copy/page-app.json")))
  let seal = CodeSeal.ofCode(at: copy, resource: scratch.path("copy/page-app.json"))
  #expect(!seal.signatureValid)
  #expect(!seal.resourceInsideBundle)
}

@Test func aPlainFolderHasNoSeal() throws {
  let scratch = try LiveScratch()
  try Data("{}".utf8).write(to: URL(filePath: scratch.path("page-app.json")))
  let seal = CodeSeal.ofCode(at: scratch.folder.path, resource: scratch.path("page-app.json"))
  #expect(seal == SettingsTrust.Seal.unchecked)
}

// The test runner is no page app, whatever signs it, so its seal never admits settings.
@Test func theTestRunnerIsNoPageApp() throws {
  let scratch = try LiveScratch()
  try Data("{}".utf8).write(to: URL(filePath: scratch.path("page-app.json")))
  let seal = CodeSeal.ofSelf(resource: scratch.path("page-app.json"))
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
