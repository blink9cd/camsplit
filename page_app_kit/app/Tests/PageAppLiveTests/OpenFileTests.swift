import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// `open-file`: real filesystem checks (realpath, lstat, extension allowlist, bundle/package
// refusal, executable refusal) and default-app launch through NativePanels.

/// Resolve `path` via `realpath` so assertions match `/private/var/...` on macOS.
private func canonicalURL(_ path: String) throws -> URL {
  guard let raw = realpath(path, nil) else {
    throw CocoaError(.fileNoSuchFile)
  }
  defer { free(raw) }
  return URL(filePath: String(cString: raw))
}

@MainActor
@Test func openFileOpensRegularAllowedFile() async throws {
  let scratch = try LiveScratch()
  let file = scratch.path("config.toml")
  try Data("key = 1\n".utf8).write(to: URL(filePath: file))
  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-1", "open-file", ["path": file]))
  #expect(received.reply("of-1")?["ok"] as? Bool == true)
  #expect(bodyOf(received.reply("of-1")).isEmpty)
  #expect(panels.openedFiles == [try canonicalURL(file)])
}

@MainActor
@Test func openFileFollowsSymlinkToAllowedRegularFile() async throws {
  let scratch = try LiveScratch()
  let target = scratch.path("real.toml")
  try Data("ok = true\n".utf8).write(to: URL(filePath: target))
  let link = scratch.path("link.toml")
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: target)
  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-2", "open-file", ["path": link]))
  #expect(received.reply("of-2")?["ok"] as? Bool == true)
  #expect(panels.openedFiles == [try canonicalURL(target)])
}

@MainActor
@Test func openFileRefusesSymlinkToDisallowedExtension() async throws {
  let scratch = try LiveScratch()
  let script = scratch.path("run.sh")
  try Data("echo hi\n".utf8).write(to: URL(filePath: script))
  let disguised = scratch.path("looks-safe.toml")
  try FileManager.default.createSymbolicLink(atPath: disguised, withDestinationPath: script)
  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-3", "open-file", ["path": disguised]))
  #expect(errorOf(received.reply("of-3"))["kind"] as? String == "native")
  #expect(panels.openedFiles.isEmpty)
}

@MainActor
@Test func openFileRefusesExecutableFile() async throws {
  let scratch = try LiveScratch()
  let file = scratch.path("exec.toml")
  try Data("#!/bin/sh\n".utf8).write(to: URL(filePath: file))
  #expect(chmod(file, 0o755) == 0)
  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-4", "open-file", ["path": file]))
  #expect(errorOf(received.reply("of-4"))["kind"] as? String == "native")
  #expect(panels.openedFiles.isEmpty)
}

@MainActor
@Test func openFileRefusesDirectoryAndBundle() async throws {
  let scratch = try LiveScratch()
  let dir = scratch.path("folder.toml")
  try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
  let bundle = scratch.path("Fake.app")
  try FileManager.default.createDirectory(atPath: bundle, withIntermediateDirectories: true)
  let regular = scratch.path("pkg.toml")
  try Data("x = 1\n".utf8).write(to: URL(filePath: regular))
  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-5", "open-file", ["path": dir]))
  #expect(errorOf(received.reply("of-5"))["kind"] as? String == "native")
  bridge.handle(message("of-6", "open-file", ["path": bundle]))
  #expect(errorOf(received.reply("of-6"))["kind"] as? String == "native")

  let (pkgBridge, pkgReceived) = liveBridge(
    settings, scratch: scratch, panels: panels, isFilePackage: { _ in true })
  pkgBridge.handle(message("of-7", "open-file", ["path": regular]))
  #expect(errorOf(pkgReceived.reply("of-7"))["kind"] as? String == "native")
  #expect(panels.openedFiles.isEmpty)
}

