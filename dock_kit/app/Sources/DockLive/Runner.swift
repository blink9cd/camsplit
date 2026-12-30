// The app's commands, run as real processes.
//
// Excluded from coverage as a real-host seam: it only starts an argv, reads its output, and
// reports how it ended. Every judgment about the outcome is DockCore's, and tested there;
// this file's behavior at the process boundary is proven by the DockLiveTests target.
import DockCore
import Foundation

/// Runs an argv directly, never through a shell, and reports how it ended. Each running
/// `Process` is held here until it exits, and each call returns only once its process has
/// exited, so a launch is never fire-and-forget: the caller awaits it on a task it holds.
///
/// A bounded command past its bound is sent SIGTERM, then SIGKILL after
/// ``killGraceSeconds``. Its output is read until its end, or for ``drainGraceSeconds``
/// after the exit at most, since a grandchild that inherited the pipe can hold it open.
public actor Runner {
  /// Seconds between SIGTERM and SIGKILL for a command past its bound.
  public static let killGraceSeconds: Double = 2
  /// Seconds the output may take to reach its end after the command exits.
  public static let drainGraceSeconds: Double = 2
  /// The most standard output kept: a status document of 200 rows is far smaller.
  static let maxOutputBytes = 16 * 1024 * 1024
  /// The most standard error kept, from its end: enough for the last line.
  static let maxErrorBytes = 8 * 1024
  /// How often a terminated command is checked before SIGKILL, in milliseconds.
  static let pollMilliseconds = 50

  /// The processes started and not yet exited.
  private var running: [ObjectIdentifier: Process] = [:]
  /// Every command's whole environment, or nil to pass this process's own.
  private let environment: [String: String]?

  /// A runner with nothing running, whose commands get *environment* when it is given:
  /// the window passes ``ChildEnvironment/make(inherited:settings:)``'s, so a tool started
  /// from the Dock finds its helpers on the shell's `PATH`.
  public init(environment: [String: String]? = nil) {
    self.environment = environment
  }

  /// How many processes are running now; for DockLiveTests.
  var runningCount: Int { running.count }

  /// Run *argv* to its end, or to *timeoutSeconds* when given, and report how it ended.
  public func run(_ argv: [String], timeoutSeconds: Double?) async -> CommandOutcome {
    guard let program = argv.first else { return .couldNotStart("an empty command") }
    let process = Process()
    process.executableURL = URL(filePath: program)
    process.arguments = Array(argv.dropFirst())
    process.standardInput = FileHandle.nullDevice
    if let environment { process.environment = environment }
    let output = PipeReader(cap: Self.maxOutputBytes, keepTail: false)
    let errors = PipeReader(cap: Self.maxErrorBytes, keepTail: true)
    process.standardOutput = output.pipe
    process.standardError = errors.pipe
    let exited = Signal()
    process.terminationHandler = { _ in exited.resolve(true) }
    do {
      try process.run()
    } catch {
      output.abandon()
      errors.abandon()
      return .couldNotStart(error.localizedDescription)
    }
    let key = ObjectIdentifier(process)
    running[key] = process
    let inTime = await Signal.first(exited, within: timeoutSeconds)
    if !inTime { await stop(process, exited: exited) }
    running[key] = nil
    // One grace for both pipes: a stray child holds both, and the second gets what is left.
    let graceEnd = ProcessInfo.processInfo.systemUptime + Self.drainGraceSeconds
    let kept = await output.finish(within: Self.drainGraceSeconds)
    let left = max(graceEnd - ProcessInfo.processInfo.systemUptime, 0)
    let tail = await errors.finish(within: left)
    guard inTime else { return .timedOut }
    return .exited(
      code: process.terminationStatus, output: kept,
      errorTail: CommandOutcome.errorTail(from: tail))
  }

  /// SIGTERM, a grace polled for the exit, then SIGKILL; returns once it has exited.
  /// Foundation's `Process` does not expose `POSIX_SPAWN_SETPGROUP` or a pre-exec hook, so
  /// this signals the direct child; process-group isolation of grandchildren is handled by
  /// the spawned tool runner itself.
  private func stop(_ process: Process, exited: Signal) async {
    process.terminate()
    let polls = Int(Self.killGraceSeconds * 1000) / Self.pollMilliseconds
    for _ in 0..<polls where process.isRunning {
      try? await Task.sleep(for: .milliseconds(Self.pollMilliseconds))
    }
    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    _ = await exited.value()
  }
}

