import Testing

@testable import MenubarKitCore

// What an acknowledged row does over several looks: a passing extra cause, or a spell when the
// row could not be judged, must not bring the same failure back by itself.

/// The row under test, failing for `causes` at `light`.
private func row(_ causes: Set<String>, _ light: Light) -> Problem {
  Problem(id: "sweep", causes: causes, light: light)
}

private let failed = row(["run 71"], .failed)
private let offline = row(["cannot reach GitHub"], .unknown)

/// Acknowledgments that acknowledged `problem` and then saw each of `looks`.
private func seen(_ problem: Problem, then looks: Problem...) -> Acknowledgments {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(problem)
  for look in looks { read(look, into: &acknowledgments) }
  return acknowledgments
}

/// One read of a source that shows `problem` alone.
private func read(_ problem: Problem, into acknowledgments: inout Acknowledgments) {
  acknowledgments.reconcile(shown: [problem], readable: true, absent: .recovered)
}

@Test func aNewCauseWithAWorseLightLeavesTheOldOneKnownAtItsOwnLight() {
  let acknowledgments = seen(row(["a"], .attention), then: row(["a", "b"], .failed))
  #expect(!acknowledgments.suppresses(row(["a", "b"], .failed)))
  #expect(acknowledgments.suppresses(row(["a"], .attention)))
  #expect(!acknowledgments.suppresses(row(["a"], .failed)))
}

@Test func theSameFailureAtAWorseLightIsForgotten() {
  #expect(seen(row(["a", "b"], .attention), then: row(["a"], .failed)).isEmpty)
}

@Test(arguments: [Light.failed, .attention, .finding])
func aDifferentProblemThatWasJudgedReplacesTheOld(light: Light) {
  #expect(seen(failed, then: row(["run 72"], light)).isEmpty)
}

@Test func aRowThatCouldNotBeJudgedShowsAndKeepsWhatWasKnown() {
  let acknowledgments = seen(failed, then: offline, offline)
  #expect(!acknowledgments.suppresses(offline))
  #expect(acknowledgments == seen(failed))
}

@Test func acknowledgingAnUnjudgedRowKeepsTheJudgedFailureHoweverLongItLasts() {
  var acknowledgments = seen(failed, then: offline)
  acknowledgments.acknowledge(offline)
  for _ in 0..<3 {
    read(offline, into: &acknowledgments)
    #expect(acknowledgments.suppresses(offline))
  }
  read(failed, into: &acknowledgments)
  #expect(acknowledgments.suppresses(failed))
  // Judged again without it, so the lost connection is over: the next one is new.
  #expect(!acknowledgments.suppresses(offline))
}

@Test func aCauseSeenOnlyUnjudgedIsNotKnownAtTheJudgedLight() {
  var acknowledgments = seen(failed, then: offline)
  acknowledgments.acknowledge(offline)
  #expect(!acknowledgments.suppresses(row(offline.causes, .failed)))
  #expect(!acknowledgments.suppresses(row(["run 72"], .failed)))
}

@Test func acknowledgingAnUnjudgedRowThatStillNamesTheFailureKeepsItsLight() {
  let both = row(["run 71", "cannot reach GitHub"], .unknown)
  var acknowledgments = seen(failed, then: both)
  #expect(!acknowledgments.suppresses(both))
  acknowledgments.acknowledge(both)
  read(both, into: &acknowledgments)
  #expect(acknowledgments.suppresses(both))
  read(failed, into: &acknowledgments)
  #expect(acknowledgments.suppresses(failed))
}

@Test func anUnjudgedLookThatNamesAJudgedCauseForgetsNoOther() {
  let both = row(["a", "b"], .failed)
  let acknowledgments = seen(both, then: row(["a"], .unknown))
  #expect(acknowledgments == seen(both))
  #expect(acknowledgments.suppresses(row(["b"], .failed)))
}

@Test func aKnownFindingStaysQuietThroughALookThatCouldNotJudgeIt() {
  let finding = row(["x"], .finding)
  let unjudged = row(["x"], .unknown)
  let acknowledgments = seen(finding, then: unjudged)
  #expect(acknowledgments.suppresses(unjudged))
  #expect(acknowledgments.suppresses(finding))
  #expect(!acknowledgments.suppresses(row(["x", "new"], .unknown)))
  #expect(!acknowledgments.suppresses(row(["x"], .attention)))
}

@Test func anUnnamedCauseIsKeptThroughAnUnjudgedSpellToo() {
  let unnamed = row([], .failed)
  var acknowledgments = seen(unnamed, then: offline)
  acknowledgments.acknowledge(offline)
  read(offline, into: &acknowledgments)
  #expect(acknowledgments.suppresses(offline) && acknowledgments.suppresses(unnamed))
  #expect(Acknowledgments(stored: acknowledgments.stored) == acknowledgments)
}

