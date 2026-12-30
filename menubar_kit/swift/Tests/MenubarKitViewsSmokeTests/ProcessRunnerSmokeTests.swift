import Foundation
import MenubarKitCore
import Testing

@testable import MenubarKitViews

// The live runner at its process boundary, over throwaway /bin/sh scripts in a temporary
// folder of the test's own. Nothing here reads or writes outside that folder.

/// A temporary folder holding one script, removed when the test ends.
private struct Scratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-smoke-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// A command running `body` with /bin/sh, stopped after `timeout` seconds.
  func script(_ body: String, timeout: Double = 10) throws -> Command {
    let file = folder.appendingPathComponent("script.sh")
    try Data(body.utf8).write(to: file)
    return Command(executable: "/bin/sh", arguments: [file.path], timeoutSeconds: timeout)
  }
}

/// Run `command` through the live runner and wait for its one report.
@MainActor
private func run(_ command: Command) async -> CommandOutcome {
  await withCheckedContinuation { continuation in
    ProcessCommandRunner().run(command) { continuation.resume(returning: $0) }
  }
}

/// Run `command` as `run` does, with the seconds it took on the monotonic clock.
@MainActor
private func timedRun(_ command: Command) async -> (CommandOutcome, Double) {
  let start = ProcessInfo.processInfo.systemUptime
  let result = await run(command)
  return (result, ProcessInfo.processInfo.systemUptime - start)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anExitCodeAndItsOutputArrive() async throws {
  let scratch = try Scratch()
  let outcome = await run(try scratch.script("printf 'hello'\nexit 3\n"))
  #expect(outcome == .exited(code: 3, output: Data("hello".utf8), errorTail: ""))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theLastLineOfStandardErrorArrivesAsTheErrorTail() async throws {
  let scratch = try Scratch()
  let outcome = await run(
    try scratch.script("echo 'noise' >&2\necho 'launchctl: no such service' >&2\nexit 113\n"))
  #expect(outcome == .exited(code: 113, output: Data(), errorTail: "launchctl: no such service"))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func standardErrorPastItsCapKeepsItsEndAndNeverStallsTheCommand() async throws {
  let scratch = try Scratch()
  let cap = ProcessCommandRunner.maxErrorBytes
  // Far past the cap, ending in a known line: the pipe would fill and stall the command if
  // it were not drained, and the tail must be the end, not the start.
  let command = try scratch.script(
    "head -c \(cap * 16) /dev/zero | tr '\\0' 'x' >&2\necho >&2\necho 'the end' >&2\nexit 1\n",
    timeout: 20)
  let outcome = await run(command)
  #expect(outcome == .exited(code: 1, output: Data(), errorTail: "the end"))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aMissingExecutableCouldNotStart() async throws {
  let scratch = try Scratch()
  let missing = scratch.folder.appendingPathComponent("no-such-program").path
  let outcome = await run(Command(executable: missing, arguments: [], timeoutSeconds: 5))
  guard case .couldNotStart = outcome else {
    Issue.record("expected couldNotStart, got \(outcome)")
    return
  }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCommandPastItsTimeoutIsStoppedInTime() async throws {
  let scratch = try Scratch()
  let command = try scratch.script("sleep 30\n", timeout: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aChildHoldingStdoutCannotOutlastTheDeadline() async throws {
  // The regression for a hung status: a grandchild that inherited stdout keeps the pipe
  // open after the shell is killed, so waiting for end-of-file alone never returns.
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("child.pid")
  let command = try scratch.script(
    "sleep 30 &\necho $! > '\(pidFile.path)'\nsleep 30\n", timeout: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
  // The timeout killed the whole group, so the stray child holding stdout is gone too.
  let text = try String(contentsOf: pidFile, encoding: .utf8)
  let pid = try #require(Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(pid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anExitLeavingAChildHoldingStdoutStillReports() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("child.pid")
  let command = try scratch.script(
    "sleep 30 &\necho $! > '\(pidFile.path)'\nprintf 'done'\nexit 0\n", timeout: 10)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .exited(code: 0, output: Data("done".utf8), errorTail: ""))
  #expect(seconds < ProcessCommandRunner.graceSeconds + 2)
  // The stray child was in the command's process group, so it was killed with it.
  let text = try String(contentsOf: pidFile, encoding: .utf8)
  let pid = try #require(Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(pid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCommandThatEscapesItsProcessGroupIsStillKilledOnTimeout() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("escaped.pid")
  // Move into the parent's process group (`setpgid`) so `kill(-pid, ...)` returns ESRCH;
  // the runner must still kill the unreaped leader directly by pid and report `.timedOut`.
  let script = """
    use strict;
    use warnings;
    setpgrp(0, getpgrp(getppid())) or die $!;
    open my $fh, '>', $ARGV[0] or die $!;
    print {$fh} $$;
    close $fh;
    sleep 30;
    """
  let command = Command(
    executable: "/usr/bin/perl", arguments: ["-e", script, pidFile.path], timeoutSeconds: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
  let text = try String(contentsOf: pidFile, encoding: .utf8)
  let pid = try #require(Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(pid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anEscapedLeaderLeavingAZombieChildInOldGroupIsStillKilledOnTimeout() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("escaped-zombie.pid")
  // Fork a child that immediately exits (becoming a zombie in the original group `pid`),
  // then move the leader into the parent's process group (`setpgid`). On macOS,
  // `kill(-pid, ...)` returns EPERM while the zombie remains in group `pid`; the runner
  // must still fall back to killing `pid` directly and report `.timedOut`.
  let script = """
    use strict;
    use warnings;
    my $child = fork();
    die $! unless defined $child;
    if ($child == 0) { exit 0; }
    setpgrp(0, getpgrp(getppid())) or die $!;
    open my $fh, '>', $ARGV[0] or die $!;
    print {$fh} $$;
    close $fh;
    sleep 30;
    """
  let command = Command(
    executable: "/usr/bin/perl", arguments: ["-e", script, pidFile.path], timeoutSeconds: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
  let text = try String(contentsOf: pidFile, encoding: .utf8)
  let pid = try #require(Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(pid))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anEscapedLeaderWithALiveStubbornChildInOldGroupIsStillKilledOnTimeout() async throws {
  let scratch = try Scratch()
  let leaderPidFile = scratch.folder.appendingPathComponent("escaped-leader.pid")
  let childPidFile = scratch.folder.appendingPathComponent("stubborn-child.pid")
  // Fork a live child in the original group that ignores SIGTERM and closes stdio, then
  // move the leader into the parent's process group (`setpgid`) and close stdio. On
  // escalation, `forceKillGroup()` must kill both `-pid` (the stubborn child) and `pid`
  // (the escaped leader) unconditionally.
  let script = """
    use strict;
    use warnings;
    my $child = fork();
    die $! unless defined $child;
    if ($child == 0) {
      $SIG{TERM} = 'IGNORE';
      open my $cfh, '>', $ARGV[1] or die $!;
      print {$cfh} $$;
      close $cfh;
      close STDOUT;
      close STDERR;
      sleep 30;
      exit 0;
    }
    close STDOUT;
    close STDERR;
    setpgrp(0, getpgrp(getppid())) or die $!;
    open my $lfh, '>', $ARGV[0] or die $!;
    print {$lfh} $$;
    close $lfh;
    sleep 30;
    """
  let command = Command(
    executable: "/usr/bin/perl",
    arguments: ["-e", script, leaderPidFile.path, childPidFile.path],
    timeoutSeconds: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + Command.defaultTermGraceSeconds + ProcessCommandRunner.graceSeconds + 2)
  let leaderText = try String(contentsOf: leaderPidFile, encoding: .utf8)
  let leaderPid = try #require(Int32(leaderText.trimmingCharacters(in: .whitespacesAndNewlines)))
  let childText = try String(contentsOf: childPidFile, encoding: .utf8)
  let childPid = try #require(Int32(childText.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(leaderPid))
  #expect(await processGone(childPid))
}

/// Whether `pid` is gone within two seconds, polled every 50 ms: a killed process is reaped
/// by its new parent a moment after the signal, not at once.
private func processGone(_ pid: Int32) async -> Bool {
  for _ in 0..<40 {
    if kill(pid, 0) == -1 { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return false
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func outputPastTheCapIsReadAndDropped() async throws {
  let scratch = try Scratch()
  let cap = ProcessCommandRunner.maxOutputBytes
  // Twice the cap, so the pipe would fill and stall the command if it were not drained.
  let command = try scratch.script(
    "head -c \(cap * 2) /dev/zero\nexit 0\n", timeout: 20)
  let outcome = await run(command)
  guard case .exited(let code, let output, _) = outcome else {
    Issue.record("expected an exit, got \(outcome)")
    return
  }
  #expect(code == 0)
  #expect(output.count == cap)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aMinimalLaunchEnvironmentStillFindsHomebrewBins() async throws {
  let scratch = try Scratch()
  let command = try scratch.script("printf '%s|%s' \"$PATH\" \"$KEEP_ME\"\nexit 0\n")
  let runner = ProcessCommandRunner(environment: {
    ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "KEEP_ME": "present"]
  })
  let expected = CommandOutcome.exited(
    code: 0,
    output: Data("/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin|present".utf8),
    errorTail: "")

  let runOutcome = await withCheckedContinuation { continuation in
    runner.run(command) { continuation.resume(returning: $0) }
  }
  #expect(runOutcome == expected)

  let startOutcome = await withCheckedContinuation { continuation in
    _ = runner.start(command) { continuation.resume(returning: $0) }
  }
  #expect(startOutcome == expected)
}
