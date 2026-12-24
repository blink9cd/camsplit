import Testing

@testable import MenubarKitCore

// A row judged from random samples: a cause missing from a look is unseen, not gone.

/// The sampled row, whose last look found `causes` at `light`.
private func sampled(_ causes: Set<String>, _ light: Light = .attention) -> Problem {
  Problem(id: "proofs", causes: causes, light: light, remembersCauses: true)
}

/// Acknowledgments that saw and acknowledged each of `problems` in turn.
private func seen(_ problems: Problem...) -> Acknowledgments {
  var acknowledgments = Acknowledgments()
  for problem in problems {
    read(problem, into: &acknowledgments)
    acknowledgments.acknowledge(problem)
  }
  return acknowledgments
}

/// One read of a source that shows `problem` alone, naming `healthy` as recovered.
private func read(
  _ problem: Problem, healthy: Set<String> = [], into acknowledgments: inout Acknowledgments
) {
  acknowledgments.reconcile(
    shown: [problem], healthy: healthy, readable: true, absent: .unknown)
}

@Test func aRowForgetsItsCausesUnlessItSaysOtherwise() {
  #expect(!Problem(id: "a", causes: ["x"], light: .failed).remembersCauses)
  #expect(!Problem(id: "a", cause: "x", light: .failed).remembersCauses)
  #expect(Problem(id: "a", cause: "x", light: .failed, remembersCauses: true).remembersCauses)
}

@Test func acknowledgingAnotherFindingForgetsNoneBeforeIt() {
  var acknowledgments = seen(sampled(["x"]), sampled(["y"]))
  read(sampled(["x"]), into: &acknowledgments)
  #expect(acknowledgments.suppresses(sampled(["x"])))
  #expect(acknowledgments.suppresses(sampled(["x", "y"])))
  read(sampled(["z"]), into: &acknowledgments)
  #expect(!acknowledgments.suppresses(sampled(["z"])))
  #expect(!acknowledgments.suppresses(sampled(["x", "z"])))
  #expect(acknowledgments.causes(of: "proofs") == ["x", "y"])
}

@Test(arguments: [Light.good, .off, .waiting, .unknown, .attention])
func aLookThatFindsNothingKnownForgetsNothing(light: Light) {
  var acknowledgments = seen(sampled(["x", "y"]))
  read(sampled([], light), into: &acknowledgments)
  #expect(acknowledgments == seen(sampled(["x", "y"])))
}

@Test func aSampledRowNamedHealthyIsForgotten() {
  var shown = seen(sampled(["x"]))
  read(sampled([], .good), healthy: ["proofs"], into: &shown)
  #expect(shown.isEmpty)
  var absent = seen(sampled(["x"]))
  absent.reconcile(shown: [], healthy: ["proofs"], readable: true, absent: .unknown)
  #expect(absent.isEmpty)
}

@Test func undoForgetsEveryRememberedCause() {
  var acknowledgments = seen(sampled(["x"]), sampled(["y"]))
  acknowledgments.undo("proofs")
  #expect(acknowledgments.isEmpty)
}

@Test func aKnownFindingThatGotWorseIsNewAndTheUnseenOnesAreNot() {
  var acknowledgments = seen(sampled(["x"]), sampled(["y"]))
  read(sampled(["x"], .failed), into: &acknowledgments)
  #expect(!acknowledgments.suppresses(sampled(["x"], .failed)))
  #expect(acknowledgments.causes(of: "proofs") == ["y"])
  acknowledgments.acknowledge(sampled(["x"], .failed))
  #expect(acknowledgments.suppresses(sampled(["x"], .failed)))
  #expect(acknowledgments.suppresses(sampled(["y"])))
  #expect(!acknowledgments.suppresses(sampled(["y"], .failed)))
}

@Test func theOldestCausesGoOnceThereAreTooMany() {
  let limit = Acknowledgments.rememberedLimit
  var acknowledgments = Acknowledgments()
  // Counted down, so the order they were acknowledged in is not their sorted order.
  for number in (0...limit).reversed() { acknowledgments.acknowledge(sampled(["\(number)"])) }
  #expect(acknowledgments.causes(of: "proofs").count == limit)
  #expect(!acknowledgments.suppresses(sampled(["\(limit)"])))
  #expect(acknowledgments.suppresses(sampled(["\(limit - 1)"])))
  // The order survives a relaunch, and acknowledging a cause again makes it the newest.
  var later = Acknowledgments(stored: acknowledgments.stored)
  later.acknowledge(sampled(["\(limit - 1)"]))
  later.acknowledge(sampled(["one more"]))
  #expect(later.suppresses(sampled(["\(limit - 1)"])))
  #expect(!later.suppresses(sampled(["\(limit - 2)"])))
}

@Test func aLookWithMoreCausesThanTheLimitIsStillCleared() {
  let many = sampled(Set((0..<Acknowledgments.rememberedLimit + 5).map(String.init)))
  let acknowledgments = seen(sampled(["old"]), many)
  #expect(acknowledgments.suppresses(many))
  #expect(!acknowledgments.suppresses(sampled(["old"])))
}

@Test func anOrdinaryRowWithMoreCausesThanTheLimitGoesQuietWhole() {
  let causes = Set((0...Acknowledgments.rememberedLimit).map(String.init))
  let many = Problem(id: "sweep", causes: causes, light: .failed)
  var acknowledgments = seen(many)
  #expect(acknowledgments.suppresses(many))
  // Nor does a cause acknowledged on top, while the row cannot be judged, push one out.
  acknowledgments.acknowledge(Problem(id: "sweep", cause: "offline", light: .unknown))
  #expect(acknowledgments.suppresses(many))
}

@Test(arguments: 0..<100 as Range<UInt64>)
func randomSamplesShowExactlyWhatWasNeverAcknowledged(seed: UInt64) {
  var random = Seeded(state: seed)
  var acknowledgments = Acknowledgments()
  var known: Set<String> = []
  for _ in 0..<40 {
    let found = (0..<12).filter { _ in Int.random(in: 0..<5, using: &random) == 0 }
    let causes = Set(found.map(String.init))
    let current = sampled(causes, causes.isEmpty ? .good : .attention)
    read(current, into: &acknowledgments)
    let isKnown = !causes.isEmpty && causes.isSubset(of: known)
    #expect(acknowledgments.suppresses(current) == isKnown)
    if !causes.isEmpty && Int.random(in: 0..<4, using: &random) == 0 {
      acknowledgments.acknowledge(current)
      known.formUnion(causes)
    }
  }
}
