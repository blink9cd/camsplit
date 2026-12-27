import Darwin
import Foundation
import MenubarKitCore
import MenubarKitViews
import Testing

// Live file-system boundary tests for NotificationsPermissionWriter and AlertNoticeReader,
// isolated inside a temporary folder removed when each test ends.

/// A temporary folder removed when the test ends.
private struct Scratch: ~Copyable {
  let root: URL

  init() throws {
    root = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-notifier-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: root)
  }
}

/// POSIX permission bits (low 9 bits) of `path`.
private func posixPermissions(of path: String) throws -> Int {
  let attrs = try FileManager.default.attributesOfItem(atPath: path)
  let raw = try #require((attrs[.posixPermissions] as? NSNumber)?.intValue)
  return raw & 0o777
}

@Suite("MenubarNotifier file boundaries")
struct MenubarNotifierSmokeTests {
  @Test("NotificationsPermissionWriter creates missing parent (0700) and file (0600)")
  func writeCreatesMissingParentWithPrivatePermissions() throws {
    let scratch = try Scratch()
    let nestedDir = scratch.root.appendingPathComponent("nested/state", isDirectory: true)
    let file = nestedDir.appendingPathComponent(NotificationsPermissionFile.fileName)

    try NotificationsPermissionWriter.write(allowed: true, to: file.path)

    #expect(try posixPermissions(of: nestedDir.path) == 0o700)
    #expect(try posixPermissions(of: file.path) == 0o600)
    let contents = try Data(contentsOf: file)
    #expect(contents == NotificationsPermissionFile.encode(allowed: true))
  }

  @Test("NotificationsPermissionWriter atomically replaces an existing permission file")
  func writeAtomicallyReplacesExistingFile() throws {
    let scratch = try Scratch()
    let file = scratch.root.appendingPathComponent(NotificationsPermissionFile.fileName)

    try NotificationsPermissionWriter.write(allowed: false, to: file.path)
    let firstAttrs = try FileManager.default.attributesOfItem(atPath: file.path)
    let firstInode = try #require((firstAttrs[.systemFileNumber] as? NSNumber)?.uint64Value)

    try NotificationsPermissionWriter.write(allowed: true, to: file.path)
    let secondAttrs = try FileManager.default.attributesOfItem(atPath: file.path)
    let secondInode = try #require((secondAttrs[.systemFileNumber] as? NSNumber)?.uint64Value)

    #expect(firstInode != secondInode)
    #expect(try posixPermissions(of: file.path) == 0o600)
    #expect(try Data(contentsOf: file) == NotificationsPermissionFile.encode(allowed: true))
    let siblings = try FileManager.default.contentsOfDirectory(atPath: scratch.root.path)
    #expect(siblings == [NotificationsPermissionFile.fileName])
  }

  @Test("AlertNoticeReader reads a valid regular user-owned file")
  func readValidFile() throws {
    let scratch = try Scratch()
    let file = scratch.root.appendingPathComponent(AlertNotice.fileName)
    let payload = Data(#"{"id":"n1","title":"kit","message":"hello"}"#.utf8)
    try payload.write(to: file)

    let read = AlertNoticeReader.read(file.path)
    #expect(read == payload)
    #expect(
      read.flatMap(AlertNotice.parse) == AlertNotice(id: "n1", title: "kit", message: "hello")
    )
  }

  @Test("AlertNoticeReader refuses symlinks")
  func readRefusesSymlink() throws {
    let scratch = try Scratch()
    let target = scratch.root.appendingPathComponent("real.json")
    let link = scratch.root.appendingPathComponent(AlertNotice.fileName)
    try Data(#"{"id":"n1","title":"kit","message":"hello"}"#.utf8).write(to: target)
    try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)

    #expect(AlertNoticeReader.read(link.path) == nil)
  }

  @Test("AlertNoticeReader refuses oversized files")
  func readRefusesOversizedFile() throws {
    let scratch = try Scratch()
    let file = scratch.root.appendingPathComponent(AlertNotice.fileName)
    let tooLarge = Data(repeating: UInt8(ascii: "x"), count: 129)
    try tooLarge.write(to: file)

    #expect(AlertNoticeReader.read(file.path, limit: 128) == nil)
    #expect(AlertNoticeReader.read(file.path, limit: 129) == tooLarge)
  }

  @Test("AlertNoticeReader refuses missing files and directories")
  func readRefusesMissingAndDirectory() throws {
    let scratch = try Scratch()
    let missing = scratch.root.appendingPathComponent("missing.json")
    #expect(AlertNoticeReader.read(missing.path) == nil)
    #expect(AlertNoticeReader.read(scratch.root.path) == nil)
  }
}
