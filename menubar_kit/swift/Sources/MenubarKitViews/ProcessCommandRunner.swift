// The status commands, run as real processes.
//
// Excluded from coverage as a real-host seam: it only spawns a command, reads its output,
// and reports how it ended. Every judgment about the answer is the using app's, and tested
// there; this file's behavior at the process boundary is proven by the
// MenubarKitViewsSmokeTests target.
import Foundation
import MenubarKitCore

/// `CommandRunner` over `posix_spawn`: each command runs in a process group of its own,
/// with stdin on /dev/null, stdout capped, and stderr's tail kept, reporting by its
/// timeout plus `command.termGraceSeconds` (default `Command.defaultTermGraceSeconds`)
/// and `graceSeconds`.
///
/// The deadline, not end-of-file, ends the wait: a grandchild that inherited standard
/// output can hold the pipe open after the command itself is gone, so the reader polls
/// and gives up when told, and the whole process group receives `SIGTERM` (escalating to
/// `SIGKILL` after `termGraceSeconds`) at the timeout.
///
/// `start` is `run` with a `CommandHandle` whose `cancel()` stops the group sooner
/// (`SIGTERM`, then `SIGKILL` if anything remains after `termGraceSeconds`). A canceled
/// run always reports `.exited(code: 128 + SIGKILL, ...)`; callers read cancellation from
/// the handle's `isCanceled`, never from the outcome.
@MainActor
public final class ProcessCommandRunner: CommandRunner {
  /// The most standard output kept, in bytes; a status answer is a few hundred. Output past
  /// it is read and dropped, so the pipe never fills and stalls the command.
  nonisolated public static let maxOutputBytes = 1 << 20
  /// How long to wait, after the timeout's kill or after the command exits, for the
  /// output to reach its end before reporting without it.
  nonisolated public static let graceSeconds: Double = 2
  /// The most standard error kept, in bytes, from its end: enough for the last line, and
  /// bounded so a chatty command cannot grow it.
  nonisolated public static let maxErrorBytes = 8 * 1024

  private let environment: @Sendable () -> [String: String]

  /// A runner over real processes.
  public init() {
    self.environment = { ProcessInfo.processInfo.environment }
  }

  /// A runner using an injected base environment (augmented with Homebrew bin paths at spawn).
  public init(environment: @escaping @Sendable () -> [String: String]) {
    self.environment = environment
  }

  /// Run `command` off the main thread, then report on the main actor.
  public func run(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) {
    let baseEnv = environment()
    DispatchQueue.global(qos: .utility).async {
      let outcome = Self.runBlocking(command, environment: baseEnv)
      Task { @MainActor in done(outcome) }
    }
  }

  /// Run `command` as `run` does, and return a handle whose `cancel()` stops its process
  /// group sooner (`SIGTERM`, escalating to `SIGKILL` after `termGraceSeconds`) rather than
  /// waiting for the timeout.
  ///
  /// `done` still fires exactly once. After a cancel the outcome is always reported as
  /// `.exited(code: 128 + SIGKILL, ...)` with whatever output arrived; `CommandOutcome` has
  /// no cancel flag, so read cancellation from the handle's `isCanceled`, which is already
  /// true when `done` runs.
  public func start(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) -> CommandHandle {
    let handle = CommandHandle()
    let flag = handle.flag
    let baseEnv = environment()
    DispatchQueue.global(qos: .utility).async {
      let outcome = Self.runBlocking(command, cancel: flag, environment: baseEnv)
      Task { @MainActor in done(outcome) }
    }
    return handle
  }

  /// How long one slice of a cancelable wait for the exit lasts, before the cancel flag is
  /// read again: the most a cancel waits before its kill.
  nonisolated static let cancelPollSeconds = 0.05
  /// How long `runBlocking` waits for the leader to become reapable after a timeout/cancel
  /// kill before handing reaping off to the waiter thread.
  nonisolated static let reapWaitSeconds = 1.0

