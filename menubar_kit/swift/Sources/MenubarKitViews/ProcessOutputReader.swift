// Nonblocking pipe reader and reap coordinator shared by `ProcessCommandRunner`.
//
// Excluded from coverage as part of the real-host `MenubarKitViews` seam; exercised live by
// the MenubarKitViewsSmokeTests target.
import Foundation
import os

/// Reads a nonblocking descriptor on its own thread until its end, a stop, or an error,
/// keeping at most `cap` bytes (the first, or the last), and closes it when done.
final class OutputReader: Sendable {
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

/// Coordinates `waitid(..., WNOWAIT)` on a background thread with `waitpid` reaping on the
/// runner thread, preventing double-reap/PID-reuse races and zombie leaks.
final class ReapCoordinator: Sendable {
  /// Reaping ownership state shared between the waiter thread and `runBlocking`.
  private enum State {
    /// Waiter thread is still blocked in `waitid`.
    case waiting
    /// Waiter observed the exit without reaping; `runBlocking` owns `reap()`.
    case exitedUnreaped
    /// Waiter's `waitid` failed with a non-`EINTR` error; skip `reap()`.
    case waitFailed
    /// `runBlocking` timed out waiting post-kill; waiter thread owns `reap()` on eventual exit.
    case handedOffToWaiter
    /// Reaping ownership has been claimed and executed.
    case reaped
  }

  private let exited = DispatchSemaphore(value: 0)
  private let state = OSAllocatedUnfairLock<State>(initialState: .waiting)
  private let reap: @Sendable () -> Int32?

  /// Start the background waiter thread that calls `waitWithoutReaping` and reaps if handed off.
  init(
    waitWithoutReaping: @escaping @Sendable () -> Bool,
    reap: @escaping @Sendable () -> Int32?
  ) {
    self.reap = reap
    Thread { [self] in
      let waited = waitWithoutReaping()
      let shouldReap = state.withLock { current -> Bool in
        switch current {
        case .waiting:
          current = waited ? .exitedUnreaped : .waitFailed
          return false
        case .handedOffToWaiter:
          current = waited ? .reaped : .waitFailed
          return waited
        case .exitedUnreaped, .waitFailed, .reaped:
          return false
        }
      }
      exited.signal()
      if shouldReap { _ = self.reap() }
    }.start()
  }

  /// Whether the leader exited by `deadline` without being canceled (and `waitid` succeeded).
  func waitForExit(until deadline: DispatchTime, cancel: CancelFlag?, pollSeconds: Double) -> Bool {
    guard let cancel else {
      guard exited.wait(timeout: deadline) == .success else { return false }
      return state.withLock { $0 != .waitFailed }
    }
    while !cancel.isCanceled {
      let slice = min(deadline, .now() + pollSeconds)
      if exited.wait(timeout: slice) == .success {
        return state.withLock { $0 != .waitFailed }
      }
      if DispatchTime.now() >= deadline { return false }
    }
    return false
  }

  /// Reap the leader when already exited (or within `waitSeconds` after a kill); otherwise
  /// hand reaping off to the waiter thread instead of blocking indefinitely.
  func reapOrHandOff(inTime: Bool, waitSeconds: Double) -> Int32? {
    if !inTime, state.withLock({ $0 == .waiting }) {
      _ = exited.wait(timeout: .now() + waitSeconds)
    }
    let ownerReaps = state.withLock { current -> Bool in
      switch current {
      case .exitedUnreaped:
        current = .reaped
        return true
      case .waiting:
        current = .handedOffToWaiter
        return false
      case .waitFailed, .handedOffToWaiter, .reaped:
        return false
      }
    }
    return ownerReaps ? reap() : nil
  }
}
