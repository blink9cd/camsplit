import Foundation
import Testing

@testable import MenubarKitViews

// The live file watch at its file-system boundary, over a temporary folder of the test's
// own. Nothing here reads or writes outside that folder.

/// A temporary parent folder, removed when the test ends, with the watched folder inside.
private struct Scratch: ~Copyable {
  let parent: URL

  init() throws {
    parent = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-watch-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: parent)
  }

  /// The folder holding the watched file.
  var folder: URL { parent.appendingPathComponent("state", isDirectory: true) }
  /// The watched file.
  var file: URL { folder.appendingPathComponent("watched.json") }

  /// Make the watched folder.
  func makeFolder() throws {
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  /// Replace the watched file the way its writer does: a temporary file, then a rename.
  func replaceFile(_ text: String) throws {
    try Data(text.utf8).write(to: file, options: .atomic)
  }

  /// The watched folder's inode number.
  func folderInode() throws -> UInt64 {
    let attributes = try FileManager.default.attributesOfItem(atPath: folder.path)
    return try #require((attributes[.systemFileNumber] as? NSNumber)?.uint64Value)
  }
}

/// Counts how often the watch fired.
@MainActor
private final class Fires {
  var count = 0
}

/// A short retry, so a test of a missing or replaced folder waits a moment, not 30 s.
private let quickRetry = 0.1

/// Whether `condition` holds within `seconds`, polled every 50 ms on the main actor, which
/// lets the watch's main-queue events run in between.
@MainActor
private func eventually(within seconds: Double = 5, _ condition: () -> Bool) async -> Bool {
  let polls = Int(seconds / 0.05)
  for _ in 0..<polls {
    if condition() { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return condition()
}

/// A watch on `scratch`'s watched file, counting into `fires`, started.
@MainActor
private func startWatch(_ scratch: borrowing Scratch, _ fires: Fires) -> FileWatch {
  let watch = FileWatch(file: scratch.file.path, retrySeconds: quickRetry) { fires.count += 1 }
  watch.start()
  return watch
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anAtomicReplaceFiresTheWatch() async throws {
  let scratch = try Scratch()
  try scratch.makeFolder()
  try scratch.replaceFile("{}")
  let fires = Fires()
  let watch = startWatch(scratch, fires)
  defer { watch.stop() }
  #expect(await eventually { watch.watchedInode == (try? scratch.folderInode()) })
  try scratch.replaceFile("{\"format\": 1}")
  #expect(await eventually { fires.count > 0 })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aReplacedFolderIsWatchedAgain() async throws {
  let scratch = try Scratch()
  try scratch.makeFolder()
  let fires = Fires()
  let watch = startWatch(scratch, fires)
  defer { watch.stop() }
  let old = try scratch.folderInode()
  #expect(await eventually { watch.watchedInode == old })
  // The old folder moved aside and a new one made in its place, as a reinstall might.
  try FileManager.default.moveItem(
    at: scratch.folder, to: scratch.parent.appendingPathComponent("old-state"))
  try scratch.makeFolder()
  let new = try scratch.folderInode()
  #expect(new != old)
  #expect(await eventually { watch.watchedInode == new })
  let before = fires.count
  try scratch.replaceFile("{}")
  #expect(await eventually { fires.count > before })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aFolderMissingAtStartIsWatchedOnceMade() async throws {
  let scratch = try Scratch()
  let fires = Fires()
  let watch = startWatch(scratch, fires)
  defer { watch.stop() }
  #expect(watch.watchedInode == nil)
  try scratch.makeFolder()
  let inode = try scratch.folderInode()
  #expect(await eventually { watch.watchedInode == inode })
  // Arming on a folder that appeared reads the file afresh, since it may already be there.
  #expect(fires.count > 0)
  let before = fires.count
  try scratch.replaceFile("{}")
  #expect(await eventually { fires.count > before })
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStoppedWatchWatchesNothing() async throws {
  let scratch = try Scratch()
  try scratch.makeFolder()
  let fires = Fires()
  let watch = startWatch(scratch, fires)
  #expect(await eventually { watch.watchedInode != nil })
  watch.stop()
  #expect(watch.watchedInode == nil)
  let before = fires.count
  try scratch.replaceFile("{}")
  // A negative check: a fire would land within this window, as the tests above show.
  #expect(!(await eventually(within: 1) { fires.count != before }))
}
