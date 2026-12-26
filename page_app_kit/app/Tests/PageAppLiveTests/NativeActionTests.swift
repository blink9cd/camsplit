import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// The native actions, answered in Swift: the panels are fakes that answer at once, the files
// live in a temporary folder of the test's own, and the recent folders in a UserDefaults
// suite of the test's own, removed at the end.

@MainActor
@Test func chooseFolderRepliesThePanelsChoiceOrNull() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.folder = "/path/Chosen"
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  bridge.handle(message("n-1", "choose-folder"))
  #expect(bodyOf(received.reply("n-1"))["path"] as? String == "/path/Chosen")
  panels.folder = nil
  bridge.handle(message("n-2", "choose-folder"))
  #expect(bodyOf(received.reply("n-2"))["path"] is NSNull)
}

@MainActor
@Test func chooseFilePassesTheExtensionsToThePanel() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.file = "/path/words.json"
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  bridge.handle(message("n-3", "choose-file", ["extensions": ["json", "txt"]]))
  #expect(panels.askedExtensions == ["json", "txt"])
  #expect(panels.askedDirectories == false)
  #expect(bodyOf(received.reply("n-3"))["path"] as? String == "/path/words.json")
}

@MainActor
@Test func chooseFileWithDirectoriesEnablesDirectoryPicking() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.file = "/path/export-folder"
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  bridge.handle(
    message("n-3d", "choose-file", ["extensions": ["zip"], "directories": true]))
  #expect(panels.askedExtensions == ["zip"])
  #expect(panels.askedDirectories == true)
  #expect(bodyOf(received.reply("n-3d"))["path"] as? String == "/path/export-folder")
}

@MainActor
@Test func saveFileCopiesTheSourceToTheChosenDestination() async throws {
  let scratch = try LiveScratch()
  try Data("<svg/>".utf8).write(to: URL(filePath: scratch.path("out.svg")))
  try Data("old".utf8).write(to: URL(filePath: scratch.path("copy.svg")))
  let panels = FakePanels()
  panels.destination = scratch.path("copy.svg")
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  let request: [String: Any] = ["source": scratch.path("out.svg"), "suggested_name": "Mine.svg"]
  bridge.handle(message("n-4", "save-file", request))
  #expect(panels.askedName == "Mine.svg")
  #expect(bodyOf(received.reply("n-4"))["path"] as? String == scratch.path("copy.svg"))
  let copied = try String(contentsOfFile: scratch.path("copy.svg"), encoding: .utf8)
  #expect(copied == "<svg/>")
}

@MainActor
@Test func saveFileDismissedRepliesNullAndCopiesNothing() async throws {
  let scratch = try LiveScratch()
  try Data("<svg/>".utf8).write(to: URL(filePath: scratch.path("out.svg")))
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  let request: [String: Any] = ["source": scratch.path("out.svg"), "suggested_name": "Mine.svg"]
  bridge.handle(message("n-5", "save-file", request))
  #expect(bodyOf(received.reply("n-5"))["path"] is NSNull)
}

@MainActor
@Test func saveFileOfAMissingSourceIsANativeError() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.destination = scratch.path("copy.svg")
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  let request: [String: Any] = ["source": scratch.path("gone.svg"), "suggested_name": "x.svg"]
  bridge.handle(message("n-6", "save-file", request))
  #expect(errorOf(received.reply("n-6"))["kind"] as? String == "native")
  #expect(!FileManager.default.fileExists(atPath: scratch.path("copy.svg")))
}

@MainActor
@Test func aNativeRequestMissingItsFieldsIsANativeError() async throws {
  let scratch = try LiveScratch()
  let (bridge, received) = liveBridge(try liveSettings(actions: [:]), scratch: scratch)
  bridge.handle(message("n-7", "reveal"))
  #expect(errorOf(received.reply("n-7"))["kind"] as? String == "native")
}

@MainActor
@Test func revealShowsAPathThatExistsAndRefusesOneThatDoesNot() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  bridge.handle(message("n-8", "reveal", ["path": scratch.folder.path]))
  #expect(received.reply("n-8")?["ok"] as? Bool == true)
  #expect(panels.revealed == [scratch.folder.path])
  bridge.handle(message("n-9", "reveal", ["path": scratch.path("gone")]))
  #expect(errorOf(received.reply("n-9"))["kind"] as? String == "native")
  #expect(panels.revealed.count == 1)
}

