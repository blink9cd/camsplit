import DockCore
import Foundation
import Testing

@testable import DockLive

// The live layer at the file system: the watch on the state folder and history file, the
// notifications file writer, the bounded record read, and the item URLs a drop hands over.

@MainActor
@Test(.timeLimit(.minutes(1)))
func aWriteToTheHistoryFileTriggersARefresh() async throws {
  let scratch = try LiveScratch()
  try scratch.write("", to: "history.jsonl")
  let fires = Fires()
  let watch = PathWatch { fires.count += 1 }
  watch.watch([scratch.folder.path, scratch.path("history.jsonl")])
  defer { watch.stop() }
  #expect(watch.watchedCount == 2)
  let handle = try FileHandle(forWritingTo: URL(filePath: scratch.path("history.jsonl")))
  try handle.seekToEnd()
  try handle.write(contentsOf: Data("{}\n".utf8))
  try handle.close()
  #expect(await eventually { fires.count > 0 })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aNewJobFileInAWatchedFolderTriggersARefresh() async throws {
  let scratch = try LiveScratch()
  let fires = Fires()
  let watch = PathWatch { fires.count += 1 }
  // A path not there yet is skipped, and watched once a later call finds it.
  watch.watch([scratch.folder.path, scratch.path("pending")])
  defer { watch.stop() }
  #expect(watch.watchedCount == 1)
  try FileManager.default.createDirectory(
    atPath: scratch.path("pending"), withIntermediateDirectories: false)
  #expect(await eventually { fires.count > 0 })
  watch.watch([scratch.folder.path, scratch.path("pending")])
  #expect(watch.watchedCount == 2)
  let before = fires.count
  try scratch.write("{}", to: "pending/job.json")
  #expect(await eventually { fires.count > before })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStoppedWatchWatchesNothing() async throws {
  let scratch = try LiveScratch()
  let fires = Fires()
  let watch = PathWatch { fires.count += 1 }
  watch.watch([scratch.folder.path])
  watch.stop()
  #expect(watch.watchedCount == 0)
  try scratch.write("{}", to: "x.json")
  // A negative check: a fire would land within this window, as the tests above show.
  #expect(!(await eventually(within: 1) { fires.count > 0 }))
}

// A pipe named like the history is opened for its events at once, never waited on for a
// writer: the watch arms on the main thread. The open runs on a
// thread of its own; one that blocks is let go by opening the pipe's writing end, so a
// regression fails the test instead of hanging the suite.
@Test(.timeLimit(.minutes(1)))
func aPipeIsOpenedForItsEventsWithoutWaiting() throws {
  let scratch = try LiveScratch()
  let fifo = scratch.path("history.jsonl")
  try #require(mkfifo(fifo, 0o600) == 0)
  let opened = DispatchSemaphore(value: 0)
  let descriptor = OpenedDescriptor()
  Thread.detachNewThread {
    descriptor.value = PathWatch.openForEvents(fifo)
    opened.signal()
  }
  let inTime = opened.wait(timeout: .now() + 5) == .success
  if !inTime {
    close(open(fifo, O_WRONLY | O_NONBLOCK))
    opened.wait()
  }
  #expect(inTime)
  #expect(descriptor.value >= 0)
  close(descriptor.value)
}

/// The descriptor the opening thread hands back, read only after its semaphore signals.
private final class OpenedDescriptor: @unchecked Sendable {
  var value: Int32 = -1
}

@Test func theNotificationsFileIsWrittenWholeIntoAPrivateFolder() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/app-notifications.json")
  try NotificationsFileWriter.write(allowed: true, to: file)
  let first = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(filePath: file)))
  #expect(first as? [String: Bool] == ["allowed": true])
  let mode =
    try FileManager.default.attributesOfItem(atPath: scratch.path("state"))[
      .posixPermissions] as? Int
  #expect(mode == 0o700)
  let fileMode =
    try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(fileMode == 0o600)
  try NotificationsFileWriter.write(allowed: false, to: file)
  let second = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(filePath: file)))
  #expect(second as? [String: Bool] == ["allowed": false])
}

