import Testing

@testable import PageAppCore

// One backend action at a time: a second `begin` is answered `busy`, naming the running
// action, until `end`.

@Test func anIdleGateAcceptsABegin() {
  var gate = BusyGate()
  #expect(gate.running == nil)
  #expect(gate.begin("fill") == nil)
  #expect(gate.running == "fill")
}

@Test func aSecondBeginIsRefusedUntilEnd() {
  var gate = BusyGate()
  _ = gate.begin("fill")
  #expect(gate.begin("gaps") == .busy("fill"))
  #expect(gate.running == "fill")
  gate.end()
  #expect(gate.running == nil)
  #expect(gate.begin("gaps") == nil)
  #expect(gate.running == "gaps")
}
