// Backend action execution for `BridgeHandler`, including local and portable Homebrew runtime
// resolution and child `PATH` synthesis.
//
// Excluded from coverage as a real-host seam alongside `BridgeHandler.swift`; proven by
// `PageAppLiveTests`.
import Foundation
import MenubarKitCore
import PageAppCore

extension BridgeHandler {
  /// Run the allowlisted `action` with `request`, unless another runs or the interpreter is
  /// gone; the reply arrives at `source` when the run ends.
  func runBackend(id: String, action: String, request: Data, source: WindowRole) {
    // decodeMessage admitted the action, so its spec is present.
    guard let spec = settings.actions[action] else { return }
    if let busy = gate.begin(action) {
      receive(source, shapeError(id: id, error: busy))
      return
    }
    let resolvedRuntime: PageAppCore.ResolvedHomebrewRuntime?
    if let homebrew = settings.homebrew {
      let resolution = PageAppCore.HomebrewRuntime.resolve(
        homebrew, roots: homebrewRoots, isDirectory: Self.isFolder,
        isExecutable: { FileManager.default.isExecutableFile(atPath: $0) })
      switch resolution {
      case .failure(let error):
        finishEarly(id: id, detail: error.description, source: source)
        return
      case .success(let runtime):
        resolvedRuntime = runtime
      }
    } else if let python = settings.python {
      guard FileManager.default.isExecutableFile(atPath: python) else {
        finishEarly(id: id, detail: Self.missingInterpreter(python), source: source)
        return
      }
      resolvedRuntime = nil
    } else {
      finishEarly(id: id, detail: Self.missingInterpreter(""), source: source)
      return
    }
    let file: URL
    do {
      file = try requests.write(request)
    } catch {
      finishEarly(id: id, detail: error.description, source: source)
      return
    }
    start(id: id, spec: spec, file: file, runtime: resolvedRuntime, source: source)
  }

  /// Wait after `SIGTERM` before escalating to `SIGKILL` for cancelable actions, giving
  /// `bounded_run.kill_live_trees()` (`KILL_GRACE_SECONDS = 5.0`) full headroom to reap
  /// child trees cleanly on Stop Run or app quit.
  static let cancelableTermGraceSeconds: Double = 6.0

  /// Spawn the run for `spec` over the request `file`, and answer `id` at `source` when it ends.
  private func start(
    id: String, spec: ActionSpec, file: URL, runtime: PageAppCore.ResolvedHomebrewRuntime?,
    source: WindowRole
  ) {
    let termGraceSeconds =
      spec.cancelable ? Self.cancelableTermGraceSeconds : Command.defaultTermGraceSeconds
    let command: Command
    if let runtime {
      switch buildArgv(spec, runtime: runtime, requestPath: file.path) {
      case .failure(let error):
        requests.remove(file)
        finishEarly(id: id, detail: error.description, source: source)
        return
      case .success(let argv):
        guard let executable = argv.first,
          executable.hasPrefix("/"),
          !executable.contains("=")
        else {
          requests.remove(file)
          finishEarly(
            id: id,
            detail: "portable backend executable must be an absolute path without '='",
            source: source)
          return
        }
        let envPath = inheritedPath ?? ProcessInfo.processInfo.environment["PATH"]
        let path = PageAppCore.HomebrewRuntime.childPath(for: runtime, inheritedPath: envPath)
        command = Command(
          executable: "/usr/bin/env", arguments: ["PATH=\(path)"] + argv,
          timeoutSeconds: spec.timeoutSeconds, termGraceSeconds: termGraceSeconds)
      }
    } else {
      let argv = buildArgv(spec, python: settings.python ?? "", requestPath: file.path)
      command = Command(
        executable: argv[0], arguments: Array(argv.dropFirst()),
        timeoutSeconds: spec.timeoutSeconds, termGraceSeconds: termGraceSeconds)
    }
    let requests = requests
    let runID = UUID()
    activeRunID = runID
    let handle = runner.start(command) { [weak self] outcome in
      requests.remove(file)
      // The runner normally reports on a later main-actor turn, when `running` is set and
      // the handle's flag already holds if a cancel ended the run.
      let canceled = self?.running?.handle.isCanceled ?? false
      let facts = outcomeFacts(outcome, canceled: canceled, timeoutSeconds: spec.timeoutSeconds)
      self?.finish(id: id, facts: facts, source: source)
    }
    if activeRunID == runID {
      running = (handle, spec)
    }
  }

  /// Release the gate and send the run's reply to `source`.
  private func finish(id: String, facts: OutcomeFacts, source: WindowRole) {
    activeRunID = nil
    running = nil
    gate.end()
    receive(source, shapeReply(id: id, outcome: facts))
    let waiting = afterStop
    afterStop = []
    for done in waiting { done() }
  }

  /// Release the gate taken for a run that could not start, and send a `backend` error.
  private func finishEarly(id: String, detail: String, source: WindowRole) {
    gate.end()
    receive(source, shapeError(id: id, error: .backend(detail)))
  }

  /// The `backend` detail when the baked interpreter is gone.
  static func missingInterpreter(_ path: String) -> String {
    "the interpreter \(path) is missing or cannot run; reinstall the app"
  }
}