@MainActor
@Test func openRecentNotesAFolderThatExistsFirst() async throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  recents.note("/path/Older")
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, recents: recents)
  bridge.handle(message("n-10", "open-recent", ["path": scratch.folder.path]))
  #expect(received.reply("n-10")?["ok"] as? Bool == true)
  #expect(recents.paths.first == scratch.folder.path)
  #expect(received.events.isEmpty)
}

@MainActor
@Test func openRecentDropsAFolderThatIsGoneAndTellsThePage() async throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let gone = scratch.path("Moved Away")
  recents.note(gone)
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, recents: recents)
  bridge.handle(message("n-11", "open-recent", ["path": gone]))
  #expect(!recents.paths.contains(gone))
  #expect(received.events.first?["event"] as? String == "recent-missing")
  #expect(received.events.first?["path"] as? String == gone)
  #expect(received.reply("n-11")?["ok"] as? Bool == true)
}

@MainActor
@Test func choosingARecentMenuItemTellsThePageOrDropsItWhenGone() async throws {
  let scratch = try LiveScratch()
  let (recents, discard) = scratchRecents()
  defer { discard() }
  let gone = scratch.path("Gone")
  recents.note(gone)
  recents.note(scratch.folder.path)
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, recents: recents)
  bridge.chooseRecent(scratch.folder.path)
  #expect(received.events.last?["item"] as? String == "open-recent")
  #expect(received.events.last?["path"] as? String == scratch.folder.path)
  bridge.chooseRecent(gone)
  #expect(received.events.last?["event"] as? String == "recent-missing")
  #expect(recents.paths == [scratch.folder.path])
}

@MainActor
@Test func recentFoldersKeepPathsOnlyNewestFirstAndBounded() async throws {
  let (recents, discard) = scratchRecents()
  defer { discard() }
  for index in 0..<(RecentFolders.limit + 3) { recents.note("/path/P\(index)") }
  recents.note("/path/P5")
  #expect(recents.paths.count == RecentFolders.limit)
  #expect(recents.paths.first == "/path/P5")
  #expect(recents.paths.filter { $0 == "/path/P5" }.count == 1)
  recents.clear()
  #expect(recents.paths.isEmpty)
}

@MainActor
@Test(arguments: [true, false])
func confirmRepliesThePanelsAnswerAndPassesItsWords(_ answer: Bool) async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.confirmAnswer = answer
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  let body = "a.csv: 9 rows\n\nNo undo."
  let words = ["title": "Hand over?", "message": body, "confirm": "Go"]
  bridge.handle(message("n-12", "confirm", words))
  #expect(bodyOf(received.reply("n-12"))["confirmed"] as? Bool == answer)
  let asked = ConfirmRequest(title: "Hand over?", message: body, confirm: "Go")
  #expect(panels.askedConfirm == [asked])
}

@MainActor
@Test func aConfirmOverItsLimitIsANativeErrorAndShowsNoSheet() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  let (bridge, received) = liveBridge(
    try liveSettings(actions: [:]), scratch: scratch, panels: panels)
  let words = ["title": String(repeating: "t", count: 121), "message": "M", "confirm": "Go"]
  bridge.handle(message("n-13", "confirm", words))
  #expect(errorOf(received.reply("n-13"))["kind"] as? String == "native")
  #expect(panels.askedConfirm.isEmpty)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func confirmIsAnsweredWhileABackendActionRuns() async throws {
  let scratch = try LiveScratch()
  let panels = FakePanels()
  panels.confirmAnswer = true
  let settings = try liveSettings(actions: ["slow": shellAction("sleep 30")])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("n-14", "slow"))
  #expect(bridge.isRunning)
  bridge.handle(message("n-15", "confirm", ["title": "T", "message": "M", "confirm": "Go"]))
  #expect(bodyOf(received.reply("n-15"))["confirmed"] as? Bool == true)
  bridge.handle(message("n-16", "cancel"))
  #expect(await eventually { received.reply("n-14") != nil })
}
