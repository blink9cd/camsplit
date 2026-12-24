import Foundation
import Testing

@testable import MenubarKitCore

// launchd's override table, read through `launchctl print-disabled`. The sample's shape is
// the real command's (a header line, one tab-indented `"label" => word` line per override,
// a closing brace); its labels are invented.

/// A `print-disabled` answer: both word forms launchd has used, and lines that are not entries.
private let sample = """

  \tdisabled services = {
  \t\t"local.example.alpha" => enabled
  \t\t"local.example.beta" => disabled
  \t\t"local.example.gamma" => true
  \t\t"local.example.delta" => false
  \t\t"local.example.unquoted => enabled
  \t\tlocal.example.bare" => enabled
  \t\t"local.example.odd" => maybe
  \t\t"local.example.extra" => enabled => disabled
  \t}

  """

@Test func theQueryIsReadOnlyAndAsksTheUsersDomain() {
  let command = LaunchdOverrides.command(uid: 4242)
  #expect(command.executable == "/bin/launchctl")
  #expect(command.arguments == ["print-disabled", "gui/4242"])
  #expect(command.timeoutSeconds == LaunchdOverrides.timeoutSeconds)
  // A busy machine answers late, and a late answer is not a broken switch.
  #expect(LaunchdOverrides.timeoutSeconds == 60)
}

@Test func eachEntryIsReadAndEveryOtherLineIsSkipped() {
  let disabled = LaunchdOverrides.parse(Data(sample.utf8))
  #expect(
    disabled == [
      "local.example.alpha": false,
      "local.example.beta": true,
      "local.example.gamma": true,
      "local.example.delta": false,
    ])
}

@Test func anEmptyAnswerHasNoOverrides() {
  #expect(LaunchdOverrides.parse(Data()).isEmpty)
}

@Test func anAgentIsOnUnlessItsOverrideDisablesIt() {
  let disabled = ["local.example.alpha": false, "local.example.beta": true]
  #expect(LaunchdOverrides.isOn("local.example.alpha", in: disabled))
  #expect(!LaunchdOverrides.isOn("local.example.beta", in: disabled))
  // launchd runs an agent that has no override.
  #expect(LaunchdOverrides.isOn("local.example.absent", in: disabled))
}
