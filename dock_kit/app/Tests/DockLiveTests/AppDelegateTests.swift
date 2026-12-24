import AppKit
import CryptoKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// The delegate's URL Apple event and the settings it reads, at the live layer. The
// settings name `/bin/sh` and a script in a temporary folder of the test's own, which
// only leaves a marker file when it is run, so a command the app starts is seen without
// running the tool's real entry.

/// The settings JSON for *scratch*: folders accepted, the interpreter `/bin/sh`, and the
/// entry `entry.sh`, which leaves `ran` beside it whenever it runs.
private func settingsText(_ scratch: borrowing LiveScratch) -> String {
  #"""
  {"name": "example-tool", "display_name": "Example", "scheme": "example-tool-dock",
   "interpreter": "/bin/sh", "entry": "\#(scratch.path("entry.sh"))",
   "accepts": {"folders": true, "extensions": []}}
  """#
}

/// The settings for *scratch*, its entry script written and a folder `Album` made, an item
/// the settings accept.
private func liveSettings(_ scratch: borrowing LiveScratch) throws -> AppSettings {
  try scratch.write("touch \"$(dirname \"$0\")/ran\"\nexit 1\n", to: "entry.sh")
  try FileManager.default.createDirectory(
    atPath: scratch.path("Album"), withIntermediateDirectories: false)
  return try JSONDecoder().decode(AppSettings.self, from: Data(settingsText(scratch).utf8))
}

/// A URL Apple event (`kAEGetURL`) whose direct object is *text*.
private func urlEvent(_ text: String) -> NSAppleEventDescriptor {
  let event = NSAppleEventDescriptor.appleEvent(
    withEventClass: AEEventClass(kInternetEventClass), eventID: AEEventID(kAEGetURL),
    targetDescriptor: nil, returnID: AEReturnID(kAutoGenerateReturnID),
    transactionID: AETransactionID(kAnyTransactionID))
  event.setParam(NSAppleEventDescriptor(string: text), forKeyword: AEKeyword(keyDirectObject))
  return event
}

/// Whether the entry script ran within a second: long enough for a held task to start it.
@MainActor
private func entryRan(_ scratch: borrowing LiveScratch) async -> Bool {
  let marker = scratch.path("ran")
  return await eventually(within: 1) { FileManager.default.fileExists(atPath: marker) }
}

// A `file:` URL sent as a URL Apple event (`open <file URL>`, by any process) is never an
// item: the delegate hands it to `receiveURLEvent`, never to `receive`, so nothing is
// queued and no command starts.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aFileURLSentAsAURLEventQueuesNothing() async throws {
  _ = NSApplication.shared
  let scratch = try LiveScratch()
  let delegate = AppDelegate(loaded: .success(try liveSettings(scratch)))
  let album = URL(filePath: scratch.path("Album"), directoryHint: .isDirectory)
  delegate.handleGetURL(urlEvent(album.absoluteString), withReplyEvent: .null())
  let model = try #require(delegate.model)
  #expect(model.statusLine == model.ignoredText)
  #expect(!(await entryRan(scratch)))
  #expect(model.sheet == nil && model.pendingJob == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theModelIgnoresAFileURLFromAURLEvent() async throws {
  let scratch = try LiveScratch()
  let model = StatusModel(settings: try liveSettings(scratch))
  model.receiveURLEvent([URL(filePath: scratch.path("Album"), directoryHint: .isDirectory)])
  #expect(model.statusLine == model.ignoredText)
  #expect(!(await entryRan(scratch)))
  #expect(model.sheet == nil && model.pendingJob == nil)
}

// The settings file the delegate reads: the bundle's own whenever it has one, `--settings`
// only in a debug build with no bundled file, and a failure otherwise. A release build
// reads the bundled file only behind its seal.
@Test func theBundledSettingsFileIsReadOverTheOption() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "bundled.json")
  try scratch.write("{}", to: "other.json")
  let arguments = ["app", "--settings", scratch.path("other.json")]
  let seal = sealed(settingsText(scratch))
  for (release, seal) in [(false, SettingsTrust.Seal.unchecked), (true, seal)] {
    let loaded = SettingsFile.load(
      bundled: scratch.path("bundled.json"), arguments: arguments, isRelease: release,
      seal: seal)
    #expect((try? loaded.get())?.interpreter == "/bin/sh")
  }
}

@Test func theOptionIsReadOnlyByADebugBuild() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "named.json")
  let arguments = ["app", "--settings", scratch.path("named.json")]
  let honored = SettingsFile.load(
    bundled: nil, arguments: arguments, isRelease: false, seal: .unchecked)
  #expect((try? honored.get())?.entry == scratch.path("entry.sh"))
  let ignored = SettingsFile.load(
    bundled: nil, arguments: arguments, isRelease: true, seal: sealed(settingsText(scratch)))
  #expect(failureMessage(ignored) == "This app has no settings file; reinstall it.")
}

@Test func aReleaseBuildRefusesABundledFileItsSealDoesNotHold() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "bundled.json")
  let loaded = SettingsFile.load(
    bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: true,
    seal: .unchecked)
  #expect(failureMessage(loaded) == "This app's signature does not check out; reinstall it.")
}

@Test func aReleaseBuildRefusesSettingsNamingAnotherBundle() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "bundled.json")
  let other = sealed(settingsText(scratch), bundleID: "local.dockkit.other-tool")
  let loaded = SettingsFile.load(
    bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: true, seal: other)
  #expect(failureMessage(loaded) == "This app's signature does not check out; reinstall it.")
}

// The bytes decoded are the bytes read, once, and a release build decodes them only when
// they are the ones the signature seals.
@Test func aReleaseBuildRefusesBytesTheSignatureDoesNotSeal() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "bundled.json")
  let loaded = SettingsFile.load(
    bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: true,
    seal: sealed(settingsText(scratch) + " "))
  #expect(failureMessage(loaded) == "This app's signature does not check out; reinstall it.")
}

@Test func aReleaseBuildRefusesASettingsFileThatIsALink() throws {
  let scratch = try LiveScratch()
  try scratch.write(settingsText(scratch), to: "real.json")
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("bundled.json"), withDestinationPath: scratch.path("real.json"))
  let seal = sealed(settingsText(scratch))
  let release = SettingsFile.load(
    bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: true, seal: seal)
  #expect(failureMessage(release) == SettingsFile.unreadableMessage)
  let debug = SettingsFile.load(
    bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: false,
    seal: .unchecked)
  #expect((try? debug.get())?.interpreter == "/bin/sh")
}

@Test func aSettingsFilePastItsCapIsRefusedUnread() throws {
  let scratch = try LiveScratch()
  let text = String(repeating: " ", count: SettingsTrust.maxBytes) + settingsText(scratch)
  try scratch.write(text, to: "bundled.json")
  for (release, seal) in [(false, SettingsTrust.Seal.unchecked), (true, sealed(text))] {
    let loaded = SettingsFile.load(
      bundled: scratch.path("bundled.json"), arguments: ["app"], isRelease: release,
      seal: seal)
    #expect(failureMessage(loaded) == SettingsFile.oversizeMessage)
  }
}

@Test func aMissingSettingsFileIsAFailure() throws {
  let scratch = try LiveScratch()
  let loaded = SettingsFile.load(
    bundled: scratch.path("missing.json"), arguments: ["app"], isRelease: false,
    seal: .unchecked)
  #expect(failureMessage(loaded) == SettingsFile.unreadableMessage)
}

@Test func anUnreadableSettingsFileIsAFailure() throws {
  let scratch = try LiveScratch()
  try scratch.write("not json", to: "broken.json")
  let loaded = SettingsFile.load(
    bundled: scratch.path("broken.json"), arguments: ["app"], isRelease: false,
    seal: .unchecked)
  #expect(failureMessage(loaded)?.hasPrefix("The settings could not be read: ") == true)
}

// The build kind follows the compiler's own configuration, not a second `#if DEBUG`: the
// standard library's assert configuration is debug exactly in an unoptimized debug build.
@Test func theBuildIsAReleaseOneExactlyWhenAssertsAreNotDebug() {
  #expect(SettingsFile.isRelease == !_isDebugAssertConfiguration())
}

/// A seal that holds for the bundle *bundleID*, its signature sealing the bytes of *text*.
private func sealed(
  _ text: String, bundleID: String = "local.dockkit.example-tool"
) -> SettingsTrust.Seal {
  SettingsTrust.Seal(
    signatureValid: true, bundleID: bundleID, resourceInsideBundle: true,
    sealedDigest: Data(SHA256.hash(data: Data(text.utf8))))
}

/// The failure's message, or nil when *loaded* succeeded.
private func failureMessage(_ loaded: Result<AppSettings, SettingsFile.Failure>) -> String? {
  guard case .failure(let failure) = loaded else { return nil }
  return failure.message
}