  /// Run `command` to its end, timeout, or cancel, blocking for at most timeout +
  /// `command.termGraceSeconds` (default `Command.defaultTermGraceSeconds`) for
  /// `SIGTERM`-then-`SIGKILL` + `graceSeconds` (shared by both pipes) + 1 s per reader
  /// + `reapWaitSeconds`.
  nonisolated static func runBlocking(
    _ command: Command,
    cancel: CancelFlag? = nil,
    environment: [String: String] = ProcessInfo.processInfo.environment
  ) -> CommandOutcome {
    let spawned: SpawnedGroup
    do {
      spawned = try SpawnedGroup(command, environment: environment)
    } catch {
      // The run ended before it began: close the flag, so a later cancel stays a no-op.
      _ = cancel?.finish()
      return .couldNotStart(error.description)
    }
    let reader = OutputReader(descriptor: spawned.output, cap: maxOutputBytes, keep: .head)
    // Both pipes are read at once, so neither fills and stalls the command.
    let errorReader = OutputReader(descriptor: spawned.error, cap: maxErrorBytes, keep: .tail)
    let coordinator = ReapCoordinator(
      waitWithoutReaping: { spawned.waitWithoutReaping() },
      reap: { spawned.reap() })
    let deadline = DispatchTime.now() + command.timeoutSeconds
    let inTime = coordinator.waitForExit(
      until: deadline, cancel: cancel, pollSeconds: cancelPollSeconds)
    // From here a cancel is a no-op: either one already landed, and the run reports as
    // canceled, or the run's own ending stands.
    let canceled = cancel?.finish() ?? false
    // The wait ends early on a cancel or the timeout, and either kills the group. The leader
    // stays unreaped until after cleanup so the kernel cannot reuse its pid/pgid while
    // `killGroup` or `forceKillGroup` still targets `-pid` (or `pid` on `setpgid` escape).
    if !inTime { spawned.killGroup(graceSeconds: command.termGraceSeconds) }
    // After an exit, a stray child may still hold the pipe; after a kill, the reader needs
    // a moment to see the end. Either way the wait is bounded, and anything still in the
    // group is killed while the leader's zombie still pins the process group id. A stray
    // that left the group (`setsid`) and closed its output is neither seen nor killed: it
    // can outlive the report, though it holds nothing the report waits on.
    // One grace period for both pipes: the second reader gets only what the first left.
    let graceEnd = ProcessInfo.processInfo.systemUptime + graceSeconds
    let outputDone = reader.finished(within: graceSeconds)
    let remaining = max(graceEnd - ProcessInfo.processInfo.systemUptime, 0)
    if !(outputDone && errorReader.finished(within: remaining)) {
      spawned.forceKillGroup()
    }
    let output = reader.stop()
    let errorBytes = errorReader.stop()
    let errorTail = CommandOutcome.errorTail(from: errorBytes)
    // Reap the leader when already exited, or after a bounded post-kill wait. If the leader
    // is still stuck (e.g. D-state), hand reaping off to the waiter thread instead of hanging.
    let code = coordinator.reapOrHandOff(inTime: inTime, waitSeconds: reapWaitSeconds)
    // A cancel reports the kill it made, whatever the command's own status would have been.
    if canceled { return .exited(code: 128 + SIGKILL, output: output, errorTail: errorTail) }
    guard inTime, let code else { return .timedOut }
    return .exited(code: code, output: output, errorTail: errorTail)
  }
}

/// Why a command could not start.
struct SpawnError: Error {
  /// What failed, with the system's reason.
  let description: String
}

/// A command spawned as the leader of a new process group, its standard output and error
/// each on a pipe.
private struct SpawnedGroup: Sendable {
  /// The command's process id, which is also its group id.
  let pid: pid_t
  /// The pipe's read end, nonblocking; the reader owns and closes it.
  let output: Int32
  /// The standard error pipe's read end, nonblocking; its reader owns and closes it.
  let error: Int32

