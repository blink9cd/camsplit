import Foundation
import Testing

@testable import DockCore

// Manifest-declared secrets: target path safety, status detection, and atomic content
// rendering for raw, env, and toml_key formats.

private func decodeSecret(_ json: String) throws -> SecretSpec {
  try JSONDecoder().decode(SecretSpec.self, from: Data(json.utf8))
}

private func utf8Text(_ data: Data) throws -> String {
  try #require(String(bytes: data, encoding: .utf8))
}

@Test func appSettingsDecodesSecretsAndDefaultsToEmptyWhenAbsent() throws {
  let plain = try settingsFixture()
  #expect(plain.secrets.isEmpty)

  let withSecrets = """
    {
      "name": "example-tool",
      "display_name": "Example Tool",
      "scheme": "example-tool-dock",
      "interpreter": "/opt/example/bin/python3",
      "entry": "/opt/example/tool/example_entry.py",
      "accepts": {"folders": true, "extensions": []},
      "secrets": [
        {
          "id": "api_token",
          "label": "API Token",
          "help": "Paste token here.",
          "target": "~/.config/example-tool/config.toml",
          "format": "toml_key",
          "section": "provider",
          "key": "token"
        }
      ]
    }
    """
  let decoded = try JSONDecoder().decode(AppSettings.self, from: Data(withSecrets.utf8))
  #expect(decoded.secrets.count == 1)
  #expect(decoded.secrets[0].id == "api_token")
  #expect(decoded.secrets[0].format == .tomlKey)
  #expect(decoded.secrets[0].section == "provider")
  #expect(decoded.secrets[0].key == "token")
}

@Test func secretTargetResolvesHomeRelativePathsAndRefusesTraversal() {
  #expect(
    SecretTarget.resolve("~/.config/example/config.toml", home: "/opt/home")
      == "/opt/home/.config/example/config.toml")
  #expect(
    SecretTarget.resolve("~/.env", home: "/opt/home/")
      == "/opt/home/.env")
  #expect(SecretTarget.resolve("~/.env", home: "/") == "/.env")

  let badTargets = [
    "",
    "/etc/passwd",
    "relative/file",
    "~/",
    "~/../.ssh/id_rsa",
    "~/.config/../../etc/hosts",
    "~/.config/./token",
    "~/.config//token",
    "~/.config/token/",
    "~/.config/bad space",
    "~/.config/nul\0byte",
    "~/" + String(repeating: "a", count: 257),
  ]
  for bad in badTargets {
    #expect(SecretTarget.resolve(bad, home: "/opt/home") == nil)
  }
  #expect(SecretTarget.resolve("~/.env", home: "relative") == nil)
  #expect(SecretTarget.resolve("~/.env", home: "") == nil)
  #expect(SecretTarget.resolve("~/.env", home: "/opt/bad\0home") == nil)
}

@Test func secretValidationRefusesEmptyOrMultilineValues() {
  #expect(SecretCodec.validateValue("valid-secret-123") == nil)
  #expect(SecretCodec.validateValue("   ") != nil)
  #expect(SecretCodec.validateValue("line1\nline2") != nil)
  #expect(SecretCodec.validateValue("line1\rline2") != nil)
  // Swift treats "\r\n" as a single grapheme cluster; scalar-level checks must catch it.
  #expect(SecretCodec.validateValue("line1\r\nline2") != nil)
  #expect(SecretCodec.validateValue("has\0nul") != nil)
  #expect(SecretCodec.validateValue("has\tcontrol") != nil)
  #expect(SecretCodec.validateValue("has\u{007F}del") != nil)
  #expect(SecretCodec.validateValue("has\u{0085}nel") != nil)
  #expect(SecretCodec.validateValue("has\u{2028}ls") != nil)
  #expect(SecretCodec.validateValue("has\u{2029}ps") != nil)
}

@Test func rawSecretStatusUpdateAndRemoval() throws {
  let spec = try decodeSecret(
    #"{"id":"tok","label":"Token","target":"~/.config/t/tok","format":"raw"}"#)
  #expect(!SecretCodec.isConfigured(spec, fileData: nil))
  #expect(!SecretCodec.isConfigured(spec, fileData: Data("  \n".utf8)))
  #expect(!SecretCodec.isConfigured(spec, fileData: Data([0xFF, 0xFE])))
  #expect(
    !SecretCodec.isConfigured(
      spec, fileData: Data(repeating: 65, count: SecretCodec.maxBytes + 1)))

  let rendered = try SecretCodec.renderUpdate(spec, existing: nil, value: "s3cr3t").get()
  #expect(try utf8Text(rendered) == "s3cr3t\n")
  #expect(SecretCodec.isConfigured(spec, fileData: rendered))

  let removed = try SecretCodec.renderRemoval(spec, existing: rendered).get()
  #expect(removed == nil)
}

