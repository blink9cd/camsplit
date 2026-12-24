import Foundation
import Testing

@testable import DockCore

// How a finished command reads in the window's status line, and the small facts the live
// layer reads at launch: the settings option, the watched paths, and the notifications file.

@Test func aCleanExitLeavesTheStatusLineAlone() {
  let outcome = CommandOutcome.exited(code: 0, output: Data("{}".utf8), errorTail: "noise")
  #expect(outcome.statusLine(doing: "Status") == nil)
}

@Test func aFailedExitNamesItsCodeAndTheLastErrorLine() {
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "not waiting")
  #expect(outcome.statusLine(doing: "Remove") == "Remove failed (exit 1): not waiting")
}

@Test func aFailedExitWithNoErrorTextNamesItsCodeAlone() {
  let outcome = CommandOutcome.exited(code: 2, output: Data(), errorTail: "")
  #expect(outcome.statusLine(doing: "Stop") == "Stop failed (exit 2)")
}

@Test func aTimeoutAndAFailedStartSaySo() {
  #expect(CommandOutcome.timedOut.statusLine(doing: "Status") == "Status did not finish in time")
  #expect(
    CommandOutcome.couldNotStart("no such file").statusLine(doing: "Process")
      == "Process could not start: no such file")
}

// An enqueue-and-drain's exit 1 means each item's failure is already in its row and its
// notification, so the status line does not repeat it; any other failure still shows.
@Test func exitOneIsSilentWhenFailuresAreReported() {
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "x")
  #expect(outcome.statusLine(doing: "Find lyrics", failuresReported: true) == nil)
}

@Test func exitTwoStillShowsWhenFailuresAreReported() {
  let outcome = CommandOutcome.exited(code: 2, output: Data(), errorTail: "x")
  #expect(
    outcome.statusLine(doing: "Find lyrics", failuresReported: true)
      == "Find lyrics failed (exit 2): x")
}

@Test func theDefaultKeepsTodaysLine() {
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "x")
  #expect(outcome.statusLine(doing: "Find lyrics") == "Find lyrics failed (exit 1): x")
}

@Test func exitOneShowsForAStop() {
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "not running")
  #expect(
    outcome.statusLine(doing: "Stop", failuresReported: false)
      == "Stop failed (exit 1): not running")
}

@Test func onlyAZeroExitClearsTheLine() {
  #expect(CommandOutcome.exited(code: 0, output: Data(), errorTail: "").clearsStatusLine)
  #expect(!CommandOutcome.exited(code: 1, output: Data(), errorTail: "").clearsStatusLine)
  #expect(!CommandOutcome.timedOut.clearsStatusLine)
  #expect(!CommandOutcome.couldNotStart("no such file").clearsStatusLine)
}

// The status line once a command ends: its own line when it has one; cleared by a clean
// exit, unless something else (a hand-off's announcement, the notifier) wrote it meanwhile.
@Test func aCommandsOwnLineReplacesWhateverWasThere() {
  let outcome = CommandOutcome.exited(code: 2, output: Data(), errorTail: "x")
  let line = StatusLineRule.after(
    outcome, doing: "Find lyrics", failuresReported: true, lineAtStart: nil, lineNow: "other")
  #expect(line == "Find lyrics failed (exit 2): x")
}

@Test func aCleanExitClearsALineNobodyWroteMeanwhile() {
  let outcome = CommandOutcome.exited(code: 0, output: Data(), errorTail: "")
  let line = StatusLineRule.after(
    outcome, doing: "Remove", failuresReported: false, lineAtStart: "old", lineNow: "old")
  #expect(line == nil)
}

@Test func aCleanExitKeepsALineWrittenWhileItRan() {
  let outcome = CommandOutcome.exited(code: 0, output: Data(), errorTail: "")
  let line = StatusLineRule.after(
    outcome, doing: "Find lyrics", failuresReported: true, lineAtStart: nil,
    lineNow: "The notification could not be posted: x")
  #expect(line == "The notification could not be posted: x")
}

@Test func aReportedExitOneKeepsTheHandOffsLine() {
  // The drain's exit 1 once overwrote the line the hand-off had just written.
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "")
  let line = StatusLineRule.after(
    outcome, doing: "Sync timing", failuresReported: true, lineAtStart: "old",
    lineNow: "handed over")
  #expect(line == "handed over")
}