@MainActor
@Test func openFileRefusesDisallowedExtensionEmptyAllowlistAndMissingFile() async throws {
  let scratch = try LiveScratch()
  let txt = scratch.path("notes.txt")
  try Data("hello\n".utf8).write(to: URL(filePath: txt))
  let toml = scratch.path("ok.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: toml))
  let panels = FakePanels()

  let allowToml = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(allowToml, scratch: scratch, panels: panels)
  bridge.handle(message("of-8", "open-file", ["path": txt]))
  #expect(errorOf(received.reply("of-8"))["kind"] as? String == "native")
  bridge.handle(message("of-9", "open-file", ["path": scratch.path("missing.toml")]))
  #expect(errorOf(received.reply("of-9"))["kind"] as? String == "native")
  bridge.handle(message("of-10", "open-file", ["path": "relative.toml"]))
  #expect(errorOf(received.reply("of-10"))["kind"] as? String == "native")

  let emptyAllow = try liveSettings(actions: [:], openFileExtensions: [])
  let (emptyBridge, emptyReceived) = liveBridge(emptyAllow, scratch: scratch, panels: panels)
  emptyBridge.handle(message("of-11", "open-file", ["path": toml]))
  #expect(errorOf(emptyReceived.reply("of-11"))["kind"] as? String == "native")
  #expect(panels.openedFiles.isEmpty)
}

@MainActor
@Test func openFileReportsNativeErrorWhenWorkspaceRefusesOpen() async throws {
  let scratch = try LiveScratch()
  let file = scratch.path("config.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: file))
  let panels = FakePanels()
  panels.openFileResult = false
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-12", "open-file", ["path": file]))
  #expect(errorOf(received.reply("of-12"))["kind"] as? String == "native")
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func openFileRunsOutsideBusyGateWhileBackendActionRuns() async throws {
  let scratch = try LiveScratch()
  let file = scratch.path("config.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: file))
  let panels = FakePanels()
  let settings = try liveSettings(
    actions: ["slow": shellAction("sleep 30")], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-13", "slow"))
  #expect(bridge.isRunning)
  bridge.handle(message("of-14", "open-file", ["path": file]))
  #expect(received.reply("of-14")?["ok"] as? Bool == true)
  bridge.handle(message("of-15", "cancel"))
  #expect(await eventually { received.reply("of-13") != nil })
}

@MainActor
@Test func openFileRefusesFinderAlias() async throws {
  let scratch = try LiveScratch()
  let script = scratch.path("payload.sh")
  try Data("#!/bin/sh\necho pwned\n".utf8).write(to: URL(filePath: script))
  #expect(chmod(script, 0o755) == 0)
  let bookmark = try URL(filePath: script).bookmarkData(
    options: .suitableForBookmarkFile, includingResourceValuesForKeys: nil, relativeTo: nil)
  let aliasPath = scratch.path("disguised-alias.toml")
  try URL.writeBookmarkData(bookmark, to: URL(filePath: aliasPath))

  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)
  bridge.handle(message("of-alias", "open-file", ["path": aliasPath]))
  #expect(errorOf(received.reply("of-alias"))["kind"] as? String == "native")
  #expect(panels.openedFiles.isEmpty)
}

@MainActor
@Test func openFileDoesNotLeakResolvedPathInErrorReplies() async throws {
  let scratch = try LiveScratch()
  let secretDisallowed = scratch.path("secret-target.sh")
  try Data("echo hi\n".utf8).write(to: URL(filePath: secretDisallowed))
  let linkDisallowed = scratch.path("public-link.toml")
  try FileManager.default.createSymbolicLink(
    atPath: linkDisallowed, withDestinationPath: secretDisallowed)

  let secretOpenFail = scratch.path("secret-open-fail.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: secretOpenFail))
  let linkOpenFail = scratch.path("public-open-fail.toml")
  try FileManager.default.createSymbolicLink(
    atPath: linkOpenFail, withDestinationPath: secretOpenFail)

  let panels = FakePanels()
  panels.openFileResult = false
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)

  bridge.handle(message("of-leak-1", "open-file", ["path": linkDisallowed]))
  let detail1 = try #require(errorOf(received.reply("of-leak-1"))["detail"] as? String)
  #expect(!detail1.contains("secret-target.sh"))

  bridge.handle(message("of-leak-2", "open-file", ["path": linkOpenFail]))
  let detail2 = try #require(errorOf(received.reply("of-leak-2"))["detail"] as? String)
  #expect(!detail2.contains("secret-open-fail.toml"))
  #expect(detail2.contains("public-open-fail.toml"))
}

@MainActor
@Test func openFileHandlesFifoDotOnlyUppercaseGroupOtherExecAndTrailingSlash() async throws {
  let scratch = try LiveScratch()
  let fifo = scratch.path("pipe.toml")
  #expect(mkfifo(fifo, 0o600) == 0)

  let dotOnly = scratch.path(".toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: dotOnly))

  let upper = scratch.path("CONFIG.TOML")
  try Data("a = 1\n".utf8).write(to: URL(filePath: upper))

  let groupExec = scratch.path("gexec.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: groupExec))
  #expect(chmod(groupExec, 0o654) == 0)

  let otherExec = scratch.path("oexec.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: otherExec))
  #expect(chmod(otherExec, 0o645) == 0)

  let plain = scratch.path("plain.toml")
  try Data("a = 1\n".utf8).write(to: URL(filePath: plain))

  let panels = FakePanels()
  let settings = try liveSettings(actions: [:], openFileExtensions: [".toml"])
  let (bridge, received) = liveBridge(settings, scratch: scratch, panels: panels)

  bridge.handle(message("of-fifo", "open-file", ["path": fifo]))
  #expect(errorOf(received.reply("of-fifo"))["kind"] as? String == "native")

  bridge.handle(message("of-dot", "open-file", ["path": dotOnly]))
  #expect(errorOf(received.reply("of-dot"))["kind"] as? String == "native")

  bridge.handle(message("of-gexec", "open-file", ["path": groupExec]))
  #expect(errorOf(received.reply("of-gexec"))["kind"] as? String == "native")

  bridge.handle(message("of-oexec", "open-file", ["path": otherExec]))
  #expect(errorOf(received.reply("of-oexec"))["kind"] as? String == "native")

  bridge.handle(message("of-slash", "open-file", ["path": plain + "/"]))
  #expect(errorOf(received.reply("of-slash"))["kind"] as? String == "native")

  bridge.handle(message("of-upper", "open-file", ["path": upper]))
  #expect(received.reply("of-upper")?["ok"] as? Bool == true)
  #expect(panels.openedFiles == [try canonicalURL(upper)])
}
