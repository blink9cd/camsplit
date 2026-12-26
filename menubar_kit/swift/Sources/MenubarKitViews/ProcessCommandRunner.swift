// The status commands, run as real processes.
//
// Excluded from coverage as a real-host seam: it only spawns a command, reads its output,
// and reports how it ended. Every judgment about the answer is the using app's, and tested
// there; this file's behavior at the process boundary is proven by the
// MenubarKitViewsSmokeTests target.
import Foundation
import MenubarKitCore
import os

/// `CommandRunner` over `posix_spawn`: each command runs in a process group of its own,
/// with standard input on /dev/null, its output capped, and its standard error's tail kept,
/// and always reports by its timeout plus `graceSeconds`.
///
/// The deadline, not end-of-file, ends the wait: a grandchild that inherited standard
/// output can hold the pipe open after the command itself is gone, so the reader polls
/// and gives up when told, and the whole process group is killed at the timeout.
///
/// `start` is `run` with a `CommandHandle` whose `cancel()` kills the group sooner. A
/// canceled run reports `.exited(code: 128 + SIGKILL, ...)`; callers read cancellation from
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
  init(environment: @escaping @Sendable () -> [String: String]) {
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

  /// Run `command` as `run` does, and return a handle whose `cancel()` kills its process
  /// group at once rather than at the timeout.
  ///
  /// `done` still fires exactly once. After a cancel the outcome is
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

  /// Run `command` to its end, its timeout, or a cancel through `cancel`, blocking the
  /// calling thread for at most the timeout, plus `graceSeconds` (one shared wait for both
  /// pipes), plus one second for each of the two readers to stop.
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
    let exited = DispatchSemaphore(value: 0)
    let status = OSAllocatedUnfairLock<Int32?>(initialState: nil)
    Thread {
      let code = spawned.waitForExit()
      status.withLock { $0 = code }
      exited.signal()
    }.start()
    let deadline = DispatchTime.now() + command.timeoutSeconds
    let inTime = waitForExit(exited, until: deadline, cancel: cancel)
    // From here a cancel is a no-op: either one already landed, and the run reports as
    // canceled, or the run's own ending stands.
    let canceled = cancel?.finish() ?? false
    // The wait ends early on a cancel or the timeout, and either kills the group. A cancel
    // that landed after an in-time exit kills nothing: the leader is already reaped, so its
    // group id may have been reused. It still reports as canceled, agreeing with the flag.
    if !inTime { spawned.killGroup() }
    // After an exit, a stray child may still hold the pipe; after a kill, the reader needs
    // a moment to see the end. Either way the wait is bounded, and anything still in the
    // group is killed. A stray that left the group (`setsid`) and closed its output is
    // neither seen nor killed: it can outlive the report, though it holds nothing the
    // report waits on.
    // One grace period for both pipes: the second reader gets only what the first left.
    let graceEnd = ProcessInfo.processInfo.systemUptime + graceSeconds
    let outputDone = reader.finished(within: graceSeconds)
    let remaining = max(graceEnd - ProcessInfo.processInfo.systemUptime, 0)
    if !(outputDone && errorReader.finished(within: remaining)) {
      spawned.killGroup()
    }
    let output = reader.stop()
    let errorBytes = errorReader.stop()
    let errorTail = CommandOutcome.errorTail(from: errorBytes)
    // A cancel reports the kill it made, whatever the command's own status would have been.
    if canceled { return .exited(code: 128 + SIGKILL, output: output, errorTail: errorTail) }
    guard inTime, let code = status.withLock({ $0 }) else { return .timedOut }
    return .exited(code: code, output: output, errorTail: errorTail)
  }

  /// Whether `exited` was signaled by `deadline`. With a `cancel` flag the wait runs in
  /// `cancelPollSeconds` slices and also ends, false, once the flag is set; without one it is
  /// a single wait.
  nonisolated private static func waitForExit(
    _ exited: DispatchSemaphore, until deadline: DispatchTime, cancel: CancelFlag?
  ) -> Bool {
    guard let cancel else { return exited.wait(timeout: deadline) == .success }
    while !cancel.isCanceled {
      let slice = min(deadline, .now() + cancelPollSeconds)
      if exited.wait(timeout: slice) == .success { return true }
      if DispatchTime.now() >= deadline { return false }
    }
    return false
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

  /// Wait for the command itself to exit; its exit code, or 128 plus the killing signal.
  func waitForExit() -> Int32 {
    var status: Int32 = 0
    while waitpid(pid, &status, 0) == -1, errno == EINTR {}
    let signal = status & 0x7f
    return signal == 0 ? (status >> 8) & 0xff : 128 + signal
  }

  /// Kill every process in the command's group, strays included.
  func killGroup() {
    kill(-pid, SIGKILL)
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
      try check(
        "posix_spawnattr_setflags",
        posix_spawnattr_setflags(
          &attributes, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT)))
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

/// Reads a nonblocking descriptor on its own thread until its end, a stop, or an error,
/// keeping at most `cap` bytes (the first, or the last), and closes it when done.
private final class OutputReader: Sendable {
  /// Which bytes survive past the cap.
  enum Keep: Sendable {
    /// The first `cap` bytes: a status answer reads from its start.
    case head
    /// The last `cap` bytes: an error's reason is its last line.
    case tail
  }

  /// What the reader has, and whether it has been told to stop.
  private struct State {
    var kept = Data()
    var stopped = false
  }

  /// How long one poll waits, in milliseconds, before checking for a stop.
  private static let pollMilliseconds: Int32 = 50
  /// How much one read takes.
  private static let readSize = 64 * 1024

  private let state = OSAllocatedUnfairLock(initialState: State())
  private let done = DispatchSemaphore(value: 0)

  /// A reader of `descriptor`, started at once.
  init(descriptor: Int32, cap: Int, keep: Keep) {
    Thread { [self] in
      drain(descriptor, cap: cap, keep: keep)
      close(descriptor)
      done.signal()
    }.start()
  }

  /// Whether the output reached its end within `seconds`.
  func finished(within seconds: Double) -> Bool {
    guard done.wait(timeout: .now() + seconds) == .success else { return false }
    done.signal()  // Left signaled, so a later `stop` does not wait again.
    return true
  }

  /// Tell the reader to stop, wait for it (a poll at most), and return what it kept.
  func stop() -> Data {
    state.withLock { $0.stopped = true }
    _ = done.wait(timeout: .now() + .seconds(1))
    return state.withLock { $0.kept }
  }

  /// Read until end-of-file, an error, or a stop.
  private func drain(_ descriptor: Int32, cap: Int, keep: Keep) {
    var buffer = [UInt8](repeating: 0, count: Self.readSize)
    while !state.withLock({ $0.stopped }) {
      var entry = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
      let ready = poll(&entry, 1, Self.pollMilliseconds)
      if ready == 0 || (ready < 0 && errno == EINTR) { continue }
      let count = read(descriptor, &buffer, buffer.count)
      if count < 0, errno == EAGAIN || errno == EINTR { continue }
      guard count > 0 else { return }
      let chunk = Data(buffer[0..<count])
      state.withLock { state in
        switch keep {
        case .head: state.kept.append(chunk.prefix(max(cap - state.kept.count, 0)))
        case .tail: state.kept = Data((state.kept + chunk).suffix(cap))
        }
      }
    }
  }
}
