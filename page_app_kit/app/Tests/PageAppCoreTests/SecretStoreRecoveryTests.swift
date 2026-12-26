import Foundation
import Testing

@testable import PageAppCore

// Permission tightening, leaf-symlink recovery, and special-bit rejection for SecretStore.

@Test func secretStoreFixesPermissionsAndHandlesUnreadableFiles() throws {
  let home = try TempHome()
  let spec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o600)
  let badSpec = SecretSpec(id: "b", label: "B", help: "", target: "/bad", mode: 0o600)

  if case .failure(.invalidTarget) = SecretStore.fixPermissions(for: badSpec, home: home.url) {
  } else {
    Issue.record("expected invalidTarget for bad target")
  }
  let missingParent = try SecretStore.fixPermissions(for: spec, home: home.url).get()
  #expect(missingParent == SecretStatus(id: "tok", configured: false, modeOK: false))

  _ = try SecretStore.write(value: "val", for: spec, home: home.url).get()
  let filePath = home.url.appendingPathComponent(".cfg/tok.env").path
  #expect(chmod(filePath, 0o644) == 0)
  let fixed = try SecretStore.fixPermissions(for: spec, home: home.url).get()
  #expect(fixed == SecretStatus(id: "tok", configured: true, modeOK: true))
  var info = stat()
  #expect(lstat(filePath, &info) == 0)
  #expect((info.st_mode & 0o777) == 0o600)

  let strictSpec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o400)
  let fixedStrict = try SecretStore.fixPermissions(for: strictSpec, home: home.url).get()
  #expect(fixedStrict == SecretStatus(id: "tok", configured: true, modeOK: true))
  #expect(lstat(filePath, &info) == 0)
  #expect((info.st_mode & 0o777) == 0o400)

  // Unreadable (mode 0000) regular file returns ioFailure instead of silently succeeding.
  _ = try SecretStore.write(value: "val", for: spec, home: home.url).get()
  #expect(chmod(filePath, 0o000) == 0)
  defer { _ = chmod(filePath, 0o600) }
  if case .failure(.ioFailure) = SecretStore.fixPermissions(for: spec, home: home.url) {
  } else {
    Issue.record("expected ioFailure for mode 0000 file")
  }
  #expect(chmod(filePath, 0o600) == 0)
}

@Test func secretStoreFixPermissionsRefusesMissingNonRegularAndSymlinks() throws {
  let home = try TempHome()
  let spec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o600)
  _ = try SecretStore.write(value: "val", for: spec, home: home.url).get()
  _ = try SecretStore.remove(for: spec, home: home.url).get()
  let missingLeaf = try SecretStore.fixPermissions(for: spec, home: home.url).get()
  #expect(missingLeaf == SecretStatus(id: "tok", configured: false, modeOK: false))

  let dirURL = home.url.appendingPathComponent(".cfg/dir")
  try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
  let dirSpec = SecretSpec(id: "d", label: "D", help: "", target: "~/.cfg/dir", mode: 0o600)
  if case .failure(.invalidTarget) = SecretStore.fixPermissions(for: dirSpec, home: home.url) {
  } else {
    Issue.record("expected invalidTarget for directory")
  }

  let outside = try TempHome()
  let targetFile = outside.url.appendingPathComponent("real")
  try Data("keep\n".utf8).write(to: targetFile)
  let linkURL = home.url.appendingPathComponent(".cfg/link")
  try FileManager.default.createSymbolicLink(at: linkURL, withDestinationURL: targetFile)
  let linkSpec = SecretSpec(id: "l", label: "L", help: "", target: "~/.cfg/link", mode: 0o600)
  if case .failure(.symlinkRefused) = SecretStore.fixPermissions(for: linkSpec, home: home.url) {
  } else {
    Issue.record("expected symlinkRefused for symlink leaf")
  }

  let linkParent = home.url.appendingPathComponent(".lp")
  try FileManager.default.createSymbolicLink(at: linkParent, withDestinationURL: outside.url)
  let parentLinkSpec = SecretSpec(
    id: "p", label: "P", help: "", target: "~/.lp/tok", mode: 0o600)
  if case .failure(.symlinkRefused) = SecretStore.fixPermissions(
    for: parentLinkSpec, home: home.url)
  {
  } else {
    Issue.record("expected symlinkRefused for symlink parent")
  }
}

@Test func secretStoreSymlinkRecoveryRefusesInvalidParentAndRegularTargets() throws {
  let home = try TempHome()
  let parent = home.url.appendingPathComponent(".cfg")
  try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
  let spec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o600)
  let badSpec = SecretSpec(id: "b", label: "B", help: "", target: "/bad", mode: 0o600)
  let absentSpec = SecretSpec(id: "a", label: "A", help: "", target: "~/.none/tok", mode: 0o600)

  #expect(!SecretStore.isLeafSymlink(for: absentSpec, home: home.url))
  #expect(!SecretStore.isLeafSymlink(for: badSpec, home: home.url))
  #expect(
    (try SecretStore.removeSymlink(for: absentSpec, home: home.url).get())
      == SecretStatus(id: "a", configured: false, modeOK: false))
  #expect(
    (try SecretStore.removeSymlink(for: spec, home: home.url).get())
      == SecretStatus(id: "tok", configured: false, modeOK: false))
  if case .failure(.invalidTarget) = SecretStore.removeSymlink(for: badSpec, home: home.url) {
  } else {
    Issue.record("expected invalidTarget from removeSymlink")
  }
  if case .failure(.invalidValue) = SecretStore.replaceSymlink(
    value: " ", for: spec, home: home.url)
  {
  } else {
    Issue.record("expected invalidValue from replaceSymlink")
  }
  if case .failure(.invalidTarget) = SecretStore.replaceSymlink(
    value: "ok", for: badSpec, home: home.url)
  {
  } else {
    Issue.record("expected invalidTarget from replaceSymlink")
  }
  if case .failure(.invalidTarget) = SecretStore.replaceSymlink(
    value: "ok", for: absentSpec, home: home.url)
  {
  } else {
    Issue.record("expected invalidTarget when parent missing in replaceSymlink")
  }
}

