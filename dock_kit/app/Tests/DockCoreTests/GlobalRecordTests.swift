import Foundation
import Testing

@testable import DockCore

// Global-action `requires_setting`, schema-1 GlobalRecord decoding/resolution, corrupt
// settings backup naming, and single-row Done forget prompts.

private func statusWithGlobalsAndHistory() throws -> StatusDocument {
  let raw = """
    {
      "format": 1, "name": "example-tool", "display_name": "Example Tool",
      "help_line": "Drop.", "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": false, "waiting": [], "running": null,
      "history": [
        {"job_id": "00000001765180000002-00000002", "item": "/music/Album",
         "action": "run", "exit_code": 0, "summary": "done",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {"written": "1"}, "record": ".tool/run-1/manifest.json",
         "record_base": null},
        {"job_id": "00000001765180000001-00000001", "item": "",
         "action": "doctor", "exit_code": 1, "summary": "1 ok, 1 failed, exit 1",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {"ok": "1", "fail": "1"},
         "record": "records/00000001765180000001-00000001.json",
         "record_base": "/state"}
      ],
      "skipped_history_lines": 0, "history_total": 2, "cleared_items": [],
      "actions": [
        {"name": "run", "label": "Process", "confirm": null, "offer_when": null},
        {"name": "undo", "label": "Undo", "confirm": null, "offer_when": null},
        {"name": "doctor", "label": "Doctor", "confirm": null, "offer_when": null,
         "scope": "global", "requires_setting": false},
        {"name": "sweep", "label": "Sweep", "confirm": null, "offer_when": null,
         "scope": "global"}
      ],
      "tracks": null, "cover": null
    }
    """
  return try StatusDecode.decode(Data(raw.utf8)).get()
}

@Test func actionInfoRequiresSettingDefaultsTrueAndHonorsFalse() throws {
  let status = try statusWithGlobalsAndHistory()
  #expect(status.actions[0].requiresSetting)
  #expect(!status.actions[2].requiresSetting)
  #expect(status.actions[3].requiresSetting)
}

@Test func globalRecordDecodesAllStatusesAndAllowlistedActions() throws {
  let raw = """
    {
      "schema": 1,
      "title": "Doctor report",
      "summary": "1 ok, 1 warn, 1 fail, 1 info",
      "items": [
        {"name": "ffmpeg", "status": "ok", "badge": "ready", "detail": "Found."},
        {"name": "Work", "status": "warn", "detail": "Unset.",
         "action": {"label": "Open Settings", "kind": "open-settings", "target": "work"}},
        {"name": "Config", "status": "fail",
         "action": {"label": "Reset", "kind": "reset-settings"}},
        {"name": "Models", "status": "info",
         "action": {"label": "Setup", "kind": "run-global", "target": "doctor"}},
        {"name": "Token", "status": "warn",
         "action": {"label": "Set token", "kind": "open-secret", "target": "api_token"}},
        {"name": "Logs", "status": "info",
         "action": {"label": "Reveal", "kind": "reveal", "target": "/tmp/logs"}}
      ]
    }
    """
  let record = try GlobalRecordDecode.decode(Data(raw.utf8)).get()
  #expect(record.schema == 1)
  #expect(record.title == "Doctor report")
  #expect(record.summary == "1 ok, 1 warn, 1 fail, 1 info")
  #expect(record.items.count == 6)
  #expect(record.items[0].badge == "ready")
  #expect(record.items[0].detail == "Found.")
  #expect(record.items[2].detail == "")

  let status = try statusWithGlobalsAndHistory()
  let secretJSON = """
    {"id": "api_token", "label": "API Token", "target": "~/.cfg/tok", "format": "raw"}
    """
  let secret = try JSONDecoder().decode(SecretSpec.self, from: Data(secretJSON.utf8))
  #expect(
    record.items[1].action?.resolve(in: status, secrets: [secret]) == .openSettings(key: "work"))
  #expect(record.items[2].action?.resolve(in: status, secrets: [secret]) == .resetSettings)
  #expect(
    record.items[3].action?.resolve(in: status, secrets: [secret]) == .runGlobal(status.actions[2]))
  #expect(
    record.items[4].action?.resolve(in: status, secrets: [secret]) == .openSecret(id: "api_token"))
  #expect(
    record.items[5].action?.resolve(in: status, secrets: [secret]) == .reveal(path: "/tmp/logs"))
}

