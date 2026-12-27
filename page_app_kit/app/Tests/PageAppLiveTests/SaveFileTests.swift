import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// `save-file` at the file system: the source must be a regular file, never a link or a
// folder, and the destination is replaced only once a full copy sits beside it, so a failed
// copy leaves what was there intact. Every file lives in a temporary folder of the test's own.

/// A bridge whose save panel answers `destination`, over `scratch`.
@MainActor
private func savingBridge(
  _ scratch: borrowing LiveScratch, destination: String
) throws -> (BridgeHandler, Received) {
  let panels = FakePanels()
  panels.destination = destination
  return liveBridge(try liveSettings(actions: [:]), scratch: scratch, panels: panels)
}

/// A `save-file` message copying `source`.
private func saveMessage(_ id: String, source: String) -> [String: Any] {
  message(id, "save-file", ["source": source, "suggested_name": "Mine.svg"])
}

@MainActor
@Test func aFailedCopyLeavesTheOldDestinationIntact() throws {
  let scratch = try LiveScratch()
  let source = scratch.path("out.svg")
  try Data("<svg/>".utf8).write(to: URL(filePath: source))
  // An unreadable source passes the regular-file check, then fails the copy.
  #expect(chmod(source, 0) == 0)
  defer { chmod(source, 0o600) }
  let destination = scratch.path("copy.svg")
  try Data("old".utf8).write(to: URL(filePath: destination))
  let (bridge, received) = try savingBridge(scratch, destination: destination)
  bridge.handle(saveMessage("s-1", source: source))
  #expect(errorOf(received.reply("s-1"))["kind"] as? String == "native")
  #expect(try String(contentsOfFile: destination, encoding: .utf8) == "old")
  let left = try FileManager.default.contentsOfDirectory(atPath: scratch.folder.path)
  #expect(left.sorted() == ["copy.svg", "out.svg"])
}

@MainActor
@Test func aDestinationThatIsAFolderIsRefused() throws {
  let scratch = try LiveScratch()
  let source = scratch.path("out.svg")
  try Data("<svg/>".utf8).write(to: URL(filePath: source))
  let destination = scratch.path("Folder")
  try FileManager.default.createDirectory(atPath: destination, withIntermediateDirectories: false)
  try Data("keep".utf8).write(to: URL(filePath: destination + "/inner.txt"))
  let (bridge, received) = try savingBridge(scratch, destination: destination)
  bridge.handle(saveMessage("s-2", source: source))
  let error = errorOf(received.reply("s-2"))
  #expect(error["kind"] as? String == "native")
  #expect((error["detail"] as? String)?.contains(destination) == true)
  #expect(FileManager.default.fileExists(atPath: destination + "/inner.txt"))
}

@MainActor
@Test func aSourceThatIsALinkIsRefused() throws {
  let scratch = try LiveScratch()
  try Data("<svg/>".utf8).write(to: URL(filePath: scratch.path("real.svg")))
  let link = scratch.path("link.svg")
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: "real.svg")
  let (bridge, received) = try savingBridge(scratch, destination: scratch.path("copy.svg"))
  bridge.handle(saveMessage("s-3", source: link))
  let error = errorOf(received.reply("s-3"))
  #expect(error["kind"] as? String == "native")
  #expect((error["detail"] as? String)?.contains(link) == true)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("copy.svg")))
}

@MainActor
@Test func aSourceThatIsAFolderIsRefused() throws {
  let scratch = try LiveScratch()
  let folder = scratch.path("Project")
  try FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: false)
  let (bridge, received) = try savingBridge(scratch, destination: scratch.path("copy"))
  bridge.handle(saveMessage("s-4", source: folder))
  let error = errorOf(received.reply("s-4"))
  #expect(error["kind"] as? String == "native")
  #expect((error["detail"] as? String)?.contains(folder) == true)
  #expect(!FileManager.default.fileExists(atPath: scratch.path("copy")))
}

@MainActor
@Test func aCopyToANewDestinationLeavesNoTemporaryFile() throws {
  let scratch = try LiveScratch()
  try Data("<svg/>".utf8).write(to: URL(filePath: scratch.path("out.svg")))
  let (bridge, received) = try savingBridge(scratch, destination: scratch.path("new.svg"))
  bridge.handle(saveMessage("s-5", source: scratch.path("out.svg")))
  #expect(bodyOf(received.reply("s-5"))["path"] as? String == scratch.path("new.svg"))
  #expect(try String(contentsOfFile: scratch.path("new.svg"), encoding: .utf8) == "<svg/>")
  let left = try FileManager.default.contentsOfDirectory(atPath: scratch.folder.path)
  #expect(left.sorted() == ["new.svg", "out.svg"])
}

// The copy's own failure paths, through `SaveCopy.FileCalls`: each injected failure leaves
// the old destination as it was and no partial file beside it.

/// `scratch` holding `out.svg` (new) and `copy.svg` (old); the copy's destination.
private func oldAndNew(_ scratch: borrowing LiveScratch) throws -> String {
  try Data("<svg/>".utf8).write(to: URL(filePath: scratch.path("out.svg")))
  let destination = scratch.path("copy.svg")
  try Data("old".utf8).write(to: URL(filePath: destination))
  return destination
}

