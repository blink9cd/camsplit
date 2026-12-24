import Testing

@testable import DockCore

// A grayed button's reason shows about a third of a second after the pointer stops, not
// macOS's default second, through AppKit's own tooltip-delay default.

@Test func theAppRegistersAThirdOfASecondAsItsTooltipDelay() {
  #expect(ToolTipDelay.registeredDefaults == ["NSInitialToolTipDelay": 300])
}