@Test func secretStoreSymlinkRecoveryRefusesSymlinkedParentDirectory() throws {
  let home = try TempHome()
  let outside = try TempHome()
  let linkParent = home.url.appendingPathComponent(".lp")
  try FileManager.default.createSymbolicLink(at: linkParent, withDestinationURL: outside.url)
  let underLink = SecretSpec(id: "p", label: "P", help: "", target: "~/.lp/victim.txt", mode: 0o600)
  #expect(!SecretStore.isLeafSymlink(for: underLink, home: home.url))
  if case .failure(.symlinkRefused) = SecretStore.removeSymlink(for: underLink, home: home.url) {
  } else {
    Issue.record("expected symlinkRefused from removeSymlink for parent link")
  }
  if case .failure(.symlinkRefused) = SecretStore.replaceSymlink(
    value: "ok", for: underLink, home: home.url)
  {
  } else {
    Issue.record("expected symlinkRefused from replaceSymlink for parent link")
  }
}

@Test func secretStoreRemovesAndReplacesLeafSymlinksWithoutTouchingTarget() throws {
  let home = try TempHome()
  let outside = try TempHome()
  let victim = outside.url.appendingPathComponent("victim.txt")
  try Data("do-not-touch\n".utf8).write(to: victim)

  let parent = home.url.appendingPathComponent(".cfg")
  try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
  let leaf = parent.appendingPathComponent("tok.env")
  let spec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o600)

  // Regular file is refused by removeSymlink and replaceSymlink.
  _ = try SecretStore.write(value: "old", for: spec, home: home.url).get()
  #expect(!SecretStore.isLeafSymlink(for: spec, home: home.url))
  if case .failure(.invalidTarget) = SecretStore.removeSymlink(for: spec, home: home.url) {
  } else {
    Issue.record("expected invalidTarget removing regular file as symlink")
  }
  if case .failure(.invalidTarget) = SecretStore.replaceSymlink(
    value: "new", for: spec, home: home.url)
  {
  } else {
    Issue.record("expected invalidTarget replacing regular file as symlink")
  }
  _ = try SecretStore.remove(for: spec, home: home.url).get()

  // Leaf symlink in read-only parent directory reports ioFailure on removeSymlink.
  let lockedParent = home.url.appendingPathComponent(".locked-link-dir")
  try FileManager.default.createDirectory(at: lockedParent, withIntermediateDirectories: true)
  let lockedLink = lockedParent.appendingPathComponent("tok.env")
  try FileManager.default.createSymbolicLink(at: lockedLink, withDestinationURL: victim)
  #expect(chmod(lockedParent.path, 0o500) == 0)
  defer { _ = chmod(lockedParent.path, 0o700) }
  let lockedLinkSpec = SecretSpec(
    id: "ll", label: "LL", help: "", target: "~/.locked-link-dir/tok.env", mode: 0o600)
  if case .failure(.ioFailure) = SecretStore.removeSymlink(for: lockedLinkSpec, home: home.url) {
  } else {
    Issue.record("expected ioFailure removing symlink in read-only parent")
  }
  #expect(chmod(lockedParent.path, 0o700) == 0)

  // Leaf symlink can be removed or replaced atomically without touching its target.
  try FileManager.default.createSymbolicLink(at: leaf, withDestinationURL: victim)
  #expect(SecretStore.isLeafSymlink(for: spec, home: home.url))
  let removed = try SecretStore.removeSymlink(for: spec, home: home.url).get()
  #expect(removed == SecretStatus(id: "tok", configured: false, modeOK: false))
  #expect(try String(contentsOf: victim, encoding: .utf8) == "do-not-touch\n")

  try FileManager.default.createSymbolicLink(at: leaf, withDestinationURL: victim)
  let replaced = try SecretStore.replaceSymlink(value: "fresh", for: spec, home: home.url).get()
  #expect(replaced == SecretStatus(id: "tok", configured: true, modeOK: true))
  #expect(try String(contentsOf: victim, encoding: .utf8) == "do-not-touch\n")
  #expect(try String(contentsOf: leaf, encoding: .utf8) == "TOK=fresh\n")
  var leafStat = stat()
  #expect(lstat(leaf.path, &leafStat) == 0)
  #expect((leafStat.st_mode & S_IFMT) == S_IFREG)
  #expect((leafStat.st_mode & 0o777) == 0o600)
}

@Test func secretStoreRejectsSpecialPermissionBits() {
  let spec = SecretSpec(
    id: "tok", label: "Tok", help: "", target: "~/.cfg/tok.env", envKey: "TOK", mode: 0o600)
  #expect(SecretStore.isModeOK(0o600, for: spec))
  #expect(SecretStore.isModeOK(0o400, for: spec))
  for special in [mode_t(0o4600), 0o2600, 0o1600, 0o4400, 0o2400, 0o1400] {
    #expect(!SecretStore.isModeOK(special, for: spec))
  }
}