@Test func envSecretPreservesOtherLinesAndEscapesQuotes() throws {
  let spec = try decodeSecret(
    #"{"id":"k","label":"Key","target":"~/.config/t/.env","format":"env","env_key":"SAMPLE_VAR"}"#)
  let initial = Data("# comment\nSAMPLE_VAR_EXTRA=1\nOTHER=1\nexport SAMPLE_VAR=\"old\"\n".utf8)
  #expect(SecretCodec.isConfigured(spec, fileData: initial))
  #expect(SecretCodec.isConfigured(spec, fileData: Data("SAMPLE_VAR='single'\n".utf8)))
  #expect(SecretCodec.isConfigured(spec, fileData: Data("SAMPLE_VAR=bare\n".utf8)))
  #expect(!SecretCodec.isConfigured(spec, fileData: Data("SAMPLE_VAR=\"\"\n".utf8)))
  #expect(!SecretCodec.isConfigured(spec, fileData: Data("# SAMPLE_VAR=ignored\n".utf8)))

  let updated = try SecretCodec.renderUpdate(
    spec, existing: initial, value: #"val"with\slash"#
  ).get()
  #expect(
    try utf8Text(updated)
      == "# comment\nSAMPLE_VAR_EXTRA=1\nOTHER=1\nSAMPLE_VAR=\"val\\\"with\\\\slash\"\n")
  #expect(SecretCodec.isConfigured(spec, fileData: updated))

  let appended = try SecretCodec.renderUpdate(
    spec, existing: Data("OTHER=1".utf8), value: "fresh"
  ).get()
  #expect(try utf8Text(appended) == "OTHER=1\nSAMPLE_VAR=\"fresh\"\n")

  let removed = try SecretCodec.renderRemoval(spec, existing: updated).get()
  #expect(try utf8Text(try #require(removed)) == "# comment\nSAMPLE_VAR_EXTRA=1\nOTHER=1\n")

  let clearedOnly = try SecretCodec.renderRemoval(spec, existing: Data("SAMPLE_VAR=1\n".utf8)).get()
  #expect(try utf8Text(try #require(clearedOnly)).isEmpty)

  // Duplicate lines for the same env_key are deduplicated, and CRLF input is normalized.
  let dupCRLF = Data("OTHER=1\r\nSAMPLE_VAR=\"first\"\r\nSAMPLE_VAR=\"second\"\r\n".utf8)
  let deduped = try SecretCodec.renderUpdate(spec, existing: dupCRLF, value: "only").get()
  #expect(try utf8Text(deduped) == "OTHER=1\nSAMPLE_VAR=\"only\"\n")
}

@Test func tomlSecretUpdatesSectionsAndPreservesComments() throws {
  let sectioned = try decodeSecret(
    """
    {"id":"m","label":"Provider","target":"~/.config/t/config.toml",
     "format":"toml_key","section":"provider.api","key":"token"}
    """)
  let initial = Data(
    """
    # top comment
    [other]
    token = "not-this-one"

    [provider.api]
    token_extra = "keep"
    token = "old"
    timeout = 30
    """.utf8)
  #expect(SecretCodec.isConfigured(sectioned, fileData: initial))
  #expect(
    !SecretCodec.isConfigured(
      sectioned, fileData: Data("[other]\ntoken = \"wrong\"\n".utf8)))
  #expect(
    !SecretCodec.isConfigured(
      sectioned, fileData: Data("[provider.api]\ntoken = \"\"\n".utf8)))

  let updated = try SecretCodec.renderUpdate(
    sectioned, existing: initial, value: #"new"tok"#
  ).get()
  let updatedText = try utf8Text(updated)
  #expect(updatedText.contains("token = \"not-this-one\""))
  #expect(updatedText.contains("token = \"new\\\"tok\""))
  #expect(updatedText.contains("timeout = 30"))

  let withoutKey = Data("[provider.api]\ntimeout = 30\n[later]\nx = 1\n".utf8)
  let inserted = try SecretCodec.renderUpdate(
    sectioned, existing: withoutKey, value: "abc"
  ).get()
  #expect(
    try utf8Text(inserted)
      == "[provider.api]\ntimeout = 30\ntoken = \"abc\"\n[later]\nx = 1\n")

  let atEOF = try SecretCodec.renderUpdate(
    sectioned, existing: Data("[provider.api]\ntimeout = 30\n".utf8), value: "abc"
  ).get()
  #expect(try utf8Text(atEOF) == "[provider.api]\ntimeout = 30\ntoken = \"abc\"\n")
}

