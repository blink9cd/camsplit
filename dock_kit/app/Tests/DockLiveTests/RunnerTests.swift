import DockCore
import Foundation
import Testing

@testable import DockLive

// The live runner at its process boundary: real programs every Mac has, and /bin/sh
// scripts in a temporary folder of the test's own. The tool's real entry is never run.

@Test(.timeLimit(.minutes(1)))
func anExitCodeAndItsOutputArrive() async {
  let outcome = await Runner().run(["/bin/echo", "hello there"], timeoutSeconds: 10)
  #expect(outcome == .exited(code: 0, output: Data("hello there\n".utf8), errorTail: ""))
}

// An app opened from the Dock inherits launchd's short PATH, so the window's runner hands
// every command the environment ChildEnvironment makes from the settings' path.
@Test(.timeLimit(.minutes(1)))
func theRunnerPassesTheSettingsPath() async throws {
  let settings = try JSONDecoder().decode(
    AppSettings.self,
    from: Data(
      #"""
      {"name": "example-tool", "display_name": "Example", "scheme": "example-tool-dock",
       "interpreter": "/usr/bin/python3", "entry": "/opt/example/dock.py",
       "accepts": {"folders": true, "extensions": []}, "path": "/usr/bin:/bin:/example"}
      """#.utf8))
  let environment = ChildEnvironment.make(inherited: ["PATH": "/usr/bin"], settings: settings)
  let outcome = await Runner(environment: environment).run(["/usr/bin/env"], timeoutSeconds: 10)
  guard case .exited(0, let output, _) = outcome else {
    Issue.record("expected a clean exit, got \(outcome)")
    return
  }
  let lines = (String(bytes: output, encoding: .utf8) ?? "").split(separator: "\n")
  #expect(lines.contains("PATH=/usr/bin:/bin:/example"))
}

@Test(.timeLimit(.minutes(1)))
func aRunnerWithNoEnvironmentPassesItsOwn() async {
  let outcome = await Runner().run(["/usr/bin/env"], timeoutSeconds: 10)
  guard case .exited(0, let output, _) = outcome else {
    Issue.record("expected a clean exit, got \(outcome)")
    return
  }
  let path = ProcessInfo.processInfo.environment["PATH"] ?? ""
  let lines = (String(bytes: output, encoding: .utf8) ?? "").split(separator: "\n")
  #expect(lines.contains(Substring("PATH=\(path)")))
}

@Test(.timeLimit(.minutes(1)))
func aFailingProgramReportsItsCode() async {
  let outcome = await Runner().run(["/usr/bin/false"], timeoutSeconds: nil)
  #expect(outcome == .exited(code: 1, output: Data(), errorTail: ""))
}

@Test(.timeLimit(.minutes(1)))
func theLastErrorLineArrivesAsTheTail() async throws {
  let scratch = try LiveScratch()
  try scratch.write("echo noise >&2\necho 'not waiting' >&2\nexit 1\n", to: "fail.sh")
  let outcome = await Runner().run(["/bin/sh", scratch.path("fail.sh")], timeoutSeconds: 10)
  #expect(outcome == .exited(code: 1, output: Data(), errorTail: "not waiting"))
}

@Test(.timeLimit(.minutes(1)))
func anItemsNameReachesTheProgramAsOneArgument() async {
  let name = "a name; with $(spaces) and 'quotes'"
  let outcome = await Runner().run(["/usr/bin/printf", "%s", name], timeoutSeconds: 10)
  #expect(outcome == .exited(code: 0, output: Data(name.utf8), errorTail: ""))
}

@Test(.timeLimit(.minutes(1)))
func aMissingProgramCouldNotStart() async throws {
  let scratch = try LiveScratch()
  let outcome = await Runner().run([scratch.path("no-such-program")], timeoutSeconds: 5)
  guard case .couldNotStart = outcome else {
    Issue.record("expected couldNotStart, got \(outcome)")
    return
  }
  #expect(await Runner().run([], timeoutSeconds: 5) == .couldNotStart("an empty command"))
}

@Test(.timeLimit(.minutes(1)))
func aCommandPastItsBoundIsStoppedInTime() async {
  let start = ProcessInfo.processInfo.systemUptime
  let outcome = await Runner().run(["/bin/sleep", "30"], timeoutSeconds: 1)
  let seconds = ProcessInfo.processInfo.systemUptime - start
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + Runner.killGraceSeconds + Runner.drainGraceSeconds + 2)
}

@Test(.timeLimit(.minutes(1)))
func aChildHoldingTheOutputCannotHoldTheReport() async throws {
  // A grandchild that inherited standard output keeps the pipe open after the command
  // exits, so waiting for its end alone would never return.
  // The script records the grandchild's pid, so the test can end it rather than leave a
  // `sleep 30` behind after every run.
  let scratch = try LiveScratch()
  let pidFile = scratch.path("stray.pid")
  try scratch.write("sleep 30 &\necho $! > \"$1\"\nprintf done\nexit 0\n", to: "stray.sh")
  let start = ProcessInfo.processInfo.systemUptime
  let outcome = await Runner().run(
    ["/bin/sh", scratch.path("stray.sh"), pidFile], timeoutSeconds: 10)
  let elapsed = ProcessInfo.processInfo.systemUptime - start
  let stray = try #require(StrayProcess(pidFile: pidFile))
  #expect(stray.isAlive)
  stray.kill()
  #expect(await eventually { !stray.isAlive })
  #expect(outcome == .exited(code: 0, output: Data("done".utf8), errorTail: ""))
  #expect(elapsed < Runner.drainGraceSeconds + 2)
}

/// A grandchild a test script started and recorded, so the test can end it.
private struct StrayProcess {
  let pid: pid_t

  /// The process whose pid *pidFile* holds, or nil when it holds none.
  init?(pidFile: String) {
    guard let text = try? String(contentsOfFile: pidFile, encoding: .utf8),
      let pid = pid_t(text.trimmingCharacters(in: .whitespacesAndNewlines)), pid > 0
    else { return nil }
    self.pid = pid
  }

  /// Whether it still runs: a signal 0 reaches it. Its parent has exited, so launchd reaps
  /// it at once once it ends, and no zombie lingers to answer.
  var isAlive: Bool { Darwin.kill(pid, 0) == 0 }

  /// End it.
  func kill() {
    _ = Darwin.kill(pid, SIGKILL)
  }
}

@Test(.timeLimit(.minutes(1)))
func theRunnerHoldsEachProcessUntilItExits() async {
  let runner = Runner()
  let task = Task { await runner.run(["/bin/sleep", "1"], timeoutSeconds: 10) }
  var seen = false
  for _ in 0..<40 where !seen {
    seen = await runner.runningCount == 1
    try? await Task.sleep(for: .milliseconds(25))
  }
  #expect(seen)
  #expect(await task.value == .exited(code: 0, output: Data(), errorTail: ""))
  #expect(await runner.runningCount == 0)
}
