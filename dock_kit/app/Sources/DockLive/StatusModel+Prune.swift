// Old runs leaving the Done list: Clear Checked, the
// age-out, and the Settings window's choices that drive it.
//
// Excluded from coverage as a real-host seam: it reads and writes `app-settings.json`, runs
// the kit's `forget` through the Runner, and sleeps a day at a time. Which runs go, and what
// the confirmation says, are DockCore's (`Prune`, `AppPreferences`), tested there.
import DockCore
import Foundation

extension StatusModel {
  /// The Done heading's button, and what its failure is called on the status line.
  static let clearTitle = "Clear Checked"
  /// What a failed age-out is called on the status line.
  static let ageOutTitle = "Removing old runs"

  /// Every checked run in the Done list, newest first: what Clear Checked removes. A row
  /// with no mark is checked, but for the run the pane followed while the queue may
  /// still move on from it (``QueueFollow/holdsMark(_:in:)``).
  var checkedJobs: [String] {
    guard let status, let seen else { return [] }
    return Prune.checked(status, seen: seen, holding: pane)
  }

  /// Read the Settings window's file from *document*'s state folder, once, then age out
  /// the checked runs past the limit and start the daily age-out.
  func loadPreferences(_ document: StatusDocument) {
    guard preferences == nil else { return }
    preferences = PreferencesFile.read(path: AppPreferences.path(stateDir: document.stateDir))
    ageOut()
    startDailyAgeOut()
  }

  /// Keep *next* as the Settings window's choices, write them, and age out again under them.
  /// Before the first status read there is no state folder to write to, so the window's
  /// controls stay disabled until then (``SettingsView``). The days field calls this only
  /// with a committed value, on Return or when it loses focus, never per keystroke.
  func setPreferences(_ next: AppPreferences) {
    guard let status, preferences != nil, next != preferences else { return }
    preferences = next
    do {
      try PreferencesFile.write(next, to: AppPreferences.path(stateDir: status.stateDir))
    } catch {
      Log.handoff.error(
        "The settings file could not be written: \(error.localizedDescription, privacy: .private)")
      statusLine = "The settings file could not be written: \(error.localizedDescription)"
    }
    ageOut()
  }

  /// Ask once before clearing every checked run: the count, and which items lose
  /// their actions with their newest run. Clear runs `forget` on the runs named here.
  func askClearChecked() {
    guard let status else { return }
    let jobs = checkedJobs
    guard !jobs.isEmpty else { return }
    let prompt = Prune.clearPrompt(status, clearing: jobs)
    let text = [prompt.title, prompt.message].compactMap { $0 }.joined(separator: "\n\n")
    sheet = PendingSheet(text: text, title: "Clear", answer: .forget(jobs))
  }

  /// Ask once before clearing a single Done row by its job id.
  func askForgetRow(_ jobID: String) {
    guard let status, let prompt = Prune.forgetPrompt(status, jobID: jobID) else { return }
    let text = [prompt.title, prompt.message].compactMap { $0 }.joined(separator: "\n\n")
    sheet = PendingSheet(text: text, title: "Clear", answer: .forget([jobID]))
  }

  /// Remove *jobIDs* from the history through the kit, then read the status again; a
  /// failure puts *title* on the status line (`Clear Checked failed (exit 2): ...`). A
  /// *background* removal (the age-out) never clears the line when it succeeds.
  func forget(_ jobIDs: [String], title: String = clearTitle, background: Bool = false) {
    guard !jobIDs.isEmpty else { return }
    run(
      Commands.forget(jobIDs, settings: settings), timeoutSeconds: Commands.boundSeconds,
      title: title, following: nil, background: background)
  }

  /// Remove the checked runs past the Settings window's day limit, newest runs included,
  /// without asking; nothing while the switch is off. It runs in the background, so
  /// a quiet success leaves the status line as it was.
  func ageOut() {
    guard let status, let seen, let preferences else { return }
    forget(
      Prune.aged(status, seen: seen, holding: pane, preferences: preferences, now: .now),
      title: Self.ageOutTitle, background: true)
  }

  /// Age out once a day while the app runs. A canceled sleep throws, which ends the loop
  /// when ``stop()`` cancels the task.
  func startDailyAgeOut() {
    ageOutTicker?.cancel()
    ageOutTicker = Task { [weak self] in
      while (try? await Task.sleep(for: .seconds(Prune.secondsPerDay))) != nil {
        self?.ageOut()
      }
    }
  }
}