@Test func aReportedExitOneLeavesAnUnchangedLine() {
  let outcome = CommandOutcome.exited(code: 1, output: Data(), errorTail: "")
  let line = StatusLineRule.after(
    outcome, doing: "Sync timing", failuresReported: true, lineAtStart: "old", lineNow: "old")
  #expect(line == "old")
}

// A background command (the age-out) never clears the line on a quiet success: the owner
// did not start it, and may not have read the line yet.
@Test func aBackgroundCleanExitKeepsTheLine() {
  let outcome = CommandOutcome.exited(code: 0, output: Data(), errorTail: "")
  #expect(StatusLineRule.afterBackground(outcome, doing: "Removing", lineNow: "old") == "old")
  #expect(StatusLineRule.afterBackground(outcome, doing: "Removing", lineNow: nil) == nil)
}

@Test func aBackgroundFailureStillReports() {
  let outcome = CommandOutcome.exited(code: 2, output: Data(), errorTail: "x")
  #expect(
    StatusLineRule.afterBackground(outcome, doing: "Removing", lineNow: "old")
      == "Removing failed (exit 2): x")
}

@Test func enqueueAndDrainReportsFailuresElsewhere() throws {
  let settings = try settingsFixture()
  let item = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let enqueue = Commands.enqueue(settings, action: "run", items: [item])
  #expect(Commands.reportsFailuresElsewhere(enqueue))
  #expect(!Commands.reportsFailuresElsewhere(Commands.stop(settings, jobID: "j")))
  #expect(!Commands.reportsFailuresElsewhere(Commands.remove(settings, jobID: "j")))
  #expect(!Commands.reportsFailuresElsewhere(Commands.status(settings, rows: 5)))
  // A mode option with no value after it names no mode.
  #expect(!Commands.reportsFailuresElsewhere(["--mode"]))
}

@Test func theErrorTailIsTheLastLineWithText() {
  #expect(CommandOutcome.errorTail(from: Data("one\ntwo  \n\n".utf8)) == "two")
  #expect(CommandOutcome.errorTail(from: Data("\n \n".utf8)) == "")
  #expect(CommandOutcome.errorTail(from: Data([0xFF, 0x0A, 0x61])) == "a")
}

@Test func theSettingsOptionNamesAFileAfterIt() {
  #expect(
    LaunchOptions.settingsPath(["app", "--settings", "/s/dock-app.json"]) == "/s/dock-app.json")
  #expect(LaunchOptions.settingsPath(["app", "--settings"]) == nil)
  #expect(LaunchOptions.settingsPath(["app", "-NSDocumentRevisionsDebugMode", "YES"]) == nil)
}

// A signed bundle must never run another interpreter or entry from `--settings`: the
// resource it seals always wins. Only a debug build asks this at all: a release build
// never reads the option (`SettingsTrust`), so only a build-folder run, which has no
// resource, can be pointed at another file.
@Test func theBundledSettingsWinOverTheSettingsOption() {
  let arguments = ["app", "--settings", "/tmp/other.json"]
  #expect(source(arguments, bundled: "/b/dock-app.json") == "/b/dock-app.json")
  #expect(source(["app"], bundled: "/b/dock-app.json") == "/b/dock-app.json")
}

@Test func withoutABundledFileTheSettingsOptionIsRead() {
  let arguments = ["app", "--settings", "/s/dock-app.json"]
  #expect(source(arguments, bundled: nil) == "/s/dock-app.json")
  #expect(source(["app"], bundled: nil) == nil)
  #expect(source(["app", "--settings"], bundled: nil) == nil)
}

/// ``LaunchOptions/settingsSource(arguments:bundled:)``, shortened.
private func source(_ arguments: [String], bundled: String?) -> String? {
  LaunchOptions.settingsSource(arguments: arguments, bundled: bundled)
}

@Test func theWatchCoversTheStateFolderItsQueueAndTheHistory() throws {
  let paths = WatchPaths.paths(try statusFixture("status-history.json"))
  #expect(
    paths == [
      "/state/example-tool-dock", "/state/example-tool-dock/pending",
      "/state/example-tool-dock/running", "/state/example-tool-dock/history.jsonl",
    ])
}

@Test func theNotificationsFileIsOneFlag() throws {
  for allowed in [true, false] {
    let data = NotificationsFile.data(allowed: allowed)
    let decoded = try JSONSerialization.jsonObject(with: data) as? [String: Bool]
    #expect(decoded == ["allowed": allowed])
  }
}
