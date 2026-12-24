import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// The bridge's backend half at its real process and file boundaries: each action is a
// /bin/sh script reading the request file the bridge wrote into a temporary folder of the
// test's own, run through the live process runner.

/// An envelope the echo backend prints back, since it is the request itself.
private var envelope: [String: Any] {
  [
    "schema": 1, "action": "echo", "exit": 0, "report": "echoed / done", "warnings": [],
    "result": ["n": 1],
  ]
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func test_echo_backend_roundtrip() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["echo": shellAction(#"cat "$1""#)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-1", "echo", envelope))
  #expect(await eventually { received.reply("r-1") != nil })
  let reply = received.reply("r-1")
  #expect(reply?["ok"] as? Bool == true)
  #expect(bodyOf(reply)["report"] as? String == "echoed / done")
  #expect((bodyOf(reply)["result"] as? [String: Any])?["n"] as? Int == 1)
  #expect(!bridge.isRunning)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func test_request_file_is_0600_and_removed() async throws {
  let scratch = try LiveScratch()
  let script = #"printf '{"schema": 1, "mode": "%s", "path": "%s"}' "$(stat -f %Lp "$1")" "$1""#
  let settings = try liveSettings(actions: ["mode": shellAction(script)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-2", "mode"))
  #expect(await eventually { received.reply("r-2") != nil })
  let body = bodyOf(received.reply("r-2"))
  #expect(body["mode"] as? String == "600")
  let path = try #require(body["path"] as? String)
  #expect(path.hasPrefix(scratch.requests.path))
  #expect(!FileManager.default.fileExists(atPath: path))
  let left = try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path)
  #expect(left.isEmpty)
  let folderMode =
    try FileManager.default.attributesOfItem(atPath: scratch.requests.path)[
      .posixPermissions] as? Int
  #expect(folderMode == 0o700)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func test_cancel_reply() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["slow": shellAction("sleep 30")])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-3", "slow"))
  #expect(bridge.isRunning)
  bridge.handle(message("r-4", "cancel"))
  #expect(received.reply("r-4")?["ok"] as? Bool == true)
  #expect(bodyOf(received.reply("r-4")).isEmpty)
  #expect(await eventually { received.reply("r-3") != nil })
  #expect(errorOf(received.reply("r-3"))["kind"] as? String == "canceled")
  #expect(!bridge.isRunning)
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCancelWithNothingRunningIsAcceptedAndDoesNothing() async throws {
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  bridge.handle(message("r-5", "cancel"))
  #expect(received.reply("r-5")?["ok"] as? Bool == true)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCancelOfAnActionThatCannotBeStoppedIsRefused() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["firm": shellAction("sleep 30", cancelable: false)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-6", "firm"))
  bridge.handle(message("r-7", "cancel"))
  #expect(errorOf(received.reply("r-7"))["kind"] as? String == "native")
  #expect(bridge.isRunning)
  // The app's own stop (quitting) still ends it, and reports after the run did.
  var stopped = false
  bridge.stopRunning { stopped = received.reply("r-6") != nil }
  #expect(await eventually { stopped })
  #expect(errorOf(received.reply("r-6"))["kind"] as? String == "canceled")
  var idleStop = false
  bridge.stopRunning { idleStop = true }
  #expect(idleStop)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aSecondActionWhileOneRunsIsBusy() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["slow": shellAction("sleep 30")])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-8", "slow"))
  bridge.handle(message("r-9", "slow"))
  let error = errorOf(received.reply("r-9"))
  #expect(error["kind"] as? String == "busy")
  #expect(error["detail"] as? String == "slow is running")
  bridge.stopRunning()
  #expect(await eventually { received.reply("r-8") != nil })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func test_missing_interpreter_names_path() async throws {
  let scratch = try LiveScratch()
  let gone = scratch.path("no-such-python")
  let settings = try liveSettings(python: gone, actions: ["echo": shellAction(#"cat "$1""#)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-10", "echo", envelope))
  let error = errorOf(received.reply("r-10"))
  #expect(error["kind"] as? String == "backend")
  #expect((error["detail"] as? String)?.contains(gone) == true)
  #expect(!bridge.isRunning)
  let left = (try? FileManager.default.contentsOfDirectory(atPath: scratch.requests.path)) ?? []
  #expect(left.isEmpty)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRunPastItsTimeLimitIsATimeout() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["slow": shellAction("sleep 30", timeout: 1)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-11", "slow"))
  #expect(await eventually(within: 20) { received.reply("r-11") != nil })
  let error = errorOf(received.reply("r-11"))
  #expect(error["kind"] as? String == "timeout")
  #expect((error["detail"] as? String)?.contains("1-second") == true)
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRunThatCannotStartIsABackendErrorAndLeavesNoRequestFile() async throws {
  let scratch = try LiveScratch()
  // A folder passes the executable check but cannot be spawned, so the run never starts.
  let settings = try liveSettings(
    python: scratch.folder.path, actions: ["echo": shellAction(#"cat "$1""#)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-15", "echo", envelope))
  #expect(await eventually { received.reply("r-15") != nil })
  let error = errorOf(received.reply("r-15"))
  #expect(error["kind"] as? String == "backend")
  #expect((error["detail"] as? String)?.contains("posix_spawn") == true)
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
  #expect(!bridge.isRunning)
}

@MainActor
@Test func aStartingBridgeRemovesStaleRequestFilesOnly() throws {
  let scratch = try LiveScratch()
  try FileManager.default.createDirectory(at: scratch.requests, withIntermediateDirectories: true)
  for name in ["\(UUID().uuidString).json", "left-over.json"] {
    try Data("{}".utf8).write(to: scratch.requests.appendingPathComponent(name))
  }
  _ = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  let left = try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path)
  #expect(left == ["left-over.json"])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func outputThatIsNotTheEnvelopeIsABackendErrorWithTheStderrTail() async throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(actions: ["crash": shellAction("echo oops; echo boom >&2")])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-12", "crash"))
  #expect(await eventually { received.reply("r-12") != nil })
  let error = errorOf(received.reply("r-12"))
  #expect(error["kind"] as? String == "backend")
  #expect(error["detail"] as? String == "boom")
}

@MainActor
@Test func refusalsAnswerTheMessagesOwnIDOrNull() async throws {
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  bridge.handle(message("r-13", "rm-everything"))
  #expect(errorOf(received.reply("r-13"))["kind"] as? String == "unknown-action")
  bridge.handle(["id": "bad id!", "action": "cancel", "request": [:]] as [String: Any])
  let last = try #require(received.objects.last)
  #expect(last["id"] is NSNull)
  #expect(errorOf(last)["kind"] as? String == "bad-message")
}

@MainActor
@Test func aRequestFileThatCannotBeWrittenIsABackendError() async throws {
  let scratch = try LiveScratch()
  // A plain file where the request folder belongs, so the folder cannot be made.
  try Data().write(to: scratch.requests)
  let settings = try liveSettings(actions: ["echo": shellAction(#"cat "$1""#)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-14", "echo", envelope))
  #expect(errorOf(received.reply("r-14"))["kind"] as? String == "backend")
  #expect(!bridge.isRunning)
}

@MainActor
@Test func menuItemsPostMenuEvents() async throws {
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  bridge.postMenu("export-svg")
  #expect(received.texts == [#"{"event":"menu","item":"export-svg"}"#])
}

@Test func theRequestsFolderSitsInTheAppsOwnStateFolder() throws {
  let folder = try #require(RequestFiles.defaultFolder(name: "example-page"))
  #expect(folder.lastPathComponent == "requests")
  #expect(folder.deletingLastPathComponent().lastPathComponent == "example-page-page-app")
  let support = try #require(
    FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first)
  #expect(folder.path.hasPrefix(support.path))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aReplyPastTheRunnersCapSaysItIsTooLarge() async throws {
  let scratch = try LiveScratch()
  // A little over the runner's 1 MiB stdout cap, so the envelope is cut short.
  let script = "head -c 1100000 /dev/zero | tr '\\000' a"
  let settings = try liveSettings(actions: ["big": shellAction(script)])
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("r-15", "big"))
  #expect(await eventually { received.reply("r-15") != nil })
  let error = errorOf(received.reply("r-15"))
  #expect(error["kind"] as? String == "backend")
  #expect(error["detail"] as? String == "the reply is larger than 1 MiB, the most the app reads")
}