/// A one-shot yes or no that any number of tasks can await: the first answer wins.
final class Signal: Sendable {
  /// The answer, once given, and the tasks waiting for it.
  private struct State {
    var value: Bool?
    var waiters: [CheckedContinuation<Bool, Never>] = []
  }

  private let state = Locked(State())

  /// Give the answer; a later one is ignored.
  func resolve(_ value: Bool) {
    let waiters = state.with { state -> [CheckedContinuation<Bool, Never>] in
      guard state.value == nil else { return [] }
      state.value = value
      defer { state.waiters = [] }
      return state.waiters
    }
    for waiter in waiters { waiter.resume(returning: value) }
  }

  /// The answer, once given.
  func value() async -> Bool {
    await withCheckedContinuation { continuation in
      let now = state.with { state -> Bool? in
        if state.value == nil { state.waiters.append(continuation) }
        return state.value
      }
      if let now { continuation.resume(returning: now) }
    }
  }

  /// *signal*'s answer, or false when *seconds* pass first; with no bound, its answer.
  /// The watching task ends when *signal* is answered, which its owner always does.
  static func first(_ signal: Signal, within seconds: Double?) async -> Bool {
    guard let seconds else { return await signal.value() }
    let race = Signal()
    Task { race.resolve(await signal.value()) }
    let timer = Task {
      try? await Task.sleep(for: .seconds(seconds))
      race.resolve(false)
    }
    let answer = await race.value()
    timer.cancel()
    return answer
  }
}

/// A value behind a lock, for the few bits of state shared with Foundation's callbacks.
final class Locked<Value>: @unchecked Sendable {
  // Unchecked: every access to `value` goes through `with`, under `lock`.
  private let lock = NSLock()
  private var value: Value

  init(_ value: Value) {
    self.value = value
  }

  /// Run *body* on the value while holding the lock.
  func with<Result>(_ body: (inout Value) -> Result) -> Result {
    lock.lock()
    defer { lock.unlock() }
    return body(&value)
  }
}

/// Reads one pipe as data arrives, keeping at most `cap` bytes, the first or the last, so
/// the pipe never fills and stalls the command.
final class PipeReader: Sendable {
  /// The pipe the command writes to.
  let pipe = Pipe()
  /// Answered true at the end of the output.
  private let ended = Signal()
  private let kept = Locked(Data())

  init(cap: Int, keepTail: Bool) {
    let ended = ended
    let kept = kept
    pipe.fileHandleForReading.readabilityHandler = { handle in
      let chunk = handle.availableData
      guard !chunk.isEmpty else {
        handle.readabilityHandler = nil
        ended.resolve(true)
        return
      }
      kept.with { data in
        if keepTail {
          data = Data((data + chunk).suffix(cap))
        } else if data.count < cap {
          data.append(chunk.prefix(cap - data.count))
        }
      }
    }
  }

  /// What was kept, once the output ends or *seconds* pass; the reading stops either way.
  func finish(within seconds: Double) async -> Data {
    _ = await Signal.first(ended, within: seconds)
    abandon()
    return kept.with { $0 }
  }

  /// Stop reading and close the read end, releasing anyone waiting for the end.
  func abandon() {
    pipe.fileHandleForReading.readabilityHandler = nil
    try? pipe.fileHandleForReading.close()
    ended.resolve(false)
  }
}
