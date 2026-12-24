import Foundation
import Testing

@testable import MenubarKitCore

// One agent a tray's Settings switch, as a tray's installer writes it into the settings
// document's `agents` list. The labels are invented.

@Test func anAgentSettingDecodesItsConfirmOnKey() throws {
  let data = Data(
    """
    [{"label": "local.example.alpha", "name": "Alpha", "confirm_on": true},
     {"label": "local.example.beta", "name": "Beta", "confirm_on": false}]
    """.utf8)
  let agents = try JSONDecoder().decode([AgentSetting].self, from: data)
  #expect(
    agents == [
      AgentSetting(label: "local.example.alpha", name: "Alpha", confirmOn: true),
      AgentSetting(label: "local.example.beta", name: "Beta", confirmOn: false),
    ])
}

@Test func anAgentWithoutConfirmOnIsRefused() {
  let data = Data(#"{"label": "local.example.alpha", "name": "Alpha"}"#.utf8)
  #expect(throws: DecodingError.self) {
    try JSONDecoder().decode(AgentSetting.self, from: data)
  }
}