@Test func undoForgetsTheJudgedAndTheUnjudgedAlike() {
  var acknowledgments = seen(failed, then: offline)
  acknowledgments.acknowledge(offline)
  acknowledgments.undo("sweep")
  #expect(acknowledgments.isEmpty)
}

@Test func anEntryWithTwoLightsIsStoredAndReadBack() {
  var acknowledgments = seen(failed)
  // One light: exactly the form kept before causes had lights of their own.
  #expect(acknowledgments.stored["sweep"]?.keys.sorted() == ["causes", "light"])
  acknowledgments.acknowledge(offline)
  let stored = acknowledgments.stored
  #expect(stored["sweep"]?["causes"] as? [String] == ["run 71", "cannot reach GitHub"])
  #expect(stored["sweep"]?["light"] as? String == "failed")
  #expect(stored["sweep"]?["lights"] as? [String: String] == ["cannot reach GitHub": "unknown"])
  #expect(Acknowledgments(stored: stored) == acknowledgments)
}

@Test func malformedLightsReadAsNothingAcknowledged() {
  let extras: [[String: Any]] = [
    ["lights": 7], ["lights": ["a": 7]], ["lights": ["a": "purple"]],
    ["unnamed": 7], ["unnamed": "purple"],
  ]
  for extra in extras {
    let fields = extra.merging(["causes": ["a"], "light": "failed"]) { mine, _ in mine }
    #expect(Acknowledgments(stored: ["sweep": fields]).isEmpty)
  }
}

/// What a user knows of the row, kept cause by cause and apart from the real rule.
private struct Memory {
  /// Every cause ever acknowledged.
  var ever: Set<String> = []
  /// The light each cause was acknowledged at, while it has been present on every judged look
  /// since.
  var held: [String: Light] = [:]

  mutating func look(_ row: Problem) {
    if row.light == .unknown { return }
    // A cause never seen before may be what made the light worse.
    let explained = !row.causes.isSubset(of: ever)
    held = held.filter { cause, light in
      row.causes.contains(cause) && (explained || row.light.rank >= light.rank)
    }
  }

  mutating func acknowledge(_ row: Problem) {
    ever.formUnion(row.causes)
    if row.light != .unknown { held = [:] }
    for cause in row.causes {
      held[cause] = Light.worst([row.light, held[cause] ?? row.light])
    }
  }
}

/// A look at the row: judged, it fails for some of its runs, and maybe for a cause never used
/// before; unjudged, mostly for why it could not be judged.
private func randomRow(_ step: Int, _ random: inout Seeded) -> Problem {
  let light = [Light.failed, .attention, .finding, .unknown, .unknown].randomElement(using: &random)
  let isJudged = light != .unknown
  var causes = Set(
    ["run 1", "run 2", "run 3"].filter { _ in
      Int.random(in: 0..<6, using: &random) < (isJudged ? 4 : 1)
    })
  if !isJudged { causes.insert(Bool.random(using: &random) ? "offline" : "timed out") }
  if causes.isEmpty || Int.random(in: 0..<4, using: &random) == 0 { causes.insert("new \(step)") }
  return row(causes, light ?? .unknown)
}

@Test(arguments: 0..<300 as Range<UInt64>)
func randomSequencesHideNothingNewAndRepeatNothingKnown(seed: UInt64) {
  var random = Seeded(state: seed)
  var acknowledgments = Acknowledgments()
  var memory = Memory()
  for step in 0..<40 {
    let current = randomRow(step, &random)
    let readable = Int.random(in: 0..<5, using: &random) > 0
    acknowledgments.reconcile(shown: [current], readable: readable, absent: .recovered)
    if readable { memory.look(current) }
    if acknowledgments.suppresses(current) {
      #expect(current.causes.isSubset(of: memory.ever), "a cause never acknowledged was hidden")
    }
    if readable && Int.random(in: 0..<3, using: &random) == 0 {
      acknowledgments.acknowledge(current)
      memory.acknowledge(current)
      #expect(acknowledgments.suppresses(current), "an acknowledged row still shows")
    }
    for (cause, light) in memory.held {
      #expect(acknowledgments.suppresses(row([cause], light)), "\(cause) returned alone")
    }
    let unjudged = row(Set(memory.held.keys), .unknown)
    #expect(memory.held.isEmpty || acknowledgments.suppresses(unjudged), "known, but shown")
  }
}
