import Foundation
import Testing

@testable import PageAppLive

// `RequestFiles.writeAll` against an injected `write`: partial writes resume, an
// interruption retries, and a write that makes no progress is an explicit I/O error rather
// than whatever errno an earlier call left behind.

/// Every byte handed to the fake write, in order.
private final class Sink {
  var bytes: [UInt8] = []
}

@Test func partialAndInterruptedWritesStillWriteEverything() {
  let sink = Sink()
  var calls = 0
  let wrote = RequestFiles.writeAll(3, Data("abcdef".utf8)) { _, pointer, _ in
    calls += 1
    if calls == 2 {
      errno = EINTR
      return -1
    }
    // One byte at a time: every write is short.
    sink.bytes.append(pointer.load(as: UInt8.self))
    return 1
  }
  #expect(wrote)
  #expect(String(bytes: sink.bytes, encoding: .utf8) == "abcdef")
}

@Test func aWriteThatMakesNoProgressIsAnIOError() {
  errno = ENOENT  // A stale errno that must not be reported.
  let wrote = RequestFiles.writeAll(3, Data("abc".utf8)) { _, _, _ in 0 }
  #expect(!wrote)
  #expect(errno == EIO)
}

// The requests folder is the app's own: a link, a file, or another user's folder in its
// place is refused before anything is written or removed there (finding M1), and stale
// removal touches only the `<UUID>.json` names the bridge itself writes.

/// The sorted names in `folder`.
private func names(_ folder: URL) throws -> [String] {
  try FileManager.default.contentsOfDirectory(atPath: folder.path).sorted()
}

@Test func aLinkedRequestsFolderIsRefusedAndItsTargetKeepsItsFiles() throws {
  let scratch = try LiveScratch()
  let target = scratch.folder.appendingPathComponent("elsewhere", isDirectory: true)
  try FileManager.default.createDirectory(at: target, withIntermediateDirectories: true)
  let stale = "\(UUID().uuidString).json"
  for name in ["keep.txt", stale] {
    try Data("x".utf8).write(to: target.appendingPathComponent(name))
  }
  try FileManager.default.createSymbolicLink(at: scratch.requests, withDestinationURL: target)
  let files = RequestFiles(folder: scratch.requests)
  #expect(throws: RequestFiles.WriteError.self) { try files.removeStale() }
  #expect(throws: RequestFiles.WriteError.self) { try files.write(Data("{}".utf8)) }
  #expect(try names(target) == ["keep.txt", stale].sorted())
  do {
    _ = try files.write(Data("{}".utf8))
  } catch {
    #expect(error.description.contains("not a folder of this user's own"))
  }
}

@Test func aFileInPlaceOfTheRequestsFolderIsRefusedAndKept() throws {
  let scratch = try LiveScratch()
  try Data("x".utf8).write(to: scratch.requests)
  let files = RequestFiles(folder: scratch.requests)
  #expect(throws: RequestFiles.WriteError.self) { try files.removeStale() }
  #expect(throws: RequestFiles.WriteError.self) { try files.write(Data("{}".utf8)) }
  #expect(try Data(contentsOf: scratch.requests) == Data("x".utf8))
}

@Test func staleRemovalTakesOnlyRequestNamesAndLeavesForeignOnes() throws {
  let scratch = try LiveScratch()
  try FileManager.default.createDirectory(
    at: scratch.requests, withIntermediateDirectories: true,
    attributes: [.posixPermissions: 0o700])
  let stale = "\(UUID().uuidString).json"
  let foreign = [
    "notes.txt", "left-over.json", "\(UUID().uuidString).json.bak", "\(UUID().uuidString)",
  ]
  for name in foreign + [stale] {
    try Data("x".utf8).write(to: scratch.requests.appendingPathComponent(name))
  }
  try RequestFiles(folder: scratch.requests).removeStale()
  #expect(try names(scratch.requests) == foreign.sorted())
}

@Test func aMissingRequestsFolderIsNoStaleFailureAndIsMadeOnWrite() throws {
  let scratch = try LiveScratch()
  let files = RequestFiles(folder: scratch.requests)
  try files.removeStale()
  #expect(!FileManager.default.fileExists(atPath: scratch.requests.path))
  let file = try files.write(Data("{}".utf8))
  #expect(file.deletingLastPathComponent().lastPathComponent == "requests")
  #expect(RequestFiles.isRequestName(file.lastPathComponent))
  files.remove(file)
  #expect(try names(scratch.requests).isEmpty)
}

@Test func requestNamesAreAUUIDAndJSON() {
  #expect(RequestFiles.isRequestName("\(UUID().uuidString).json"))
  #expect(!RequestFiles.isRequestName("left-over.json"))
  #expect(!RequestFiles.isRequestName(UUID().uuidString))
  #expect(!RequestFiles.isRequestName("\(UUID().uuidString).json.bak"))
  #expect(!RequestFiles.isRequestName(".json"))
}
