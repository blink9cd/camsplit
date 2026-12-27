import Foundation
import MenubarKitCore
import PageAppCore
import Testing

@testable import PageAppLive

// File-mode drops, Open Recent validation, fail-closed file panel content types, and
// synchronous backend runner completion.

/// A synchronous `RunHandle` and `BackendRunner` fake that invokes `done` inline inside `start`.
@MainActor
private final class InlineRunHandle: RunHandle {
  var isCanceled = false
  func cancel() { isCanceled = true }
}

@MainActor
private final class InlineBackendRunner: BackendRunner {
  var runs = 0

  func start(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) -> any RunHandle {
    runs += 1
    let handle = InlineRunHandle()
    let envelope = Data(#"{"schema":1,"ok":true}"#.utf8)
    done(.exited(code: 0, output: envelope, errorTail: ""))
    return handle
  }
}

@MainActor
@Test func handleFileDropAcceptsValidFilesAndRejectsDirectoriesMissingAndDanglingLinks() throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let settings = try liveSettings(
    actions: [:], documentKind: "file", acceptExtensions: [".pdf", ".txt"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, recents: recents)
  var recentsChanges = 0
  bridge.recentsChanged = { recentsChanges += 1 }

  let validPDF = scratch.path("resume.pdf")
  let upperPDF = scratch.path("COVER.PDF")
  let dirNamedPDF = scratch.path("resumes.pdf")
  let missingPDF = scratch.path("missing.pdf")
  let danglingPDF = scratch.path("dangling.pdf")
  let badExt = scratch.path("archive.zip")

  try Data("pdf".utf8).write(to: URL(filePath: validPDF))
  try Data("pdf".utf8).write(to: URL(filePath: upperPDF))
  try Data("zip".utf8).write(to: URL(filePath: badExt))
  try FileManager.default.createDirectory(atPath: dirNamedPDF, withIntermediateDirectories: false)
  try FileManager.default.createSymbolicLink(
    atPath: danglingPDF, withDestinationPath: scratch.path("nonexistent.pdf"))

  bridge.handleFileDrop(
    [validPDF, upperPDF, dirNamedPDF, missingPDF, danglingPDF, badExt], source: .window)

  let droppedEvents = received.events.filter { $0["event"] as? String == "file-dropped" }
  #expect(droppedEvents.count == 1)
  #expect(droppedEvents[0]["paths"] as? [String] == [validPDF, upperPDF])
  #expect(droppedEvents[0]["source"] as? String == "window")

  let rejectedPaths = received.events
    .filter { $0["event"] as? String == "drop-rejected" }
    .compactMap { $0["path"] as? String }
  #expect(rejectedPaths.sorted() == [badExt, danglingPDF, dirNamedPDF, missingPDF].sorted())

  // handleFileDrop leaves Open Recent recording to `open-recent` and never fires recentsChanged.
  #expect(recents.paths.isEmpty)
  #expect(recentsChanges == 0)
}

@MainActor
@Test func handleFileDropWithOnlyInvalidPathsEmitsNoFileDroppedEvent() throws {
  let scratch = try LiveScratch()
  let settings = try liveSettings(
    actions: [:], documentKind: "file", acceptExtensions: [".pdf"])
  let (bridge, received) = liveBridge(settings, scratch: scratch)

  let dirNamedPDF = scratch.path("folder.pdf")
  try FileManager.default.createDirectory(atPath: dirNamedPDF, withIntermediateDirectories: false)
  bridge.handleFileDrop([dirNamedPDF], source: .dock)

  #expect(received.events.count == 1)
  #expect(received.events[0]["event"] as? String == "drop-rejected")
  #expect(received.events[0]["path"] as? String == dirNamedPDF)
}

@MainActor
@Test func chooseRecentAndOpenRecentValidateExtensionsAndFireRecentsChangedOnlyOnChange() throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let settings = try liveSettings(
    actions: [:], documentKind: "file", acceptExtensions: [".pdf", ".docx"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, recents: recents)
  var recentsChanges = 0
  bridge.recentsChanged = { recentsChanges += 1 }

  let validPDF = scratch.path("cv.pdf")
  let secondPDF = scratch.path("cover.pdf")
  let badExtFile = scratch.path("notes.txt")
  let dirNamedPDF = scratch.path("dir.pdf")
  try Data("pdf".utf8).write(to: URL(filePath: validPDF))
  try Data("pdf".utf8).write(to: URL(filePath: secondPDF))
  try Data("txt".utf8).write(to: URL(filePath: badExtFile))
  try FileManager.default.createDirectory(atPath: dirNamedPDF, withIntermediateDirectories: false)

  // open-recent adds valid file and fires recentsChanged once.
  bridge.handle(message("r-1", "open-recent", ["path": validPDF]))
  #expect(received.reply("r-1")?["ok"] as? Bool == true)
  #expect(recents.paths == [validPDF])
  #expect(recentsChanges == 1)

  // Re-noting the already-first path does not fire recentsChanged.
  bridge.handle(message("r-2", "open-recent", ["path": validPDF]))
  #expect(recentsChanges == 1)

  // chooseRecent in file mode emits file-dropped with source "recent" without mutating recents
  // until JS confirms via open-recent.
  bridge.chooseRecent(secondPDF)
  #expect(recents.paths == [validPDF])
  #expect(recentsChanges == 1)
  #expect(received.events.last?["event"] as? String == "file-dropped")
  #expect(received.events.last?["paths"] as? [String] == [secondPDF])
  #expect(received.events.last?["source"] as? String == "recent")

  // chooseRecent rejects an existing file with a disallowed extension and drops it.
  recents.note(badExtFile)
  bridge.chooseRecent(badExtFile)
  #expect(!recents.paths.contains(badExtFile))
  #expect(recentsChanges == 2)
  #expect(received.events.last?["event"] as? String == "recent-missing")
  #expect(received.events.last?["path"] as? String == badExtFile)

  // open-recent rejects a directory named dir.pdf (not in recents -> no recentsChanged).
  bridge.handle(message("r-3", "open-recent", ["path": dirNamedPDF]))
  #expect(recentsChanges == 2)
  #expect(received.events.last?["event"] as? String == "recent-missing")
  #expect(received.events.last?["path"] as? String == dirNamedPDF)
}

@MainActor
@Test func openRecentMissingForwardsRecentMissingToCallerWindowRole() throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let settings = try liveSettings(
    actions: [:], settingsMenu: true, documentKind: "file", acceptExtensions: [".pdf"])
  var mainTexts: [String] = []
  var settingsTexts: [String] = []
  let bridge = BridgeHandler(
    settings: settings, runner: LiveBackendRunner(),
    requests: RequestFiles(folder: scratch.requests), panels: FakePanels(), recents: recents,
    receive: { role, text in
      switch role {
      case .main: mainTexts.append(text)
      case .settings: settingsTexts.append(text)
      }
    })

