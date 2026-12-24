import Foundation
import Testing

@testable import PageAppCore

// SecretSpec, AppSettings.secrets, AppSettings.doctorAction, and NativeRequest/NativeReply for
// secret actions.

private func decodeSettingsJSON(_ extra: String = "") throws -> AppSettings {
  let suffix = extra.isEmpty ? "" : ", \(extra)"
  let json = """
    {
      "name": "example-page",
      "display_name": "Example Page",
      "python": "/usr/bin/python3",
      "actions": {
        "doctor": {
          "command": ["{python}", "./run.py", "{request}"],
          "timeout_seconds": 30,
          "cancelable": false
        }
      }\(suffix)
    }
    """
  return try JSONDecoder().decode(AppSettings.self, from: Data(json.utf8))
}

@Test func settingsDefaultsSecretsEmptyAndDoctorActionNil() throws {
  let settings = try decodeSettingsJSON()
  #expect(settings.secrets.isEmpty)
  #expect(settings.doctorAction == nil)
}

@Test func settingsDecodesValidSecretsAndDoctorAction() throws {
  let extra = """
    "doctor_action": "doctor",
    "secrets": [
      {
        "id": "tmdb-token",
        "label": "TMDB Token",
        "help": "Line 1\\nLine 2",
        "target": "~/.config/example/tmdb.env",
        "env_key": "EXAMPLE_TMDB_TOKEN",
        "mode": 384
      },
      {
        "id": "raw-token",
        "label": "Raw Token",
        "target": "~/.config/example/raw.token"
      }
    ]
    """
  let settings = try decodeSettingsJSON(extra)
  #expect(settings.doctorAction == "doctor")
  #expect(settings.secrets.count == 2)
  #expect(settings.secrets[0].id == "tmdb-token")
  #expect(settings.secrets[0].envKey == "EXAMPLE_TMDB_TOKEN")
  #expect(settings.secrets[0].mode == 0o600)
  #expect(settings.secrets[1].help == "")
  #expect(settings.secrets[1].envKey == nil)
  #expect(settings.secrets[1].mode == 0o600)
}

@Test func settingsRefusesUnknownDoctorAction() {
  #expect(throws: DecodingError.self) {
    _ = try decodeSettingsJSON(#""doctor_action": "missing""#)
  }
}

@Test func settingsRefusesInvalidSecrets() {
  let badSpecs = [
    #"[{"id": "Bad", "label": "L", "target": "~/.a"}]"#,
    #"[{"id": "ok", "label": "   ", "target": "~/.a"}]"#,
    #"[{"id": "ok", "label": "a\nb", "target": "~/.a"}]"#,
    #"[{"id": "ok", "label": "L", "help": "a\tb", "target": "~/.a"}]"#,
    #"[{"id": "ok", "label": "L", "target": "/etc/passwd"}]"#,
    #"[{"id": "ok", "label": "L", "target": "~/../outside"}]"#,
    #"[{"id": "ok", "label": "L", "target": "~/.a", "env_key": "lower"}]"#,
    #"[{"id": "ok", "label": "L", "target": "~/.a", "mode": 420}]"#,
    #"[{"id": "a", "label": "L", "target": "~/.a"}, {"id": "a", "label": "M", "target": "~/.b"}]"#,
    #"[{"id": "a", "label": "L", "target": "~/.App/t"}, {"id": "b", "label": "M", "target": "~/.app/t"}]"#,
  ]
  for spec in badSpecs {
    #expect(throws: DecodingError.self) {
      _ = try decodeSettingsJSON(#""secrets": \#(spec)"#)
    }
  }
  let seventeen = (0..<17).map {
    #"{"id": "s-\#($0)", "label": "L", "target": "~/.s\#($0)"}"#
  }.joined(separator: ",")
  #expect(throws: DecodingError.self) {
    _ = try decodeSettingsJSON(#""secrets": [\#(seventeen)]"#)
  }
}

@Test func nativeRequestAndReplySupportSecretActions() throws {
  let openReq = Data(#"{"id":"tmdb-token"}"#.utf8)
  #expect(
    NativeRequest.decode(.openSecretSheet, request: openReq)
      == .success(.openSecretSheet(id: "tmdb-token")))
  #expect(
    NativeRequest.decode(.secretStatus, request: openReq)
      == .success(.secretStatus(id: "tmdb-token")))

  let badReqs = [
    Data(#"{}"#.utf8),
    Data(#"{"id":""}"#.utf8),
    Data(#"{"id":"tmdb-token","extra":1}"#.utf8),
    Data(#"[]"#.utf8),
  ]
  for bad in badReqs {
    let text = String(bytes: bad, encoding: .utf8) ?? ""
    if case .failure = NativeRequest.decode(.openSecretSheet, request: bad) {
      // expected
    } else {
      Issue.record("expected failure for \(text)")
    }
    if case .failure = NativeRequest.decode(.secretStatus, request: bad) {
      // expected
    } else {
      Issue.record("expected failure for \(text)")
    }
  }

  let status = SecretStatus(id: "tmdb-token", configured: true, modeOK: true)
  let replyText = shapeNativeReply(id: "r-1", reply: .secretStatus(status))
  #expect(
    replyText
      == #"{"id":"r-1","ok":true,"reply":{"configured":true,"id":"tmdb-token","mode_ok":true}}"#)
}
