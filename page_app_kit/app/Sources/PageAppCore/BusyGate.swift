/// One backend action at a time.
///
/// The live layer calls ``begin(_:)`` before it starts a backend action and ``end()`` when the
/// run finishes, however it finishes. Native actions do not pass through the gate: `cancel` in
/// particular must always be accepted, since it is how a running action is stopped.
public struct BusyGate: Sendable {
  /// The backend action now running, or nil when idle.
  public private(set) var running: String?

  /// An idle gate.
  public init() {}

  /// Claim the gate for `action`; returns `busy`, naming the running action, when taken.
  public mutating func begin(_ action: String) -> BridgeError? {
    if let running { return .busy(running) }
    running = action
    return nil
  }

  /// Release the gate.
  public mutating func end() {
    running = nil
  }
}