@MainActor
@Test func notifierSyncPermissionHealsTamperedFile() async throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/app-notifications.json")
  let expected = NotificationsFile.data(allowed: false)
  let notifier = Notifier()
  notifier.configure(notificationsFile: file)

  await notifier.syncPermission()
  #expect(try Data(contentsOf: URL(filePath: file)) == expected)

  // Deleted file heals on next sync even though the effective boolean did not change.
  try FileManager.default.removeItem(atPath: file)
  await notifier.syncPermission()
  #expect(try Data(contentsOf: URL(filePath: file)) == expected)

  // Corrupted content heals.
  try Data("{corrupt".utf8).write(to: URL(filePath: file))
  await notifier.syncPermission()
  #expect(try Data(contentsOf: URL(filePath: file)) == expected)

  // Widened permissions heal back to 0600.
  try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: file)
  await notifier.syncPermission()
  let healedMode =
    try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(healedMode == 0o600)

  // Symlink in place of the file is replaced with a regular 0600 file.
  let target = scratch.path("other.json")
  try expected.write(to: URL(filePath: target))
  try FileManager.default.removeItem(atPath: file)
  try FileManager.default.createSymbolicLink(atPath: file, withDestinationPath: target)
  await notifier.syncPermission()
  var info = stat()
  #expect(lstat(file, &info) == 0)
  #expect((info.st_mode & S_IFMT) == S_IFREG)
  #expect((info.st_mode & 0o777) == 0o600)
  #expect(try Data(contentsOf: URL(filePath: file)) == expected)
}

@Test func theSeenFileIsWrittenWholeAndReadBack() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/app-seen.json")
  let now = Date(timeIntervalSince1970: 1_765_180_800)
  // Missing: a fresh file from now, nothing written yet.
  #expect(SeenFile.read(path: file, now: now) == Seen.fresh(now: now))
  let seen = Seen(since: "2025-12-08T08:00:00Z", jobs: ["00000001765180000009-00000009"])
  try SeenFile.write(seen, to: file)
  let mode =
    try FileManager.default.attributesOfItem(atPath: scratch.path("state"))[
      .posixPermissions] as? Int
  #expect(mode == 0o700)
  #expect(try Data(contentsOf: URL(filePath: file)) == seen.data)
  #expect(SeenFile.read(path: file, now: Date()) == seen)
  // A folder standing at the path is there but unreadable: no run opened, never fresh,
  // since a fresh file's since would cover every run that ended before now.
  try FileManager.default.createDirectory(
    atPath: scratch.path("state/folder.json"), withIntermediateDirectories: false)
  #expect(SeenFile.read(path: scratch.path("state/folder.json"), now: now) == .unreadable)
  // A folder that cannot be searched hides whether the file is there (EACCES, not
  // ENOENT): unreadable too, never fresh.
  let shut = scratch.path("shut")
  try FileManager.default.createDirectory(atPath: shut, withIntermediateDirectories: false)
  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: shut)
  defer { try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: shut) }
  #expect(SeenFile.read(path: shut + "/app-seen.json", now: now) == .unreadable)
}

@Test func thePreferencesFileIsWrittenWholeAndReadBack() throws {
  let scratch = try LiveScratch()
  let file = scratch.path("state/app-settings.json")
  // Missing: the defaults, nothing written yet.
  #expect(PreferencesFile.read(path: file) == AppPreferences())
  #expect(!FileManager.default.fileExists(atPath: file))
  let prefs = AppPreferences(autoRemove: false, days: 12)
  try PreferencesFile.write(prefs, to: file)
  let mode =
    try FileManager.default.attributesOfItem(atPath: scratch.path("state"))[
      .posixPermissions] as? Int
  #expect(mode == 0o700)
  #expect(try Data(contentsOf: URL(filePath: file)) == prefs.data)
  #expect(PreferencesFile.read(path: file) == prefs)
}

@Test func aRecordIsReadNoFurtherThanOneBytePastItsBound() throws {
  let scratch = try LiveScratch()
  try scratch.write(String(repeating: "x", count: 64), to: "big.json")
  let data = try #require(RecordFile.read(path: scratch.path("big.json"), maxBytes: 10))
  #expect(data.count == 11)
  let small = try #require(RecordFile.read(path: scratch.path("big.json"), maxBytes: 100))
  #expect(small.count == 64)
  #expect(RecordFile.read(path: scratch.path("missing.json"), maxBytes: 10) == nil)
}