  /// Spawn `command`, or throw why it could not start.
  init(_ command: Command, environment: [String: String]) throws(SpawnError) {
    let (outRead, outWrite) = try Self.makePipe()
    let (errRead, errWrite): (Int32, Int32)
    do throws(SpawnError) {
      (errRead, errWrite) = try Self.makePipe()
    } catch {
      close(outRead)
      close(outWrite)
      throw error
    }
    let result = Self.spawn(
      command, stdout: outWrite, stderr: errWrite, environment: environment)
    close(outWrite)
    close(errWrite)
    let pid: pid_t
    switch result {
    case .success(let spawned):
      pid = spawned
    case .failure(let error):
      close(outRead)
      close(errRead)
      throw error
    }
    for readEnd in [outRead, errRead] {
      _ = fcntl(readEnd, F_SETFL, fcntl(readEnd, F_GETFL) | O_NONBLOCK)
    }
    self.pid = pid
    output = outRead
    error = errRead
  }

  /// A pipe's read and write ends, or why it could not be made.
  private static func makePipe() throws(SpawnError) -> (Int32, Int32) {
    var ends: [Int32] = [-1, -1]
    guard pipe(&ends) == 0 else { throw failure("pipe", errno) }
    return (ends[0], ends[1])
  }

  /// Block until the command itself exits, leaving it unreaped (`WNOWAIT`) so its pid/pgid
  /// cannot be reused before `killGroup` or `forceKillGroup` finishes.
  /// Returns `true` when `waitid` observed the exit, or `false` on a non-`EINTR` error.
  func waitWithoutReaping() -> Bool {
    var info = siginfo_t()
    while true {
      if waitid(P_PID, id_t(pid), &info, WEXITED | WNOWAIT) == 0 { return true }
      if errno != EINTR { return false }
    }
  }

  /// Reap the exited command and return its exit code (or 128 plus the killing signal),
  /// or `nil` if `waitpid` fails with a non-`EINTR` error.
  func reap() -> Int32? {
    var status: Int32 = 0
    while true {
      let result = waitpid(pid, &status, 0)
      if result == pid {
        let signal = status & 0x7f
        return signal == 0 ? (status >> 8) & 0xff : 128 + signal
      }
      if result == -1 && errno == EINTR { continue }
      return nil
    }
  }

  /// How long `killGroup` waits after `SIGTERM` before escalating to `SIGKILL`, so a
  /// leader can trap `SIGTERM` and reap child sessions of its own.
  static let termGraceSeconds: Double = Command.defaultTermGraceSeconds
  /// How often `killGroup` polls whether the process group has exited after `SIGTERM`.
  private static let termPollSeconds: Double = 0.025

  /// Whether `kill(-pid, signal)` reported the process group is gone (`ESRCH`) or unreachable
  /// (`EPERM`, which macOS returns when only zombies remain in the group). On either error,
  /// an unreaped leader may have escaped via `setpgid` (with or without a zombie child left
  /// behind), so kill `pid` directly while it is still pinned unreaped.
  private func groupUnreachable(signal: Int32) -> Bool {
    if kill(-pid, signal) == 0 { return false }
    guard errno == ESRCH || errno == EPERM else { return false }
    _ = kill(pid, SIGKILL)
    return true
  }

  /// Ask every process in the command's group to exit cleanly with `SIGTERM`, wait up to
  /// `termGraceSeconds` for the group to vanish, and escalate to `SIGKILL` if anything
  /// remains.
  func killGroup(graceSeconds: Double = Self.termGraceSeconds) {
    if groupUnreachable(signal: SIGTERM) { return }
    let deadline = ProcessInfo.processInfo.systemUptime + graceSeconds
    while ProcessInfo.processInfo.systemUptime < deadline {
      if groupUnreachable(signal: 0) { return }
      Thread.sleep(forTimeInterval: Self.termPollSeconds)
    }
    if groupUnreachable(signal: 0) { return }
    forceKillGroup()
  }

  /// Force-kill any stray process still in the command's group and the unreaped leader `pid`
  /// directly (safe while `pid` is pinned unreaped via `WNOWAIT`, and catches an escaped
  /// leader even when a live child remains in the original group).
  func forceKillGroup() {
    _ = kill(-pid, SIGKILL)
    _ = kill(pid, SIGKILL)
  }

