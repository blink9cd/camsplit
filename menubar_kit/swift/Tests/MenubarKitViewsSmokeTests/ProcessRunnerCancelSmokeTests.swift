import Foundation
import MenubarKitCore
import Testing

@testable import MenubarKitViews

// The live runner's cancelable run at its process boundary, over throwaway /bin/sh scripts
// in a temporary folder of the test's own. Nothing here reads or writes outside that folder.

/// A temporary folder holding one script, removed when the test ends.
private struct Scratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-cancel-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// A command running `body` with /bin/sh, stopped after `timeout` seconds.
  func script(_ body: String, timeout: Double = 60) throws -> Command {
    let file = folder.appendingPathComponent("script.sh")
    try Data(body.utf8).write(to: file)
    return Command(executable: "/bin/sh", arguments: [file.path], timeoutSeconds: timeout)
  }
}

/// What one started run reported: its outcome, and its handle's flag at the moment `done`
/// ran, so a test can prove the flag was set before the report.
@MainActor
private final class Report {
  var handle: CommandHandle?
  var outcome: CommandOutcome?
  var canceledAtDone: Bool?
  var reports = 0
}

/// Start `command` through the live runner, recording its report into a fresh `Report`.
@MainActor
private func start(_ command: Command) -> Report {
  let report = Report()
  report.handle = ProcessCommandRunner().start(command) { outcome in
    report.outcome = outcome
    report.canceledAtDone = report.handle?.isCanceled
    report.reports += 1
  }
  return report
}

/// Whether `ready` holds within `seconds`, polled every 20 ms.
@MainActor
private func eventually(within seconds: Double, _ ready: @MainActor () -> Bool) async -> Bool {
  let deadline = ProcessInfo.processInfo.systemUptime + seconds
  while ProcessInfo.processInfo.systemUptime < deadline {
    if ready() { return true }
    try? await Task.sleep(for: .milliseconds(20))
  }
  return ready()
}

