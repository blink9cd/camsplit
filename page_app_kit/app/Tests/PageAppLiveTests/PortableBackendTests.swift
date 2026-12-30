import Foundation
import MenubarKitCore
import PageAppCore
import Testing

@testable import PageAppLive

// Live process-boundary tests for portable Homebrew bundles: resolving a fake Homebrew prefix,
// running a `./...` script argument, and verifying the synthesized child `PATH`.

private func portableLiveSettings(formula: String = "example-tool", command: [String]) throws
  -> AppSettings
{
  let action: [String: Any] = [
    "command": command, "timeout_seconds": 30, "cancelable": false,
  ]
  let object: [String: Any] = [
    "name": "example-page",
    "display_name": "Example Page",
    "homebrew": [
      "formula": formula,
      "python_rel": "libexec/venv/bin/python",
      "root_rel": "libexec",
    ],
    "actions": ["ping": action],
  ]
  let data = try JSONSerialization.data(withJSONObject: object)
  return try JSONDecoder().decode(AppSettings.self, from: data)
}

@MainActor
@Test func portableBridgeResolvesPrefixRelativeScriptAndSynthesizesPath() async throws {
  let scratch = try LiveScratch()
  let brewRoot = scratch.folder.appendingPathComponent("homebrew", isDirectory: true)
  let prefix = brewRoot.appendingPathComponent("opt/example-tool", isDirectory: true)
  let pythonURL = prefix.appendingPathComponent("libexec/venv/bin/python")
  let script = prefix.appendingPathComponent("libexec/backend/run.sh")
  try FileManager.default.createDirectory(
    at: pythonURL.deletingLastPathComponent(), withIntermediateDirectories: true)
  try FileManager.default.createDirectory(
    at: script.deletingLastPathComponent(), withIntermediateDirectories: true)
  // Fake interpreter forwards to /bin/sh so the script runs with the synthesized PATH.
  try "#!/bin/sh\nexec /bin/sh \"$@\"\n".write(to: pythonURL, atomically: true, encoding: .utf8)
  try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: pythonURL.path)
  let body = """
    #!/bin/sh
    printf '{"schema": 1, "path": "%s", "req": "%s"}\\n' "$PATH" "$1"
    """
  try body.write(to: script, atomically: true, encoding: .utf8)
  try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)

  let settings = try portableLiveSettings(command: ["{python}", "./backend/run.sh", "{request}"])
  let received = Received()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: FakePanels(), recents: recents,
    secretsHome: scratch.folder, homebrewRoots: [brewRoot.path], inheritedPath: "/usr/bin:/bin",
    receive: { received.texts.append($0) })

  bridge.handle(message("p-1", "ping", ["hello": "world"]))
  #expect(await eventually { received.reply("p-1") != nil })
  let reply = received.reply("p-1")
  #expect(reply?["ok"] as? Bool == true, "reply: \(received.texts)")
  let path = bodyOf(reply)["path"] as? String ?? ""
  #expect(path == "\(prefix.path)/bin:\(brewRoot.path)/bin:/usr/bin:/bin")
}

@MainActor
@Test func portableBridgeReportsActionableBrewInstallErrorWhenFormulaAbsent() async throws {
  let scratch = try LiveScratch()
  let settings = try portableLiveSettings(
    formula: "missing-tool", command: ["{python}", "./backend/run.sh", "{request}"])
  let received = Received()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: FakePanels(), recents: recents,
    secretsHome: scratch.folder, homebrewRoots: [scratch.path("no-such-brew")],
    receive: { received.texts.append($0) })

  bridge.handle(message("p-2", "ping"))
  let reply = received.reply("p-2")
  #expect(reply?["ok"] as? Bool == false)
  let detail = errorOf(reply)["detail"] as? String ?? ""
  #expect(detail.contains("brew install missing-tool"))
}

@MainActor
@Test(arguments: [
  ["FOO=bar", "{python}", "{request}"],
  ["env", "{python}", "{request}"],
])
func portableBridgeRefusesNonAbsoluteOrAssignmentExecutable(_ command: [String]) async throws {
  let scratch = try LiveScratch()
  let brewRoot = scratch.folder.appendingPathComponent("homebrew", isDirectory: true)
  let prefix = brewRoot.appendingPathComponent("opt/example-tool", isDirectory: true)
  let pythonURL = prefix.appendingPathComponent("libexec/venv/bin/python")
  try FileManager.default.createDirectory(
    at: pythonURL.deletingLastPathComponent(), withIntermediateDirectories: true)
  try "#!/bin/sh\nexit 0\n".write(to: pythonURL, atomically: true, encoding: .utf8)
  try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: pythonURL.path)

  let settings = try portableLiveSettings(command: command)
  let received = Received()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: FakePanels(), recents: recents,
    secretsHome: scratch.folder, homebrewRoots: [brewRoot.path],
    receive: { received.texts.append($0) })

  bridge.handle(message("p-3", "ping"))
  let reply = received.reply("p-3")
  #expect(reply?["ok"] as? Bool == false)
  let detail = errorOf(reply)["detail"] as? String ?? ""
  #expect(detail.contains("absolute path without '='"))
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
}

@MainActor
private final class RecordingHandle: RunHandle {
  var isCanceled = false
  func cancel() { isCanceled = true }
}

@MainActor
private final class RecordingBackendRunner: BackendRunner {
  private(set) var commands: [Command] = []

  func start(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) -> any RunHandle {
    commands.append(command)
    done(.exited(code: 0, output: Data("{\"schema\": 1}\n".utf8), errorTail: ""))
    return RecordingHandle()
  }
}

@MainActor
@Test func bridgeSetsTermGraceSecondsFromCancelableFlag() throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(
    actions: [
      "stop": shellAction("printf '{}'", cancelable: true),
      "quick": shellAction("printf '{}'", cancelable: false),
    ])
  let runner = RecordingBackendRunner()
  let received = Received()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let bridge = BridgeHandler(
    settings: settings, runner: runner, requests: RequestFiles(folder: scratch.requests),
    panels: FakePanels(), recents: recents, secretsHome: scratch.folder,
    receive: { received.texts.append($0) })

  bridge.handle(message("g-1", "stop"))
  bridge.handle(message("g-2", "quick"))
  #expect(runner.commands.count == 2)
  #expect(runner.commands[0].termGraceSeconds == BridgeHandler.cancelableTermGraceSeconds)
  #expect(runner.commands[0].termGraceSeconds == 6.0)
  #expect(runner.commands[1].termGraceSeconds == Command.defaultTermGraceSeconds)
}