  /// `posix_spawn` of `command` in a new group, standard output on `stdout`, standard error
  /// on `stderr`, standard input on /dev/null, and no other descriptor inherited.
  private static func spawn(
    _ command: Command, stdout: Int32, stderr: Int32, environment: [String: String]
  ) -> Result<pid_t, SpawnError> {
    var actions: posix_spawn_file_actions_t?
    var attributes: posix_spawnattr_t?
    // Each init is checked before its destroy is armed: destroying one that was never
    // initialized is undefined.
    var code = posix_spawn_file_actions_init(&actions)
    guard code == 0 else { return .failure(failure("posix_spawn_file_actions_init", code)) }
    defer { posix_spawn_file_actions_destroy(&actions) }
    code = posix_spawnattr_init(&attributes)
    guard code == 0 else { return .failure(failure("posix_spawnattr_init", code)) }
    defer { posix_spawnattr_destroy(&attributes) }
    // A setup step that fails refuses the spawn, so a command never starts without its own
    // group or its redirections. Each `check` runs in order and the first failure stops.
    do throws(SpawnError) {
      try check(
        "posix_spawn_file_actions_addopen",
        posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0))
      try check(
        "posix_spawn_file_actions_adddup2",
        posix_spawn_file_actions_adddup2(&actions, stdout, STDOUT_FILENO))
      try check(
        "posix_spawn_file_actions_adddup2",
        posix_spawn_file_actions_adddup2(&actions, stderr, STDERR_FILENO))
      var sigmask = sigset_t()
      sigemptyset(&sigmask)
      var sigdef = sigset_t()
      sigemptyset(&sigdef)
      sigaddset(&sigdef, SIGTERM)
      try check(
        "posix_spawnattr_setflags",
        posix_spawnattr_setflags(
          &attributes,
          Int16(
            POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT
              | POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF)))
      try check("posix_spawnattr_setsigmask", posix_spawnattr_setsigmask(&attributes, &sigmask))
      try check(
        "posix_spawnattr_setsigdefault", posix_spawnattr_setsigdefault(&attributes, &sigdef))
      try check("posix_spawnattr_setpgroup", posix_spawnattr_setpgroup(&attributes, 0))
    } catch {
      return .failure(error)
    }
    return launch(
      command, actions: &actions, attributes: &attributes, environment: environment)
  }

  /// Throw a spawn error naming `call` when its return `code` is not 0.
  private static func check(_ call: String, _ code: Int32) throws(SpawnError) {
    guard code == 0 else { throw failure(call, code) }
  }

  /// `posix_spawn` of `command` with the prepared `actions`, `attributes`, and augmented `envp`.
  private static func launch(
    _ command: Command,
    actions: inout posix_spawn_file_actions_t?,
    attributes: inout posix_spawnattr_t?,
    environment: [String: String]
  ) -> Result<pid_t, SpawnError> {
    let argv = [command.executable] + command.arguments
    var cArgs = argv.map { strdup($0) } + [nil]
    defer { for arg in cArgs { free(arg) } }
    let envEntries = HomebrewRuntime.childEnvironment(from: environment)
    var cEnv = envEntries.map { strdup($0) } + [nil]
    defer { for entry in cEnv { free(entry) } }
    guard !cArgs.dropLast().contains(nil), !cEnv.dropLast().contains(nil) else {
      return .failure(failure("strdup", ENOMEM))
    }
    var pid: pid_t = 0
    let code = posix_spawn(&pid, command.executable, &actions, &attributes, &cArgs, &cEnv)
    return code == 0 ? .success(pid) : .failure(failure("posix_spawn", code))
  }

  /// A spawn error naming `call` and the system's text for `code`.
  private static func failure(_ call: String, _ code: Int32) -> SpawnError {
    SpawnError(description: "\(call): \(String(cString: strerror(code)))")
  }
}