/// Copy `out.svg` over `destination` with `calls`, returning the failure, if any.
private func copyFailure(
  _ scratch: borrowing LiveScratch, to destination: String, calls: SaveCopy.FileCalls
) -> SaveCopy.Failure? {
  do throws(SaveCopy.Failure) {
    try SaveCopy.copy(scratch.path("out.svg"), to: destination, calls: calls)
    return nil
  } catch {
    return error
  }
}

/// Whether `destination` still says "old" and nothing else sits beside it.
private func leftIntact(_ scratch: borrowing LiveScratch, _ destination: String) throws -> Bool {
  let names = try FileManager.default.contentsOfDirectory(atPath: scratch.folder.path)
  let text = try String(contentsOfFile: destination, encoding: .utf8)
  return text == "old" && names.sorted() == ["copy.svg", "out.svg"]
}

@Test func aFailedFlushOfTheCopyLeavesTheDestinationIntact() throws {
  let scratch = try LiveScratch()
  let destination = try oldAndNew(scratch)
  var calls = SaveCopy.FileCalls()
  calls.sync = { _ in
    errno = EIO
    return -1
  }
  let failure = copyFailure(scratch, to: destination, calls: calls)
  #expect(failure?.description.contains("flushed") == true)
  #expect(try leftIntact(scratch, destination))
}

@Test func aFailedRenameLeavesTheDestinationIntact() throws {
  let scratch = try LiveScratch()
  let destination = try oldAndNew(scratch)
  var calls = SaveCopy.FileCalls()
  calls.rename = { _, _ in
    errno = EACCES
    return -1
  }
  let failure = copyFailure(scratch, to: destination, calls: calls)
  #expect(failure?.description.contains(destination) == true)
  #expect(try leftIntact(scratch, destination))
}

@Test func aWriteFailingPartwayRemovesThePartialCopy() throws {
  let scratch = try LiveScratch()
  let destination = try oldAndNew(scratch)
  var calls = SaveCopy.FileCalls()
  var writes = 0
  // The first write lands one byte, so a partial file exists; the next fails.
  calls.write = { descriptor, bytes, _ in
    writes += 1
    if writes == 1 { return Darwin.write(descriptor, bytes, 1) }
    errno = ENOSPC
    return -1
  }
  let failure = copyFailure(scratch, to: destination, calls: calls)
  #expect(writes == 2)
  #expect(failure?.description.contains("could not be written") == true)
  #expect(try leftIntact(scratch, destination))
}

@Test func aCopyFlushesTheFileAndThenItsFolder() throws {
  let scratch = try LiveScratch()
  let destination = try oldAndNew(scratch)
  var calls = SaveCopy.FileCalls()
  var synced: [Bool] = []
  calls.sync = { descriptor in
    var status = stat()
    fstat(descriptor, &status)
    // Before the rename the copy is not yet at the destination; after it, the folder is.
    synced.append(status.st_mode & S_IFMT == S_IFDIR)
    return fsync(descriptor)
  }
  #expect(copyFailure(scratch, to: destination, calls: calls) == nil)
  #expect(synced == [false, true])
  #expect(try String(contentsOfFile: destination, encoding: .utf8) == "<svg/>")
}

@Test func aFailedFlushOfTheFolderIsReported() throws {
  let scratch = try LiveScratch()
  let destination = try oldAndNew(scratch)
  var calls = SaveCopy.FileCalls()
  var syncs = 0
  calls.sync = { descriptor in
    syncs += 1
    guard syncs == 2 else { return fsync(descriptor) }
    errno = EIO
    return -1
  }
  let failure = copyFailure(scratch, to: destination, calls: calls)
  // The copy is already in place; the report says it may not be on disk yet.
  #expect(failure?.description.contains("may not be on disk") == true)
  #expect(try String(contentsOfFile: destination, encoding: .utf8) == "<svg/>")
}

@Test func aCopyCreatesTheDestinationWithOwnerOnlyPermissions() throws {
  let scratch = try LiveScratch()
  let source = scratch.path("out.svg")
  try Data("<svg/>".utf8).write(to: URL(filePath: source))
  let destination = scratch.path("private.svg")
  try SaveCopy.copy(source, to: destination)
  var status = stat()
  #expect(lstat(destination, &status) == 0)
  #expect(status.st_mode & 0o777 == 0o600)
}

@Test func aCopyTruncatesLongStagingNamesAndSucceeds() throws {
  let scratch = try LiveScratch()
  let source = scratch.path("out.svg")
  try Data("<svg/>".utf8).write(to: URL(filePath: source))
  let longName = String(repeating: "a", count: 245) + ".svg"
  let staging = SaveCopy.stagingName(for: longName)
  #expect(staging.utf8.count <= 255)
  let unicodeStaging = SaveCopy.stagingName(for: String(repeating: "é", count: 150))
  #expect(unicodeStaging.utf8.count <= 255)
  let destination = scratch.path(longName)
  try SaveCopy.copy(source, to: destination)
  #expect(try String(contentsOfFile: destination, encoding: .utf8) == "<svg/>")
}