@Test func globalRecordActionResolveRefusesUndeclaredOrUnsafeTargets() throws {
  let status = try statusWithGlobalsAndHistory()
  #expect(
    GlobalRecordAction(label: "Bad", kind: .resetSettings, target: "x")
      .resolve(in: status, secrets: []) == nil)
  #expect(
    GlobalRecordAction(label: "Bad", kind: .runGlobal, target: "missing")
      .resolve(in: status, secrets: []) == nil)
  #expect(
    GlobalRecordAction(label: "Bad", kind: .openSecret, target: "missing")
      .resolve(in: status, secrets: []) == nil)
  #expect(
    GlobalRecordAction(label: "Bad", kind: .reveal, target: "relative")
      .resolve(in: status, secrets: []) == nil)
  #expect(
    GlobalRecordAction(label: "Bad", kind: .reveal, target: "/tmp/a\0b")
      .resolve(in: status, secrets: []) == nil)
}

@Test func globalRecordDecodeRefusesOversizeWrongSchemaMissingListAndMalformedEntries() {
  let oversize = Data(repeating: 0x20, count: GlobalRecordDecode.maxBytes + 1)
  #expect(GlobalRecordDecode.decode(oversize) == .failure(.tooLarge))
  #expect(GlobalRecordDecode.decode(Data("[]".utf8)) == .failure(.unreadable))
  #expect(
    GlobalRecordDecode.decode(Data(#"{"schema": 1, "items": [], "extra": 1}"#.utf8))
      == .failure(.unreadable))
  #expect(
    GlobalRecordDecode.decode(Data(#"{"schema": 2, "items": []}"#.utf8)) == .failure(.format("2")))
  #expect(
    GlobalRecordDecode.decode(Data(#"{"items": []}"#.utf8)) == .failure(.format("none")))
  #expect(
    GlobalRecordDecode.decode(Data(#"{"schema": 1}"#.utf8)) == .failure(.missingList))
  #expect(
    GlobalRecordDecode.decode(Data(#"{"schema": 1, "title": 1, "items": []}"#.utf8))
      == .failure(.unreadable))

  let badItems = [
    #"{"schema": 1, "items": ["bad"]}"#,
    #"{"schema": 1, "items": [{"name": " ", "status": "ok"}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "bad"}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "action": 1}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "action": "#
      + #"{"label": "R", "kind": "reset-settings", "target": "no"}}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "action": "#
      + #"{"label": "R", "kind": "run-global"}}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "action": "#
      + #"{"label": "R", "kind": "open-secret"}}]}"#,
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "action": "#
      + #"{"label": "R", "kind": "reveal", "target": "rel"}}]}"#,
  ]
  for text in badItems {
    #expect(GlobalRecordDecode.decode(Data(text.utf8)) == .failure(.unreadable))
  }
  let tooMany = Array(repeating: #"{"name": "x", "status": "ok"}"#, count: 501).joined(
    separator: ",")
  #expect(
    GlobalRecordDecode.decode(Data(#"{"schema": 1, "items": [\#(tooMany)]}"#.utf8))
      == .failure(.missingList))
}

@Test func backupFileNameAndForgetPromptBehaveAsExpected() throws {
  #expect(
    ToolSettingsFile.backupFileName(stamp: "20261225T180000Z", suffix: "ab12cd34")
      == "tool-settings.json.corrupt-20261225T180000Z-ab12cd34")

  let status = try statusWithGlobalsAndHistory()
  let albumPrompt = try #require(
    Prune.forgetPrompt(status, jobID: "00000001765180000002-00000002"))
  #expect(albumPrompt.title == "Clear Album from Done?")
  #expect(albumPrompt.message == "Album loses Undo until it is dropped again.")

  let globalPrompt = try #require(
    Prune.forgetPrompt(status, jobID: "00000001765180000001-00000001"))
  #expect(globalPrompt.title == "Clear Doctor from Done?")
  #expect(globalPrompt.message == nil)

  #expect(Prune.forgetPrompt(status, jobID: "not-a-job-id") == nil)
  #expect(Prune.forgetPrompt(status, jobID: "00000001765180009999-ffffffff") == nil)
}

private func statusWithTopLevelTracksAndMedia() throws -> StatusDocument {
  let raw = """
    {
      "format": 1, "name": "example-tool", "display_name": "Example Tool",
      "help_line": "Drop.", "state_dir": "/state",
      "history_file": "/state/history.jsonl",
      "notifications_file": "/state/app-notifications.json",
      "draining": false, "waiting": [], "running": null,
      "history": [
        {"job_id": "00000001765180000004-00000004", "item": "/music/Album",
         "action": "run", "exit_code": 0, "summary": "done",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {}, "record": ".tool/run-1/manifest.json", "record_base": null},
        {"job_id": "00000001765180000003-00000003", "item": "",
         "action": "doctor", "exit_code": 0, "summary": "ok",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {}, "record": "records/00000001765180000003-00000003.json",
         "record_base": "/state"},
        {"job_id": "00000001765180000002-00000002", "item": "",
         "action": "custom", "exit_code": 0, "summary": "ok",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {}, "record": "records/00000001765180000002-00000002.json",
         "record_base": "/state"},
        {"job_id": "00000001765180000001-00000001", "item": "",
         "action": "doctor", "exit_code": 0, "summary": "ok",
         "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T00:00:01Z",
         "values": {}, "record": "custom.json", "record_base": "/state"}
      ],
      "skipped_history_lines": 0, "history_total": 4, "cleared_items": [],
      "actions": [
        {"name": "run", "label": "Process", "confirm": null, "offer_when": null},
        {"name": "doctor", "label": "Doctor", "confirm": null, "offer_when": null,
         "scope": "global", "requires_setting": false},
        {"name": "custom", "label": "Custom", "confirm": null, "offer_when": null,
         "scope": "global",
         "tracks": {"schema": {"field": "schema", "equals": 2}, "list": "rows",
           "name": "name", "outcome": "outcome", "unreached": "ended",
           "details": [], "look_if_nonempty": [], "outcomes": {"ok": "done"}}}
      ],
      "tracks": {"schema": {"field": "schema", "equals": 1}, "list": "tracks",
        "name": "name", "outcome": "outcome", "unreached": "ended",
        "details": [], "look_if_nonempty": [], "outcomes": {"fixed": "done"}},
      "media": {"before": "b", "after": "a", "before_label": "Before", "after_label": "After"},
      "cover": null
    }
    """
  return try StatusDecode.decode(Data(raw.utf8)).get()
}

@Test func globalRecordDetailIgnoresTopLevelTracksAndMedia() throws {
  let status = try statusWithTopLevelTracksAndMedia()
  let global = try #require(RunDetails.detail(jobID: "00000001765180000003-00000003", in: status))
  #expect(global.usesGlobalRecord)
  #expect(global.tracks == nil)
  #expect(global.media == nil)

  let item = try #require(RunDetails.detail(jobID: "00000001765180000004-00000004", in: status))
  #expect(!item.usesGlobalRecord)
  #expect(item.tracks != nil)
  #expect(item.media != nil)

  let ownTracks = try #require(
    RunDetails.detail(jobID: "00000001765180000002-00000002", in: status))
  #expect(!ownTracks.usesGlobalRecord)
  #expect(ownTracks.tracks != nil)
  #expect(ownTracks.media != nil)

  let otherFile = try #require(
    RunDetails.detail(jobID: "00000001765180000001-00000001", in: status))
  #expect(!otherFile.usesGlobalRecord)
  #expect(otherFile.tracks != nil)
}

@Test func globalRecordDecodeEnforcesIntegerSchemaAndMaxLengths() throws {
  let badSchemas = [
    #"{"schema": 1.0, "items": []}"#,
    #"{"schema": 1e0, "items": []}"#,
    #"{"title": "ok", "schema": 1.0, "items": []}"#,
    #"{"sch\u0065ma": 1.0, "items": []}"#,
    #"{"schema": 1, "schema": 1.0, "items": []}"#,
  ]
  for text in badSchemas {
    #expect(GlobalRecordDecode.decode(Data(text.utf8)) == .failure(.format("1")))
  }
  #expect(
    (try? GlobalRecordDecode.decode(Data(#"{"title": "ok", "schema": 1, "items": []}"#.utf8)).get())
      != nil)

  // Exact maximum lengths succeed, including newline in detail.
  let maxValid = #"""
    {
      "schema": 1,
      "title": "\#(String(repeating: "t", count: 120))",
      "summary": "\#(String(repeating: "s", count: 400))",
      "items": [
        {"name": "\#(String(repeating: "n", count: 200))", "status": "ok",
         "badge": "\#(String(repeating: "b", count: 32))",
         "detail": "a\n\#(String(repeating: "d", count: 998))",
         "action": {"label": "\#(String(repeating: "l", count: 60))",
           "kind": "open-settings", "target": "\#(String(repeating: "k", count: 64))"}},
        {"name": "Logs", "status": "info",
         "action": {"label": "Reveal", "kind": "reveal",
           "target": "/\#(String(repeating: "r", count: 999))"}}
      ]
    }
    """#
  #expect((try? GlobalRecordDecode.decode(Data(maxValid.utf8)).get()) != nil)
}

@Test func globalRecordDecodeRefusesOverlongFieldsAndInvalidTargets() {
  let itemPrefix = #"{"schema": 1, "items": [{"name": "x", "status": "ok", "#
  let badPayloads = [
    #"{"schema": 1, "title": "\#(String(repeating: "t", count: 121))", "items": []}"#,
    #"{"schema": 1, "summary": "\#(String(repeating: "s", count: 401))", "items": []}"#,
    #"{"schema": 1, "items": [{"name": "\#(String(repeating: "n", count: 201))", "status": "ok"}]}"#,
    itemPrefix + #""badge": "\#(String(repeating: "b", count: 33))"}]}"#,
    itemPrefix + #""detail": "\#(String(repeating: "d", count: 1001))"}]}"#,
    itemPrefix
      + #""action": {"label": "\#(String(repeating: "l", count: 61))", "kind": "reset-settings"}}]}"#,
    itemPrefix + #""action": {"label": "S", "kind": "open-settings", "target": ""}}]}"#,
    itemPrefix + #""action": {"label": "S", "kind": "open-settings", "target": "   "}}]}"#,
    itemPrefix
      + #""action": {"label": "S", "kind": "open-settings", "target": "\#(String(repeating: "k", count: 65))"}}]}"#,
    itemPrefix
      + #""action": {"label": "R", "kind": "reveal", "target": "/\#(String(repeating: "r", count: 1000))"}}]}"#,
    itemPrefix + #""action": {"label": "G", "kind": "run-global", "target": "BadName"}}]}"#,
    itemPrefix + #""action": {"label": "G", "kind": "run-global", "target": "a_b"}}]}"#,
    itemPrefix
      + #""action": {"label": "G", "kind": "run-global", "target": "\#(String(repeating: "a", count: 33))"}}]}"#,
    itemPrefix + #""action": {"label": "K", "kind": "open-secret", "target": "BAD!"}}]}"#,
    itemPrefix + #""action": {"label": "K", "kind": "open-secret", "target": "a-b"}}]}"#,
    itemPrefix
      + #""action": {"label": "K", "kind": "open-secret", "target": "\#(String(repeating: "a", count: 41))"}}]}"#,
  ]
  for text in badPayloads {
    #expect(GlobalRecordDecode.decode(Data(text.utf8)) == .failure(.unreadable))
  }
}

@Test func globalRecordDecodeRefusesForbiddenCharactersAndChecksEdgeCases() throws {
  let itemPrefix = #"{"schema": 1, "items": [{"name": "x", "status": "ok", "#
  let badChars = [
    #"{"schema": 1, "title": "a\nb", "items": []}"#,
    #"{"schema": 1, "title": "a\u2028b", "items": []}"#,
    #"{"schema": 1, "title": "a\u2029b", "items": []}"#,
    #"{"schema": 1, "title": "a\u202eb", "items": []}"#,
    #"{"schema": 1, "summary": "a\u200bb", "items": []}"#,
    itemPrefix + #""detail": "a\u0000b"}]}"#,
    itemPrefix + #""detail": "a\tb"}]}"#,
    itemPrefix + #""detail": "a\rb"}]}"#,
    itemPrefix + #""detail": "a\u202eb"}]}"#,
    itemPrefix + #""detail": "a\u200bb"}]}"#,
    itemPrefix + #""action": {"label": "O", "kind": "reveal", "target": "/tmp/a\nb"}}]}"#,
    itemPrefix + #""action": {"label": "O", "kind": "reveal", "target": "/tmp/a\u202eb"}}]}"#,
    itemPrefix + #""action": {"label": "O", "kind": "reveal", "target": "/tmp/a\u2028b"}}]}"#,
  ]
  for text in badChars {
    #expect(GlobalRecordDecode.decode(Data(text.utf8)) == .failure(.unreadable))
  }

  let status = try statusWithGlobalsAndHistory()
  let badRevealTargets = [
    "/tmp/a\u{202e}b",
    "/tmp/a\nb",
    "/tmp/a\u{2028}b",
    "/" + String(repeating: "r", count: 1000),
  ]
  for target in badRevealTargets {
    #expect(
      GlobalRecordAction(label: "Bad", kind: .reveal, target: target)
        .resolve(in: status, secrets: []) == nil)
  }

  // Open-settings without a target, whitespace before ':', and non-string action target.
  let spaced =
    #"{"schema" : 1, "items": [{"name": "x", "status": "ok", "#
    + #""action": {"label": "S", "kind": "open-settings"}}]}"#
  let decoded = try GlobalRecordDecode.decode(Data(spaced.utf8)).get()
  #expect(decoded.items.first?.action?.target == nil)
  let nonStringTarget =
    #"{"schema": 1, "items": [{"name": "x", "status": "ok", "#
    + #""action": {"label": "S", "kind": "open-settings", "target": 123}}]}"#
  #expect(GlobalRecordDecode.decode(Data(nonStringTarget.utf8)) == .failure(.unreadable))
}
