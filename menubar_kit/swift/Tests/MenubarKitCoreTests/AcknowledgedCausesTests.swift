import Testing

@testable import MenubarKitCore

/// The row under test, failing for `causes` at `light`.
private func row(_ causes: Set<String>, _ light: Light = .attention) -> Problem {
  Problem(id: "sweep", causes: causes, light: light)
}

/// Acknowledgments holding a row failing for `causes` alone.
private func seen(_ causes: Set<String>) -> Acknowledgments {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(row(causes))
  return acknowledgments
}

/// One read of a source that shows `problem` alone.
private func read(_ problem: Problem, into acknowledgments: inout Acknowledgments) {
  acknowledgments.reconcile(shown: [problem], readable: true, absent: .recovered)
}

@Test func oneCauseIsASetOfOne() {
  let one = Problem(id: "sweep", cause: "a", light: .attention)
  #expect(one == row(["a"]))
  #expect(one.cause == "a")
  #expect(row(["b", "a"]).cause == "a, b")
  #expect(row([]).cause.isEmpty)
}

@Test func theAcknowledgedCausesOfARowCanBeRead() {
  var acknowledgments = seen(["a", "b"])
  #expect(acknowledgments.causes(of: "sweep") == ["a", "b"])
  #expect(acknowledgments.causes(of: "other").isEmpty)
  #expect(seen([]).causes(of: "sweep").isEmpty)
  acknowledgments.acknowledge(row(["offline"], .unknown))
  #expect(acknowledgments.causes(of: "sweep") == ["a", "b", "offline"])
  acknowledgments.undo("sweep")
  #expect(acknowledgments.causes(of: "sweep").isEmpty)
}

@Test func aRowStaysQuietWhenOneOfItsCausesClears() {
  var acknowledgments = seen(["a", "b"])
  read(row(["b"]), into: &acknowledgments)
  #expect(acknowledgments.suppresses(row(["b"])))
}

@Test func aNewCauseBesideAnOldOneBringsTheRowBack() {
  var acknowledgments = seen(["a"])
  #expect(!acknowledgments.suppresses(row(["a", "b"])))
  read(row(["a", "b"]), into: &acknowledgments)
  #expect(!acknowledgments.suppresses(row(["a", "b"])))
  // The old cause is still known, so it does not return alone once the new one passes.
  #expect(acknowledgments == seen(["a"]))
  #expect(acknowledgments.suppresses(row(["a"])))
}

@Test func aCauseThatClearedAndReturnedIsNew() {
  var acknowledgments = seen(["a", "b"])
  read(row(["b"]), into: &acknowledgments)
  #expect(!acknowledgments.suppresses(row(["a", "b"])))
  #expect(!acknowledgments.suppresses(row(["a"])))
}

@Test(arguments: [Light.off, .waiting])
func aRowThatSaysNothingNarrowsNothing(light: Light) {
  var acknowledgments = seen(["a", "b"])
  read(row([], light), into: &acknowledgments)
  #expect(acknowledgments == seen(["a", "b"]))
}

@Test func anUnreadableSourceNarrowsNothing() {
  var acknowledgments = seen(["a", "b"])
  acknowledgments.reconcile(shown: [row(["b"])], readable: false, absent: .recovered)
  #expect(acknowledgments == seen(["a", "b"]))
}

@Test func noNamedCauseMatchesOnlyNoNamedCause() {
  #expect(!seen(["a"]).suppresses(row([])))
  #expect(!seen([]).suppresses(row(["a"])))
  var unnamed = seen([])
  read(row([]), into: &unnamed)
  #expect(unnamed.suppresses(row([])))
}

@Test func rowsSharingAnIdKeepEveryCauseStillQuiet() {
  var acknowledgments = seen(["a", "b", "c"])
  acknowledgments.reconcile(
    shown: [row(["a"]), row(["b"])], readable: true, absent: .recovered)
  #expect(acknowledgments == seen(["a", "b"]))
}

/// A small seeded generator (SplitMix64), so a failing history is the same on every run.
struct Seeded: RandomNumberGenerator {
  var state: UInt64

  mutating func next() -> UInt64 {
    state &+= 0x9E37_79B9_7F4A_7C15
    var mixed = state
    mixed = (mixed ^ (mixed >> 30)) &* 0xBF58_476D_1CE4_E5B9
    mixed = (mixed ^ (mixed >> 27)) &* 0x94D0_49BB_1331_11EB
    return mixed ^ (mixed >> 31)
  }
}

private let causeNames = ["a", "b", "c", "d"]

@Test(arguments: 0..<200 as Range<UInt64>)
func randomHistoriesNeverHideANewCause(seed: UInt64) {
  var random = Seeded(state: seed)
  var acknowledgments = Acknowledgments()
  // The causes acknowledged last and present on every readable read since.
  var known: Set<String> = []
  var current: Set<String> = []
  for _ in 0..<40 {
    let wasQuiet = acknowledgments.suppresses(row(current))
    let next = Set(causeNames.filter { _ in Bool.random(using: &random) })
    let onlyDropped = !next.isEmpty && next.isSubset(of: current)
    current = next
    let readable = Int.random(in: 0..<4, using: &random) > 0
    acknowledgments.reconcile(shown: [row(current)], readable: readable, absent: .recovered)
    if readable { known.formIntersection(current) }
    let isQuiet = acknowledgments.suppresses(row(current))
    #expect(!isQuiet || current.isSubset(of: known), "a new cause was hidden")
    #expect(!(wasQuiet && onlyDropped) || isQuiet, "dropping a cause brought the row back")
    if Int.random(in: 0..<3, using: &random) == 0 {
      acknowledgments.acknowledge(row(current))
      known = current
    }
  }
}
