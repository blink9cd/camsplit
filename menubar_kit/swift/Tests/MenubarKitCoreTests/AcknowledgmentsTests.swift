import Testing

@testable import MenubarKitCore

private let everyLight: [Light] = [
  .good, .attention, .failed, .unknown, .finding, .off, .waiting,
]
private let problemLights = everyLight.filter(\.isProblem)

/// The row under test, failing for `cause` at `light`.
private func row(_ cause: String = "run 1", _ light: Light = .attention) -> Problem {
  Problem(id: "sweep", cause: cause, light: light)
}

/// Acknowledgments holding `problem` alone.
private func seen(_ problem: Problem) -> Acknowledgments {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(problem)
  return acknowledgments
}

@Test func nothingIsAcknowledgedAtFirst() {
  #expect(Acknowledgments().isEmpty)
  #expect(!Acknowledgments().suppresses(row()))
}

@Test(arguments: problemLights, problemLights)
func theSameCauseStaysQuietUnlessItsLightGotWorse(saved: Light, now: Light) {
  let quiet = seen(row("run 1", saved)).suppresses(row("run 1", now))
  // A look that could not judge the row says nothing of how bad it is.
  #expect(quiet == (now == .unknown || now.rank >= saved.rank))
}

@Test(arguments: problemLights, problemLights)
func aNewCauseAlwaysReturns(saved: Light, now: Light) {
  #expect(!seen(row("run 1", saved)).suppresses(row("run 2", now)))
}

@Test(arguments: everyLight.filter { !$0.isProblem })
func aRowThatIsNoProblemIsNeitherAcknowledgedNorSuppressed(light: Light) {
  #expect(seen(row("run 1", light)).isEmpty)
  #expect(!seen(row()).suppresses(row("run 1", light)))
}

@Test func anotherRowWithTheSameCauseIsNotQuiet() {
  #expect(!seen(row()).suppresses(Problem(id: "other", cause: "run 1", light: .attention)))
}

@Test func acknowledgingAllTakesEveryProblem() {
  let all = [row(), Problem(id: "other", cause: "exit 2", light: .failed)]
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(all)
  #expect(all.allSatisfy(acknowledgments.suppresses))
}

@Test func undoBringsBackOnlyItsOwnRow() {
  let other = Problem(id: "other", cause: "exit 2", light: .failed)
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge([row(), other])
  acknowledgments.undo("sweep")
  acknowledgments.undo("never acknowledged")
  #expect(!acknowledgments.suppresses(row()))
  #expect(acknowledgments.suppresses(other))
}

@Test func acknowledgingAgainTakesTheNewCauseAndLight() {
  var acknowledgments = seen(row("run 1", .attention))
  acknowledgments.acknowledge(row("run 2", .failed))
  #expect(acknowledgments.suppresses(row("run 2", .failed)))
  #expect(!acknowledgments.suppresses(row("run 1", .attention)))
}

@Test func aRowStillShownAsAcknowledgedKeepsItsEntry() {
  var acknowledgments = seen(row("run 1", .failed))
  // Better, but still the same failure: quiet, and quiet again when it is as bad as before.
  acknowledgments.reconcile(shown: [row("run 1", .attention)], readable: true, absent: .recovered)
  #expect(acknowledgments.suppresses(row("run 1", .failed)))
}

@Test(arguments: [row("run 2", .attention), row("run 1", .failed)])
func anEntryItsRowOutgrewIsDropped(changed: Problem) {
  var acknowledgments = seen(row("run 1", .attention))
  acknowledgments.reconcile(shown: [changed], readable: true, absent: .unknown)
  #expect(acknowledgments.isEmpty)
}

@Test func aRecoveryNamedHealthyMakesTheSameCauseReturn() {
  var acknowledgments = seen(row())
  acknowledgments.reconcile(shown: [], healthy: ["sweep"], readable: true, absent: .unknown)
  #expect(!acknowledgments.suppresses(row()))
}

@Test func aRowShownWithAGoodLightHasRecovered() {
  var acknowledgments = seen(row())
  acknowledgments.reconcile(shown: [row("", .good)], readable: true, absent: .unknown)
  #expect(acknowledgments.isEmpty)
}

@Test(arguments: [Light.waiting, .off])
func aRowWithNoAnswerIsNoRecovery(light: Light) {
  var acknowledgments = seen(row())
  acknowledgments.reconcile(shown: [row("", light)], readable: true, absent: .recovered)
  #expect(acknowledgments.suppresses(row()))
}

@Test func anAbsentRowIsWhatTheTraySaysItIs() {
  var list = seen(row())
  list.reconcile(shown: [], readable: true, absent: .recovered)
  #expect(!list.suppresses(row()))
  var board = seen(row())
  board.reconcile(shown: [], readable: true, absent: .unknown)
  #expect(board.suppresses(row()))
}

@Test(arguments: [AbsentRow.recovered, .unknown])
func anUnreadableSourceKeepsEverything(absent: AbsentRow) {
  var acknowledgments = seen(row())
  acknowledgments.reconcile(
    shown: [row("run 2", .failed)], healthy: ["sweep"], readable: false, absent: absent)
  #expect(acknowledgments == seen(row()))
}

@Test func aRowShownAsAProblemIsNotHealthyWhateverTheListSays() {
  var acknowledgments = seen(row())
  acknowledgments.reconcile(shown: [row()], healthy: ["sweep"], readable: true, absent: .recovered)
  #expect(acknowledgments.suppresses(row()))
}

@Test func anEntryOutlivesASecondRowSharingItsId() {
  var acknowledgments = seen(row("run 1"))
  acknowledgments.reconcile(
    shown: [row("run 2"), row("run 1")], readable: true, absent: .recovered)
  #expect(acknowledgments.suppresses(row("run 1")))
}

/// One thing that can happen to the row between two reads.
private enum Step: CaseIterable {
  case first, firstWorse, second, healthy, lost, undone, acknowledge

  /// The problem the row shows from this step on, nil when the step does not change it.
  var problem: Problem? {
    switch self {
    case .first: row("run 1", .attention)
    case .firstWorse: row("run 1", .failed)
    case .second: row("run 2", .attention)
    case .healthy, .lost, .undone, .acknowledge: nil
    }
  }
}

/// The rule stated plainly, to check the real one against: what the row was last
/// acknowledged as, until it changes, worsens, recovers, or is undone.
private struct Rule {
  var held: Problem?
  var current: Problem

  mutating func take(_ step: Step) {
    current = step.problem ?? current
    switch step {
    case .acknowledge: held = current
    case .undone, .healthy: held = nil
    case .lost: break
    case .first, .firstWorse, .second: held = isQuiet ? held : nil
    }
  }

  var isQuiet: Bool {
    guard let held else { return false }
    return held.cause == current.cause && current.light.rank >= held.light.rank
  }
}

@Test func everyShortHistoryFollowsTheRule() {
  let steps = Step.allCases
  for history in steps.flatMap({ one in steps.flatMap { two in steps.map { [one, two, $0] } } }) {
    var acknowledgments = seen(row("run 1", .attention))
    var rule = Rule(held: row("run 1", .attention), current: row("run 1", .attention))
    for step in history {
      rule.take(step)
      if step == .acknowledge { acknowledgments.acknowledge(rule.current) }
      if step == .undone { acknowledgments.undo("sweep") }
      acknowledgments.reconcile(
        shown: step == .healthy ? [] : [rule.current], readable: step != .lost,
        absent: .recovered)
      #expect(acknowledgments.suppresses(rule.current) == rule.isQuiet, "\(history)")
    }
  }
}
