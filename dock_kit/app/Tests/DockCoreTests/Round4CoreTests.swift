import Foundation
import Testing

@testable import DockCore

// Round 4 DockCore regressions: inline comments, multiline TOML scanning, header validation,
// TOML deduplication, URL password refusal, doubled braces in TrackReasons, and duplicate
// top-level schema keys in ToolSettingsFile.

@Test func envAndTomlPresenceStripUnquotedInlineComments() {
  let envSpec = SecretSpec(
    id: "tok", label: "Tok", help: nil, target: "~/.cfg/env", format: .env,
    envKey: "API_TOKEN", section: nil, key: nil)
  #expect(!SecretCodec.isConfigured(envSpec, fileData: Data("API_TOKEN= # empty\n".utf8)))
  #expect(!SecretCodec.isConfigured(envSpec, fileData: Data("API_TOKEN=\"\" # empty\n".utf8)))
  #expect(
    SecretCodec.isConfigured(envSpec, fileData: Data("API_TOKEN=\"a#b\" # comment\n".utf8)))
  #expect(SecretCodec.isConfigured(envSpec, fileData: Data("API_TOKEN=\"a\\\"#b\"\n".utf8)))
  #expect(SecretCodec.isConfigured(envSpec, fileData: Data("API_TOKEN='x#y' # comment\n".utf8)))

  let tomlSpec = SecretSpec(
    id: "tt", label: "TT", help: nil, target: "~/.cfg/a.toml", format: .tomlKey,
    envKey: nil, section: "api", key: "token")
  let emptyWithComment = "[api]\ntoken = \"\" # placeholder\n"
  #expect(!SecretCodec.isConfigured(tomlSpec, fileData: Data(emptyWithComment.utf8)))
  let realWithHash = "[api]\ntoken = \"val#1\" # ok\n"
  #expect(SecretCodec.isConfigured(tomlSpec, fileData: Data(realWithHash.utf8)))
}

@Test func tomlScannerIgnoresHeadersInsideMultilineStringsAndArrays() {
  let doc = """
    [other]
    escaped_single = "a\\\\\\"b" # comment after double-quoted string
    literal_single = 'single quoted'
    desc = \"\"\"
    escaped \\" quote and \\\\ slash
    [api]
    token = "fake"
    \"\"\"
    lit = '''
    [[items]]
    '''
    arr = [
    [api]
    ]
    [api] # trailing comment allowed
    token = "real"
    enabled = true
    """
  let spec = SecretSpec(
    id: "t", label: "T", help: nil, target: "~/.cfg/a.toml", format: .tomlKey,
    envKey: nil, section: "api", key: "token")
  #expect(SecretCodec.isConfigured(spec, fileData: Data(doc.utf8)))

  // Updating a boolean in a document with multiline strings/arrays preserves continuations.
  let updated = SecretCodec.updateTomlBool(doc, section: "api", key: "enabled", value: false)
  #expect(!SecretCodec.tomlBoolValue(updated, section: "api", key: "enabled", defaultValue: true))
  #expect(updated.contains("token = \"fake\""))

  // Non-comment trailing garbage and empty table names are not valid headers.
  #expect(SecretCodec.tomlHeader("[api] garbage") == nil)
  #expect(SecretCodec.tomlHeader("[[items]] garbage") == nil)
  #expect(SecretCodec.tomlHeader("[ ]") == nil)
  #expect(SecretCodec.tomlHeader("[[]]") == nil)
  #expect(SecretCodec.tomlHeader("[[ ]]") == nil)
  #expect(SecretCodec.tomlHeader("[api] # ok") != nil)
  #expect(SecretCodec.tomlHeader("[[items]] # ok") != nil)
}

@Test func updateTomlEntryDeduplicatesMatchingAssignments() {
  let doc = """
    [api]
    enabled = true
    other = 1
    enabled = false
    """
  let updated = SecretCodec.updateTomlBool(doc, section: "api", key: "enabled", value: false)
  let lines = SecretCodec.splitLines(updated)
  #expect(lines.filter { $0.hasPrefix("enabled =") } == ["enabled = false"])
  #expect(lines.contains("other = 1"))
}

@Test func incomingURLRefusesPasswordComponent() throws {
  let id = "00000001765180000000-3fa2c91e"
  let withPassword = try #require(URL(string: "example-tool-dock://:secret@finished/\(id)"))
  #expect(IncomingURL.finishedJob(withPassword, scheme: "example-tool-dock") == nil)
  let withUserPass = try #require(URL(string: "example-tool-dock://u:p@show/\(id)"))
  #expect(IncomingURL.shownJob(withUserPass, scheme: "example-tool-dock") == nil)
}

@Test func trackReasonsFillUnescapesDoubledBracesInSinglePass() {
  let obj = JSONValue.object(["name": .string("Track 1")])
  #expect(TrackReasons.fill("{{name}} is {name}", from: obj) == "{name} is Track 1")
  #expect(TrackReasons.fill("{{{name}}}", from: obj) == "{Track 1}")
}

@Test func toolSettingsRejectsDuplicateFloatSchemaKey() {
  let bad = Data(#"{"schema": 1.0, "values": {}, "schema": 1}"#.utf8)
  #expect(!ToolSettingsFile.hasIntegerSchema(bad))
  let good = Data(#"{"schema": 1, "values": {}}"#.utf8)
  #expect(ToolSettingsFile.hasIntegerSchema(good))
}
