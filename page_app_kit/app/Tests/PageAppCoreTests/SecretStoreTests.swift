import Foundation
import Testing

@testable import PageAppCore

// SecretStore's pinned-FD safe ~/ resolution, atomic 0600 write, fstatat-only status,
// removal, partial-write/EINTR loop, and error handling.

/// Temporary home directory for SecretStore tests, removed on deinit.
struct TempHome: ~Copyable {
  let url: URL

  init() throws {
    url = FileManager.default.temporaryDirectory
      .appendingPathComponent("page-app-secret-test-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: url)
  }
}

@Test func secretStoreWritesAtomicallyChecksStatusAndRemoves() throws {
  let home = try TempHome()
  let spec = SecretSpec(
    id: "tmdb-token",
    label: "TMDB",
    help: "",
    target: "~/.config/example/tmdb.env",
    envKey: "EXAMPLE_TMDB_TOKEN",
    mode: 0o600)

  // Missing initially.
  let before = try SecretStore.status(for: spec, home: home.url).get()
  #expect(before == SecretStatus(id: "tmdb-token", configured: false, modeOK: false))

  // Write creates parent dirs at 0700 and file at 0600 with KEY=VALUE\n.
  let written = try SecretStore.write(value: "  s3cr3t-value \n", for: spec, home: home.url).get()
  #expect(written == SecretStatus(id: "tmdb-token", configured: true, modeOK: true))

  let parentPath = home.url.appendingPathComponent(".config/example").path
  let filePath = home.url.appendingPathComponent(".config/example/tmdb.env").path
  var parentStat = stat()
  #expect(lstat(parentPath, &parentStat) == 0)
  #expect((parentStat.st_mode & 0o777) == 0o700)
  var fileStat = stat()
  #expect(lstat(filePath, &fileStat) == 0)
  #expect((fileStat.st_mode & 0o777) == 0o600)
  let content = try String(contentsOfFile: filePath, encoding: .utf8)
  #expect(content == "EXAMPLE_TMDB_TOKEN=s3cr3t-value\n")

  // Loose permissions report configured: true, modeOK: false.
  #expect(chmod(filePath, 0o644) == 0)
  let loose = try SecretStore.status(for: spec, home: home.url).get()
  #expect(loose == SecretStatus(id: "tmdb-token", configured: true, modeOK: false))

  // User read-only 0400 is accepted alongside 0600.
  #expect(chmod(filePath, 0o400) == 0)
  let readOnly = try SecretStore.status(for: spec, home: home.url).get()
  #expect(readOnly == SecretStatus(id: "tmdb-token", configured: true, modeOK: true))

  // A spec declaring 0400 accepts 0400 and rejects 0600.
  let strictSpec = SecretSpec(
    id: "strict", label: "Strict", help: "", target: "~/.config/example/tmdb.env", mode: 0o400)
  #expect(try SecretStore.status(for: strictSpec, home: home.url).get().modeOK)
  #expect(chmod(filePath, 0o600) == 0)
  #expect(!(try SecretStore.status(for: strictSpec, home: home.url).get().modeOK))

  // Overwrite restores 0600 atomically.
  let updated = try SecretStore.write(value: "updated-token", for: spec, home: home.url).get()
  #expect(updated == SecretStatus(id: "tmdb-token", configured: true, modeOK: true))
  let updatedContent = try String(contentsOfFile: filePath, encoding: .utf8)
  #expect(updatedContent == "EXAMPLE_TMDB_TOKEN=updated-token\n")

  // Remove deletes file and reports unconfigured; status with existing parent sees missing leaf.
  let removed = try SecretStore.remove(for: spec, home: home.url).get()
  #expect(removed == SecretStatus(id: "tmdb-token", configured: false, modeOK: false))
  #expect(!FileManager.default.fileExists(atPath: filePath))
  let afterRemove = try SecretStore.status(for: spec, home: home.url).get()
  #expect(afterRemove == SecretStatus(id: "tmdb-token", configured: false, modeOK: false))

  // Removing again when already absent succeeds cleanly.
  let removedAgain = try SecretStore.remove(for: spec, home: home.url).get()
  #expect(removedAgain == SecretStatus(id: "tmdb-token", configured: false, modeOK: false))
}

@Test func secretStoreWritesRawSingleLineTokenWhenEnvKeyOmitted() throws {
  let home = try TempHome()
  let spec = SecretSpec(
    id: "raw", label: "Raw", help: "", target: "~/.raw-token", envKey: nil, mode: 0o600)
  let status = try SecretStore.write(value: "plain-token", for: spec, home: home.url).get()
  #expect(status == SecretStatus(id: "raw", configured: true, modeOK: true))
  let filePath = home.url.appendingPathComponent(".raw-token").path
  #expect(try String(contentsOfFile: filePath, encoding: .utf8) == "plain-token\n")
}

@Test func secretStoreRefusesSymlinksAndTraversal() throws {
  let home = try TempHome()

  for badTarget in ["/etc/passwd", "~/", "~/../escape", "~/.a/../b", "~/.a/./b", "~/.a\\b"] {
    let spec = SecretSpec(
      id: "x", label: "X", help: "", target: badTarget, envKey: nil, mode: 0o600)
    if case .failure(.invalidTarget) = SecretStore.status(for: spec, home: home.url) {
      // expected
    } else {
      Issue.record("expected invalidTarget for \(badTarget)")
    }
  }

  let realOutside = try TempHome()
  let linkParent = home.url.appendingPathComponent(".config")
  try FileManager.default.createSymbolicLink(at: linkParent, withDestinationURL: realOutside.url)
  let underLink = SecretSpec(
    id: "x", label: "X", help: "", target: "~/.config/app/tok", envKey: nil, mode: 0o600)
  if case .failure(.symlinkRefused) = SecretStore.status(for: underLink, home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused for symlinked parent")
  }
  if case .failure(.symlinkRefused) = SecretStore.write(
    value: "tok", for: underLink, home: home.url)
  {
    // expected
  } else {
    Issue.record("expected symlinkRefused on write under symlinked parent")
  }
  if case .failure(.symlinkRefused) = SecretStore.remove(for: underLink, home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused on remove under symlinked parent")
  }

  let directLink = home.url.appendingPathComponent(".direct-link")
  try FileManager.default.createSymbolicLink(
    at: directLink, withDestinationURL: realOutside.url.appendingPathComponent("x"))
  let directSpec = SecretSpec(
    id: "d", label: "D", help: "", target: "~/.direct-link", envKey: nil, mode: 0o600)
  if case .failure(.symlinkRefused) = SecretStore.status(for: directSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused for symlink target")
  }
  if case .failure(.symlinkRefused) = SecretStore.remove(for: directSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused on remove of symlink target")
  }
}

@Test func secretStoreRefusesDirectoryTargetsAndBadValues() throws {
  let home = try TempHome()
  let dirAtTarget = home.url.appendingPathComponent(".as-dir")
  try FileManager.default.createDirectory(at: dirAtTarget, withIntermediateDirectories: true)
  let dirSpec = SecretSpec(
    id: "dir", label: "Dir", help: "", target: "~/.as-dir", envKey: nil, mode: 0o600)
  if case .failure(.invalidTarget) = SecretStore.status(for: dirSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget for directory target")
  }
  if case .failure(.invalidTarget) = SecretStore.remove(for: dirSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget on remove of directory target")
  }

  let goodSpec = SecretSpec(
    id: "g", label: "G", help: "", target: "~/.good-secret", envKey: nil, mode: 0o600)
  for badValue in ["", "   \n ", "line1\nline2", "has\0nul"] {
    if case .failure(.invalidValue) = SecretStore.write(
      value: badValue, for: goodSpec, home: home.url)
    {
      // expected
    } else {
      Issue.record("expected invalidValue for \(badValue.debugDescription)")
    }
  }
}

@Test func secretStoreReportsIOFailuresAndErrorDescriptions() throws {
  let home = try TempHome()
  let lockedDir = home.url.appendingPathComponent(".locked")
  try FileManager.default.createDirectory(at: lockedDir, withIntermediateDirectories: true)
  let existingFile = lockedDir.appendingPathComponent("tok")
  try Data("x\n".utf8).write(to: existingFile)
  #expect(chmod(lockedDir.path, 0o500) == 0)
  defer { _ = chmod(lockedDir.path, 0o700) }

  let mkdirSpec = SecretSpec(
    id: "mk", label: "MK", help: "", target: "~/.locked/sub/tok", envKey: nil, mode: 0o600)
  if case .failure(let err) = SecretStore.write(value: "val", for: mkdirSpec, home: home.url) {
    #expect(!err.description.isEmpty)
  } else {
    Issue.record("expected ioFailure when parent mkdir fails")
  }

  let openSpec = SecretSpec(
    id: "op", label: "OP", help: "", target: "~/.locked/newtok", envKey: nil, mode: 0o600)
  if case .failure(let err) = SecretStore.write(value: "val", for: openSpec, home: home.url) {
    #expect(!err.description.isEmpty)
  } else {
    Issue.record("expected ioFailure when temp file open fails")
  }

  let unlinkSpec = SecretSpec(
    id: "ul", label: "UL", help: "", target: "~/.locked/tok", envKey: nil, mode: 0o600)
  if case .failure(let err) = SecretStore.remove(for: unlinkSpec, home: home.url) {
    #expect(!err.description.isEmpty)
  } else {
    Issue.record("expected ioFailure when unlink fails")
  }

  let dirTarget = home.url.appendingPathComponent(".dir-target")
  try FileManager.default.createDirectory(at: dirTarget, withIntermediateDirectories: true)
  let renameSpec = SecretSpec(
    id: "rn", label: "RN", help: "", target: "~/.dir-target", envKey: nil, mode: 0o600)
  if case .failure(let err) = SecretStore.write(value: "val", for: renameSpec, home: home.url) {
    #expect(!err.description.isEmpty)
  } else {
    Issue.record("expected ioFailure when rename onto directory fails")
  }
}

@Test func secretStorePinnedDirectoryWalkCoversEdgeCases() throws {
  let home = try TempHome()
  let missingHome = home.url.appendingPathComponent("does-not-exist")
  let spec = SecretSpec(
    id: "t", label: "T", help: "", target: "~/.sub/tok", envKey: nil, mode: 0o600)
  let badSpec = SecretSpec(
    id: "b", label: "B", help: "", target: "/bad", envKey: nil, mode: 0o600)

  #expect((try? SecretStore.resolveTarget("~/.sub/tok", home: home.url).get()) != nil)
  if case .failure(.invalidTarget) = SecretStore.resolveTarget("/bad", home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget from resolveTarget")
  }
  if case .failure(.invalidTarget) = SecretStore.status(for: spec, home: missingHome) {
    // expected
  } else {
    Issue.record("expected invalidTarget for missing home in status")
  }
  if case .failure(.invalidTarget) = SecretStore.write(value: "v", for: spec, home: missingHome) {
    // expected
  } else {
    Issue.record("expected invalidTarget for missing home in write")
  }
  if case .failure(.invalidTarget) = SecretStore.write(value: "v", for: badSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget for bad target in write")
  }
  if case .failure(.invalidTarget) = SecretStore.remove(for: badSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget for bad target in remove")
  }

  let missingParent = try SecretStore.remove(for: spec, home: home.url).get()
  #expect(missingParent == SecretStatus(id: "t", configured: false, modeOK: false))

  try Data("x".utf8).write(to: home.url.appendingPathComponent(".file-parent"))
  let underFile = SecretSpec(
    id: "f", label: "F", help: "", target: "~/.file-parent/tok", envKey: nil, mode: 0o600)
  if case .failure(.invalidTarget) = SecretStore.status(for: underFile, home: home.url) {
    // expected
  } else {
    Issue.record("expected invalidTarget when parent is a regular file")
  }

  let linkLeaf = home.url.appendingPathComponent(".leaf-link")
  try FileManager.default.createSymbolicLink(
    at: linkLeaf, withDestinationURL: home.url.appendingPathComponent("other"))
  let linkSpec = SecretSpec(
    id: "l", label: "L", help: "", target: "~/.leaf-link", envKey: nil, mode: 0o600)
  if case .failure(.symlinkRefused) = SecretStore.resolveTarget("~/.leaf-link", home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused from resolveTarget")
  }
  if case .failure(.symlinkRefused) = SecretStore.write(value: "v", for: linkSpec, home: home.url) {
    // expected
  } else {
    Issue.record("expected symlinkRefused on write to symlink leaf")
  }
}

@Test func secretStoreWriteAllHandlesPartialWritesEINTRAndErrors() {
  #expect(SecretStore.writeAll(-1, Data()) { _, _, _ in -1 })

  var collected = Data()
  var calls = 0
  let payload = Data("KEY=VALUE\n".utf8)
  let wroteAll = SecretStore.writeAll(-1, payload) { _, ptr, count in
    calls += 1
    if calls == 2 {
      errno = EINTR
      return -1
    }
    let chunk = min(3, count)
    collected.append(ptr.assumingMemoryBound(to: UInt8.self), count: chunk)
    return chunk
  }
  #expect(wroteAll)
  #expect(collected == payload)

  #expect(!SecretStore.writeAll(-1, payload) { _, _, _ in 0 })
  #expect(errno == EIO)

  #expect(
    !SecretStore.writeAll(-1, payload) { _, _, _ in
      errno = ENOSPC
      return -1
    })
}