@Test func tomlSecretHandlesNewSectionTopLevelAndRemoval() throws {
  let sectioned = try decodeSecret(
    """
    {"id":"m","label":"Provider","target":"~/.config/t/config.toml",
     "format":"toml_key","section":"provider.api","key":"token"}
    """)
  let newSection = try SecretCodec.renderUpdate(
    sectioned, existing: Data("[other]\nx = 1\n".utf8), value: "abc"
  ).get()
  #expect(try utf8Text(newSection) == "[other]\nx = 1\n\n[provider.api]\ntoken = \"abc\"\n")

  let fresh = try SecretCodec.renderUpdate(sectioned, existing: nil, value: "abc").get()
  #expect(try utf8Text(fresh) == "[provider.api]\ntoken = \"abc\"\n")

  let removed = try SecretCodec.renderRemoval(sectioned, existing: newSection).get()
  #expect(try utf8Text(try #require(removed)) == "[other]\nx = 1\n\n[provider.api]\n")

  let topSpec = try decodeSecret(
    #"{"id":"top","label":"Top","target":"~/.config/t/top.toml","format":"toml_key","key":"k"}"#)
  let topExisting = Data("[sub]\nk = \"sub\"\n".utf8)
  #expect(!SecretCodec.isConfigured(topSpec, fileData: topExisting))
  let topInserted = try SecretCodec.renderUpdate(
    topSpec, existing: topExisting, value: "root"
  ).get()
  #expect(try utf8Text(topInserted) == "k = \"root\"\n[sub]\nk = \"sub\"\n")
  #expect(SecretCodec.isConfigured(topSpec, fileData: topInserted))

  let topFresh = try SecretCodec.renderUpdate(topSpec, existing: nil, value: "root").get()
  #expect(try utf8Text(topFresh) == "k = \"root\"\n")

  // [[array_of_tables]] resets currentSection so keys inside it are not misattributed.
  let arrayOfTables = Data("[provider.api]\ntimeout = 5\n[[items]]\ntoken = \"wrong\"\n".utf8)
  #expect(!SecretCodec.isConfigured(sectioned, fileData: arrayOfTables))
  let insertedBeforeArray = try SecretCodec.renderUpdate(
    sectioned, existing: arrayOfTables, value: "real"
  ).get()
  #expect(
    try utf8Text(insertedBeforeArray)
      == "[provider.api]\ntimeout = 5\ntoken = \"real\"\n[[items]]\ntoken = \"wrong\"\n")
  let removedFromArray = try SecretCodec.renderRemoval(
    sectioned, existing: arrayOfTables
  ).get()
  #expect(
    try utf8Text(try #require(removedFromArray))
      == "[provider.api]\ntimeout = 5\n[[items]]\ntoken = \"wrong\"\n")
}

@Test func secretCodecErrorsNeverLeakSecretValue() throws {
  let badEnv = try decodeSecret(
    #"{"id":"k","label":"Key","target":"~/.env","format":"env"}"#)
  let badToml = try decodeSecret(
    #"{"id":"t","label":"T","target":"~/.toml","format":"toml_key"}"#)
  let secretValue = "SUPER_PRIVATE_DO_NOT_LEAK"

  #expect(!SecretCodec.isConfigured(badEnv, fileData: Data("K=1\n".utf8)))
  #expect(!SecretCodec.isConfigured(badToml, fileData: Data("k = \"1\"\n".utf8)))
  #expect(
    SecretCodec.renderUpdate(badEnv, existing: nil, value: secretValue) == .failure(.invalidSpec))
  #expect(
    SecretCodec.renderUpdate(badToml, existing: nil, value: secretValue) == .failure(.invalidSpec))
  #expect(SecretCodec.renderRemoval(badEnv, existing: nil) == .failure(.invalidSpec))
  #expect(SecretCodec.renderRemoval(badToml, existing: nil) == .failure(.invalidSpec))

  let allErrors: [SecretWriteError] = [
    .invalidValue("Enter a value to save."),
    .invalidSpec,
    .unreadable,
    .tooLarge,
  ]
  for err in allErrors {
    #expect(!err.description.isEmpty)
    #expect(!err.description.contains(secretValue))
  }

  let raw = try decodeSecret(
    #"{"id":"r","label":"Raw","target":"~/.tok","format":"raw"}"#)
  let badUtf8 = Data([0xFF, 0xFE])
  #expect(
    SecretCodec.renderUpdate(raw, existing: badUtf8, value: secretValue) == .failure(.unreadable))
  #expect(SecretCodec.renderRemoval(raw, existing: badUtf8) == .failure(.unreadable))
  let tooBig = Data(repeating: 65, count: SecretCodec.maxBytes + 1)
  #expect(
    SecretCodec.renderUpdate(raw, existing: tooBig, value: secretValue) == .failure(.tooLarge))
  let hugeValue = String(repeating: "x", count: SecretCodec.maxBytes)
  #expect(SecretCodec.renderUpdate(raw, existing: nil, value: hugeValue) == .failure(.tooLarge))
  #expect(
    SecretCodec.renderUpdate(raw, existing: nil, value: "bad\nvalue")
      == .failure(.invalidValue("Secret cannot contain line breaks or control characters.")))
}
