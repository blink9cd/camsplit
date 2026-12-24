import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// One action through the bridge against a client's real backend, skipped unless both
// variables are set:
//
// - `PAGE_APP_KIT_LIVE_ARGV`: the backend's argv as a JSON list of strings, its first
//   element the real interpreter, holding `{request}` exactly once.
// - `PAGE_APP_KIT_LIVE_REQUEST`: a file holding the request object the page would post.
//
// The bridge writes the request into its own 0600 file, runs the argv with no shell, and
// the reply must be the backend's envelope with `schema` 1 and `exit` 0, or the exit
// `PAGE_APP_KIT_LIVE_EXIT` names when it is set: a client whose real sample run exits 1 by
// design (a run that writes its output and lists items to review) names 1 there.
//
// A second test stops a real run with the native `cancel`, skipped unless the argv and
// both of these are set:
//
// - `PAGE_APP_KIT_LIVE_CANCEL_REQUEST`: a file holding a request whose run lasts long
//   enough to be stopped.
// - `PAGE_APP_KIT_LIVE_CANCEL_WHEN`: a folder the backend fills once its run is under way;
//   the test sends `cancel` as soon as it holds an entry, so the stop lands mid-run.
//
// The cancel must be accepted while the run is in flight, and the run must then end
// `canceled`. What the stopped backend left behind is the client's to judge.

/// The live run's argv and request, when both variables are set and readable.
private struct LiveRun {
  let argv: [String]
  let request: [String: Any]
  let exit: Int

  /// Read from the environment, or nil when either variable is unset, or when
  /// `PAGE_APP_KIT_LIVE_EXIT` is set but is not a whole number.
  static func fromEnvironment() -> LiveRun? {
    let environment = ProcessInfo.processInfo.environment
    guard let argvText = environment["PAGE_APP_KIT_LIVE_ARGV"],
      let requestPath = environment["PAGE_APP_KIT_LIVE_REQUEST"],
      let argv = try? JSONDecoder().decode([String].self, from: Data(argvText.utf8)),
      let data = FileManager.default.contents(atPath: requestPath),
      let request = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
      let exit = Int(environment["PAGE_APP_KIT_LIVE_EXIT"] ?? "0")
    else { return nil }
    return LiveRun(argv: argv, request: request, exit: exit)
  }
}

/// The canceled run's request and the folder whose first entry says it is under way, when
/// the argv and both cancel variables are set and readable.
private struct LiveCancel {
  let argv: [String]
  let request: [String: Any]
  let underWay: String

  /// Read from the environment, or nil when any variable is unset.
  static func fromEnvironment() -> LiveCancel? {
    let environment = ProcessInfo.processInfo.environment
    guard let argvText = environment["PAGE_APP_KIT_LIVE_ARGV"],
      let requestPath = environment["PAGE_APP_KIT_LIVE_CANCEL_REQUEST"],
      let underWay = environment["PAGE_APP_KIT_LIVE_CANCEL_WHEN"],
      let argv = try? JSONDecoder().decode([String].self, from: Data(argvText.utf8)),
      let data = FileManager.default.contents(atPath: requestPath),
      let request = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    else { return nil }
    return LiveCancel(argv: argv, request: request, underWay: underWay)
  }

  /// Whether the backend has put anything into the under-way folder yet.
  var hasStarted: Bool {
    let entries = (try? FileManager.default.contentsOfDirectory(atPath: underWay)) ?? []
    return !entries.isEmpty
  }
}

/// How long a real run may take to show it is under way.
private let underWaySeconds: Double = 120

/// How long a canceled run may take to end: a kill that did nothing fails here.
private let stopSeconds: Double = 10

/// The longest a real backend action may take here.
private let liveTimeoutSeconds: Double = 900

@MainActor
@Test(
  .enabled(if: LiveRun.fromEnvironment() != nil, "PAGE_APP_KIT_LIVE_ARGV and _REQUEST unset"),
  .timeLimit(.minutes(20)))
func test_real_backend_roundtrip() async throws {
  let run = try #require(LiveRun.fromEnvironment())
  let interpreter = try #require(run.argv.first)
  let command = [ActionSpec.pythonToken] + run.argv.dropFirst()
  let settings = try liveSettings(
    python: interpreter,
    actions: ["live": TestAction(command: command, timeoutSeconds: liveTimeoutSeconds)])
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("live-1", "live", run.request))
  #expect(await eventually(within: liveTimeoutSeconds + 10) { received.reply("live-1") != nil })
  let reply = received.reply("live-1")
  #expect(reply?["ok"] as? Bool == true, "reply: \(received.texts)")
  #expect(bodyOf(reply)["schema"] as? Int == 1)
  #expect(bodyOf(reply)["exit"] as? Int == run.exit)
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
}

@MainActor
@Test(
  .enabled(
    if: LiveCancel.fromEnvironment() != nil,
    "PAGE_APP_KIT_LIVE_ARGV, _CANCEL_REQUEST and _CANCEL_WHEN unset"),
  .timeLimit(.minutes(5)))
func test_real_backend_cancel() async throws {
  let run = try #require(LiveCancel.fromEnvironment())
  let interpreter = try #require(run.argv.first)
  let command = [ActionSpec.pythonToken] + run.argv.dropFirst()
  let settings = try liveSettings(
    python: interpreter,
    actions: ["live": TestAction(command: command, timeoutSeconds: liveTimeoutSeconds)])
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(settings, scratch: scratch)
  bridge.handle(message("live-2", "live", run.request))
  #expect(await eventually(within: underWaySeconds) { run.hasStarted })
  // Still running: the stop must land mid-run, not after a reply.
  #expect(bridge.isRunning)
  #expect(received.reply("live-2") == nil)
  bridge.handle(message("live-3", "cancel"))
  #expect(received.reply("live-3")?["ok"] as? Bool == true, "reply: \(received.texts)")
  #expect(await eventually(within: stopSeconds) { received.reply("live-2") != nil })
  #expect(errorOf(received.reply("live-2"))["kind"] as? String == "canceled")
  #expect(!bridge.isRunning)
  #expect(try FileManager.default.contentsOfDirectory(atPath: scratch.requests.path).isEmpty)
}