  let missingPath = scratch.path("gone.pdf")
  bridge.handle(message("rs-1", "open-recent", ["path": missingPath]), from: .settings)

  #expect(mainTexts.isEmpty)
  let decoded = settingsTexts.compactMap {
    try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any]
  }
  let missingEvent = decoded.first { $0["event"] as? String == "recent-missing" }
  #expect(missingEvent?["path"] as? String == missingPath)
  let reply = decoded.first { $0["id"] as? String == "rs-1" }
  #expect(reply?["ok"] as? Bool == true)
}

@MainActor
@Test func chooseFilePanelFailsClosedWhenNonEmptyExtensionsResolveToNoUTType() {
  #expect(AppKitPanels.resolveContentTypes(extensions: [], directories: false)?.isEmpty == true)
  #expect(AppKitPanels.resolveContentTypes(extensions: ["pdf"], directories: false)?.count == 1)
  #expect(AppKitPanels.resolveContentTypes(extensions: ["pdf"], directories: true)?.count == 2)
  #expect(AppKitPanels.resolveContentTypes(extensions: ["", "/bad"], directories: false) == nil)

  let panels = AppKitPanels(window: { nil })
  var answer: String? = "sentinel"
  panels.chooseFile(extensions: [""], directories: false, from: .main) { answer = $0 }
  #expect(answer == nil)
}

@MainActor
@Test func synchronousRunnerCompletionDoesNotLeaveRunningStuck() throws {
  let scratch = try LiveScratch()
  let runner = InlineBackendRunner()
  let received = Received()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let settings = try liveSettings(actions: ["fast": shellAction("true")])
  let bridge = BridgeHandler(
    settings: settings, runner: runner, requests: RequestFiles(folder: scratch.requests),
    panels: FakePanels(), recents: recents, secretsHome: scratch.folder,
    receive: { received.texts.append($0) })

  bridge.handle(message("sync-1", "fast"))
  #expect(!bridge.isRunning)
  #expect(received.reply("sync-1")?["ok"] as? Bool == true)

  bridge.handle(message("sync-2", "fast"))
  #expect(!bridge.isRunning)
  #expect(received.reply("sync-2")?["ok"] as? Bool == true)
  #expect(runner.runs == 2)
}
