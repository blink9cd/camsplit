import Foundation
import Testing

@testable import DockCore

// The argv the live layer runs: the baked interpreter and entry, then named options only.
// Nothing here ever reaches a shell, so an item's name passes as one argv part, unchanged.

@Test func theSettingsDecodeFromTheBakedFile() throws {
  let settings = try settingsFixture()
  #expect(settings.name == "example-tool")
  #expect(settings.displayName == "Example Tool")
  #expect(settings.scheme == "example-tool-dock")
  #expect(settings.interpreter == "/opt/example/bin/python3")
  #expect(settings.entry == "/opt/example/tool/example_entry.py")
  #expect(settings.accepts.folders)
  #expect(settings.accepts.extensions == [".mp3", ".tar.gz"])
}

@Test func enqueueRunsTheActionOnEveryItemAndDrains() throws {
  let argv = Commands.enqueue(
    try settingsFixture(), action: "sync",
    items: [
      URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory),
      URL(filePath: "/music/one.mp3", directoryHint: .notDirectory),
    ])
  #expect(
    argv == [
      "/opt/example/bin/python3", "/opt/example/tool/example_entry.py",
      "--mode", "enqueue-and-drain", "--action", "sync",
      "--items", "/music/Paper Lanterns", "/music/one.mp3",
    ])
}

@Test func aHostileItemNamePassesAsOneArgvPartUnchanged() throws {
  let hostile = "/music/a \"b\" $(rm -rf ~); `x` 'y' \\z\n--mode"
  let argv = Commands.enqueue(
    try settingsFixture(), action: "run",
    items: [URL(filePath: hostile, directoryHint: .isDirectory)])
  #expect(argv.last == hostile)
  #expect(argv.count == 8)
}

@Test func aURLThatIsNotAFileIsNeverPassedAsAnItem() throws {
  let argv = Commands.enqueue(
    try settingsFixture(), action: "run",
    items: [try #require(URL(string: "https://example.com/x"))])
  #expect(argv.isEmpty)
}

@Test func unresolvedPortableSettingsProduceEmptyCommands() throws {
  let raw = #"""
    {"name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
     "homebrew": {"formula": "example", "python_rel": "libexec/bin/python", "entry_rel": "libexec/entry.py"},
     "accepts": {"folders": true, "extensions": []}}
    """#
  let settings = try JSONDecoder().decode(AppSettings.self, from: Data(raw.utf8))
  #expect(Commands.status(settings, rows: 10).isEmpty)
  #expect(Commands.enqueueGlobal(settings, action: "doctor").isEmpty)
  #expect(Commands.stop(settings, jobID: "00000001765180000000-3fa2c91e").isEmpty)
  #expect(Commands.remove(settings, jobID: "00000001765180000000-3fa2c91e").isEmpty)
  #expect(Commands.forget(["00000001765180000000-3fa2c91e"], settings: settings).isEmpty)
  #expect(
    Commands.enqueue(
      settings, action: "run",
      items: [URL(filePath: "/music/Album", directoryHint: .isDirectory)]
    ).isEmpty)
}

@Test func statusAsksForJSONAndTheRows() throws {
  #expect(
    Commands.status(try settingsFixture(), rows: 200) == [
      "/opt/example/bin/python3", "/opt/example/tool/example_entry.py",
      "--mode", "status", "--format", "json", "--rows", "200",
    ])
}

@Test func stopAndRemoveNameTheJob() throws {
  let settings = try settingsFixture()
  let id = "00000001765180000000-3fa2c91e"
  #expect(Commands.stop(settings, jobID: id).suffix(4) == ["--mode", "stop", "--job", id])
  #expect(Commands.remove(settings, jobID: id).suffix(4) == ["--mode", "remove", "--job", id])
}

@Test func theForgetCommandNamesEachJob() throws {
  let job9 = "00000001765180000009-00000009"
  let job7 = "00000001765180000007-00000007"
  let argv = Commands.forget([job9, job7], settings: try settingsFixture())
  #expect(argv.suffix(6) == ["--mode", "forget", "--job", job9, "--job", job7])
  #expect(Array(argv.prefix(2)) == Commands.base(try settingsFixture()))
}

@Test func enqueueWithFileAppendsFileOptionAfterItems() throws {
  let argv = Commands.enqueue(
    try settingsFixture(), action: "choose-cover",
    items: [URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)],
    file: "/tmp/front cover.jpg")
  #expect(
    argv == [
      "/opt/example/bin/python3", "/opt/example/tool/example_entry.py",
      "--mode", "enqueue-and-drain", "--action", "choose-cover",
      "--items", "/music/Paper Lanterns", "--file", "/tmp/front cover.jpg",
    ])
}
