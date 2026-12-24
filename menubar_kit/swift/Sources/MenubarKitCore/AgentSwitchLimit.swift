/// The longest a tray lets a command that switches an agent run, in seconds: the app's own
/// Start at login, or another agent's switch, either way.
///
/// A switch is a chain of launchctl calls, each of which may take its whole minute on a busy
/// machine: off is disable, bootout, and the wait for absent; on is enable, bootstrap, and the
/// waits for loaded and for the app to run. A command stopped partway leaves the agent half
/// switched, so this outlasts the slowest chain that still works. It is only a backstop: a
/// launchd that fails is reported by the command itself, sooner.
public let agentSwitchLimitSeconds: Double = 900
