import Testing

@testable import MenubarKitCore

@Test func aSwitchCommandOutlastsManySlowLaunchctlCalls() {
  // test_mk_switch_limit.py times the slowest switch against this same number.
  #expect(agentSwitchLimitSeconds == 900)
  #expect(agentSwitchLimitSeconds > 10 * LaunchdOverrides.timeoutSeconds)
}