/// The process id a script wrote to `file`, once it exists, or nil after five seconds.
@MainActor
private func writtenPid(_ file: URL) async -> Int32? {
  var pid: Int32?
  _ = await eventually(within: 5) {
    let text = try? String(contentsOf: file, encoding: .utf8)
    pid = text.flatMap { Int32($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
    return pid != nil
  }
  return pid
}

/// Whether every process in group `pgid` is gone (signaling the group fails with `ESRCH`)
/// within two seconds: killed processes are reaped a moment after the signal, not at once.
@MainActor
private func groupGone(_ pgid: Int32) async -> Bool {
  await eventually(within: 2) { kill(-pgid, 0) == -1 && errno == ESRCH }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func cancelKillsTheWholeGroupAndReportsTheKill() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("group.pid")
  // The shell leads its own group; the background sleep is a stray in that group.
  let report = start(try scratch.script("echo $$ > '\(pidFile.path)'\nsleep 30 &\nsleep 30\n"))
  let pgid = try #require(await writtenPid(pidFile))
  #expect(report.outcome == nil)
  let handle = try #require(report.handle)
  #expect(!handle.isCanceled)
  let canceledAt = ProcessInfo.processInfo.systemUptime
  handle.cancel()
  #expect(handle.isCanceled)
  let reported = await eventually(within: ProcessCommandRunner.graceSeconds + 2) {
    report.outcome != nil
  }
  #expect(reported)
  let seconds = ProcessInfo.processInfo.systemUptime - canceledAt
  #expect(seconds < ProcessCommandRunner.graceSeconds + 2)
  #expect(report.outcome == .exited(code: 128 + SIGKILL, output: Data(), errorTail: ""))
  // The flag was set before the kill, so it already held when `done` ran.
  #expect(report.canceledAtDone == true)
  #expect(await groupGone(pgid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func cancelTwiceReportsOnce() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("group.pid")
  let report = start(try scratch.script("echo $$ > '\(pidFile.path)'\nsleep 30\n"))
  _ = try #require(await writtenPid(pidFile))
  let handle = try #require(report.handle)
  handle.cancel()
  handle.cancel()
  #expect(await eventually(within: ProcessCommandRunner.graceSeconds + 2) { report.reports > 0 })
  // A second report would arrive on the main actor right behind the first; give it a turn.
  await Task.yield()
  #expect(report.reports == 1)
  #expect(handle.isCanceled)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func cancelAfterTheExitIsANoOp() async throws {
  let scratch = try Scratch()
  let report = start(try scratch.script("printf 'done'\nexit 4\n"))
  #expect(await eventually(within: ProcessCommandRunner.graceSeconds + 2) { report.reports > 0 })
  let handle = try #require(report.handle)
  handle.cancel()
  #expect(!handle.isCanceled)
  #expect(report.canceledAtDone == false)
  #expect(report.reports == 1)
  #expect(report.outcome == .exited(code: 4, output: Data("done".utf8), errorTail: ""))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStartedRunLeftAloneReportsAsRunDoes() async throws {
  let scratch = try Scratch()
  let command = try scratch.script("printf 'hello'\necho 'why' >&2\nexit 3\n")
  let expected = CommandOutcome.exited(code: 3, output: Data("hello".utf8), errorTail: "why")
  let report = start(command)
  #expect(await eventually(within: ProcessCommandRunner.graceSeconds + 2) { report.reports > 0 })
  #expect(report.outcome == expected)
  #expect(report.canceledAtDone == false)
  // The plain run is unchanged: the same three-field exit, and no handle to cancel.
  let plain = await withCheckedContinuation { continuation in
    ProcessCommandRunner().run(command) { continuation.resume(returning: $0) }
  }
  #expect(plain == expected)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStartedRunStillTimesOut() async throws {
  let scratch = try Scratch()
  let report = start(try scratch.script("sleep 30\n", timeout: 1))
  #expect(
    await eventually(within: 1 + ProcessCommandRunner.graceSeconds + 2) { report.reports > 0 })
  #expect(report.outcome == .timedOut)
  #expect(report.canceledAtDone == false)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStartThatCannotSpawnReportsWhy() async throws {
  let scratch = try Scratch()
  let missing = scratch.folder.appendingPathComponent("no-such-program").path
  let report = start(Command(executable: missing, arguments: [], timeoutSeconds: 5))
  #expect(await eventually(within: 5) { report.reports > 0 })
  guard case .couldNotStart = report.outcome else {
    Issue.record("expected couldNotStart, got \(String(describing: report.outcome))")
    return
  }
  // A run that never started has ended: a later cancel changes nothing.
  let handle = try #require(report.handle)
  handle.cancel()
  #expect(!handle.isCanceled)
  #expect(report.canceledAtDone == false)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func cancelDeliversSigtermBeforeEscalatingToSigkill() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("leader.pid")
  let marker = scratch.folder.appendingPathComponent("sigterm.seen")
  // The leader traps SIGTERM and writes a marker before exiting: SIGKILL cannot be caught,
  // so the marker only exists when cancel delivers SIGTERM first.
  let script = """
    trap 'echo caught > "\(marker.path)"; exit 0' TERM
    echo $$ > "\(pidFile.path)"
    while true; do sleep 1 & wait $!; done
    """
  let report = start(try scratch.script(script))
  let pgid = try #require(await writtenPid(pidFile))
  let handle = try #require(report.handle)
  handle.cancel()
  #expect(await eventually(within: ProcessCommandRunner.graceSeconds + 3) { report.reports > 0 })
  #expect(FileManager.default.fileExists(atPath: marker.path))
  #expect(report.canceledAtDone == true)
  #expect(await groupGone(pgid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func cancelEscalatesToSigkillWhenSigtermIsIgnored() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("stubborn.pid")
  let script = """
    trap '' TERM
    echo $$ > "\(pidFile.path)"
    sleep 30
    """
  let report = start(try scratch.script(script))
  let pgid = try #require(await writtenPid(pidFile))
  let handle = try #require(report.handle)
  handle.cancel()
  #expect(await eventually(within: ProcessCommandRunner.graceSeconds + 4) { report.reports > 0 })
  #expect(report.outcome == .exited(code: 128 + SIGKILL, output: Data(), errorTail: ""))
  #expect(report.canceledAtDone == true)
  #expect(await groupGone(pgid))
}