@Test func aRecordInsideItsItemIsReadThroughALinkThatStaysInside() throws {
  let scratch = try LiveScratch()
  let files = FileManager.default
  try files.createDirectory(
    atPath: scratch.path("Album/.tool/run"), withIntermediateDirectories: true)
  try scratch.write("{}", to: "Album/.tool/run/manifest.json")
  let item = scratch.path("Album")
  let direct = RecordFile.read(
    path: scratch.path("Album/.tool/run/manifest.json"), inside: item, maxBytes: 10)
  #expect(direct == Data("{}".utf8))
  // A link that stays inside the item is followed.
  try files.createSymbolicLink(
    atPath: scratch.path("Album/.tool/latest"), withDestinationPath: "run")
  let linked = RecordFile.read(
    path: scratch.path("Album/.tool/latest/manifest.json"), inside: item, maxBytes: 10)
  #expect(linked == Data("{}".utf8))
}

@Test func aRecordBehindALinkOutOfItsItemIsRefused() throws {
  let scratch = try LiveScratch()
  let files = FileManager.default
  try files.createDirectory(atPath: scratch.path("Album"), withIntermediateDirectories: true)
  try files.createDirectory(atPath: scratch.path("outside/run"), withIntermediateDirectories: true)
  try scratch.write("{}", to: "outside/run/manifest.json")
  // A folder link out of the item, and a file link out of it, are both refused.
  try files.createSymbolicLink(
    atPath: scratch.path("Album/.tool"), withDestinationPath: scratch.path("outside"))
  try files.createSymbolicLink(
    atPath: scratch.path("Album/record.json"),
    withDestinationPath: scratch.path("outside/run/manifest.json"))
  let item = scratch.path("Album")
  #expect(
    RecordFile.read(path: scratch.path("Album/.tool/run/manifest.json"), inside: item, maxBytes: 10)
      == nil)
  #expect(
    RecordFile.read(path: scratch.path("Album/record.json"), inside: item, maxBytes: 10) == nil)
  // The same file read without the containment check is there, so the refusal is the check's.
  #expect(RecordFile.read(path: scratch.path("Album/record.json"), maxBytes: 10) != nil)
}

@Test func aRecordUnderAMissingItemIsRefused() throws {
  let scratch = try LiveScratch()
  #expect(
    RecordFile.read(path: scratch.path("gone/r.json"), inside: scratch.path("gone"), maxBytes: 10)
      == nil)
}

@Test func aFolderIsHandedOverInDirectoryFormAndAFileAsWritten() throws {
  let scratch = try LiveScratch()
  try FileManager.default.createDirectory(
    atPath: scratch.path("Album"), withIntermediateDirectories: false)
  try scratch.write("", to: "one.mp3")
  let folder = ItemURLs.directoryForm(
    URL(filePath: scratch.path("Album"), directoryHint: .notDirectory))
  #expect(folder.hasDirectoryPath)
  let file = ItemURLs.directoryForm(URL(filePath: scratch.path("one.mp3")))
  #expect(!file.hasDirectoryPath)
  let web = try #require(URL(string: "example-dock://finished/x"))
  #expect(ItemURLs.directoryForm(web) == web)
}

@Test func anItemsPathIsComparedWithItsLinksResolved() throws {
  let scratch = try LiveScratch()
  try FileManager.default.createDirectory(
    atPath: scratch.path("Album"), withIntermediateDirectories: false)
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("link"), withDestinationPath: scratch.path("Album"))
  let real = try #require(ItemURLs.canonicalPath(URL(filePath: scratch.path("Album"))))
  #expect(ItemURLs.canonicalPath(URL(filePath: scratch.path("link"))) == real)
  #expect(real.hasSuffix("/Album"))
  // The temporary folder sits behind a link on macOS; the kit resolves it the same way.
  #expect(!real.hasPrefix("/var/"))
  #expect(ItemURLs.canonicalPath(URL(filePath: scratch.path("missing"))) == nil)
}
