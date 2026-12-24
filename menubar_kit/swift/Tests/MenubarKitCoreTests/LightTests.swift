import Testing

@testable import MenubarKitCore

@Test(arguments: [
  (Light.good, "healthy"), (.attention, "needs a look"), (.failed, "failed"),
  (.unknown, "cannot judge"), (.finding, "finding"), (.off, "switched off"),
  (.waiting, "waiting"),
])
func eachLightHasItsSpokenName(light: Light, name: String) {
  #expect(light.spokenName == name)
}

@Test(arguments: [
  (Light.failed, 0), (.attention, 1), (.unknown, 2), (.finding, 3), (.good, 4), (.off, 4),
  (.waiting, 4),
])
func eachLightHasItsRank(light: Light, rank: Int) {
  #expect(light.rank == rank)
}

@Test func aFindingRanksBelowEveryProblemAndAboveHealthy() {
  let sorted = [Light.good, .finding, .unknown, .failed, .attention].sorted { $0.rank < $1.rank }
  #expect(sorted == [.failed, .attention, .unknown, .finding, .good])
}

@Test func onlyTheLightsTheBarCountsAreProblems() {
  let lights: [Light] = [.failed, .attention, .unknown, .finding, .good, .off, .waiting]
  #expect(lights.filter(\.isProblem) == [.failed, .attention, .unknown, .finding])
}

@Test func theWorstLightIsTheLowestRanked() {
  #expect(Light.worst([.good, .finding, .attention, .unknown]) == .attention)
  #expect(Light.worst([]) == nil)
}
