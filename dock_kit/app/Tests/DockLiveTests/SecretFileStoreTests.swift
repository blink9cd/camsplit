import DockCore
import Foundation
import Testing

@testable import DockLive

// SecretFileStore at the real file system: private 0700 parent directories, 0600 atomic
// file writes, symlink refusal, and status detection without logging values.

private func secretSpec(_ json: String) throws -> SecretSpec {
  try JSONDecoder().decode(SecretSpec.self, from: Data(json.utf8))
}

@Test func secretFileStoreWritesPrivatelyAndPreservesExistingTomlContent() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let spec = try secretSpec(
    """
    {"id":"tok","label":"Provider Token","target":"~/.config/example/config.toml",
     "format":"toml_key","section":"provider","key":"token"}
    """)
  #expect(!SecretFileStore.isConfigured(spec, home: home))

  try SecretFileStore.save(spec, value: "alpha-123", home: home)
  #expect(SecretFileStore.isConfigured(spec, home: home))

  let configDir = scratch.path("home/.config")
  let dir = scratch.path("home/.config/example")
  let file = scratch.path("home/.config/example/config.toml")
  let configDirMode =
    try FileManager.default.attributesOfItem(atPath: configDir)[.posixPermissions] as? Int
  let dirMode = try FileManager.default.attributesOfItem(atPath: dir)[.posixPermissions] as? Int
  let fileMode = try FileManager.default.attributesOfItem(atPath: file)[.posixPermissions] as? Int
  #expect(configDirMode == 0o700)
  #expect(dirMode == 0o700)
  #expect(fileMode == 0o600)

  let contents = try String(contentsOfFile: file, encoding: .utf8)
  #expect(contents == "[provider]\ntoken = \"alpha-123\"\n")

  try SecretFileStore.clear(spec, home: home)
  #expect(!SecretFileStore.isConfigured(spec, home: home))
}

@Test func secretFileStoreRefusesSymlinkTarget() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  try FileManager.default.createDirectory(
    atPath: scratch.path("home/.config"), withIntermediateDirectories: true)
  try scratch.write("outside", to: "real.env")
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("home/.config/.env"), withDestinationPath: scratch.path("real.env"))

  let spec = try secretSpec(
    #"{"id":"k","label":"Key","target":"~/.config/.env","format":"env","env_key":"K"}"#)
  #expect(!SecretFileStore.isConfigured(spec, home: home))
  #expect(throws: Error.self) {
    try SecretFileStore.save(spec, value: "val", home: home)
  }
}

@Test func rawSecretClearRemovesTheFile() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let spec = try secretSpec(
    #"{"id":"r","label":"Raw","target":"~/.config/raw-token","format":"raw"}"#)
  try SecretFileStore.save(spec, value: "raw-val", home: home)
  let file = scratch.path("home/.config/raw-token")
  #expect(FileManager.default.fileExists(atPath: file))
  try SecretFileStore.clear(spec, home: home)
  #expect(!FileManager.default.fileExists(atPath: file))
  #expect(!SecretFileStore.isConfigured(spec, home: home))
}

@Test func secretFileStoreRefusesSymlinkedIntermediateParentDirectory() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let outside = scratch.path("outside")
  try FileManager.default.createDirectory(atPath: home, withIntermediateDirectories: true)
  try FileManager.default.createDirectory(atPath: outside, withIntermediateDirectories: true)
  try FileManager.default.createSymbolicLink(
    atPath: scratch.path("home/.config"), withDestinationPath: outside)

  let spec = try secretSpec(
    #"{"id":"k","label":"Key","target":"~/.config/sub/.env","format":"env","env_key":"K"}"#)
  #expect(!SecretFileStore.isConfigured(spec, home: home))
  #expect(throws: Error.self) {
    try SecretFileStore.save(spec, value: "val", home: home)
  }
  #expect(!FileManager.default.fileExists(atPath: scratch.path("outside/sub/.env")))
}

@Test func secretFileStoreRefusesOversizedExistingFileWithoutTruncating() throws {
  let scratch = try LiveScratch()
  let home = scratch.path("home")
  let dir = scratch.path("home/.config/example")
  let file = scratch.path("home/.config/example/config.toml")
  try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
  let big = String(repeating: "# filler\n", count: 8000)
  try big.write(toFile: file, atomically: true, encoding: .utf8)
  let originalSize = try FileManager.default.attributesOfItem(atPath: file)[.size] as? Int
  #expect((originalSize ?? 0) > SecretCodec.maxBytes)

  let spec = try secretSpec(
    """
    {"id":"tok","label":"Provider Token","target":"~/.config/example/config.toml",
     "format":"toml_key","section":"provider","key":"token"}
    """)
  #expect(throws: SecretWriteError.tooLarge) {
    try SecretFileStore.save(spec, value: "alpha-123", home: home)
  }
  #expect(throws: SecretWriteError.tooLarge) {
    try SecretFileStore.clear(spec, home: home)
  }
  let afterSize = try FileManager.default.attributesOfItem(atPath: file)[.size] as? Int
  #expect(afterSize == originalSize)
}
