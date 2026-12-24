import Testing

@testable import MenubarKitCore

/// A tray's own row: a name, and the problem it shows, if any.
private struct Row: Equatable, Sendable {
  let name: String
  let problem: Problem?

  init(_ name: String, _ light: Light?) {
    self.name = name
    self.problem = light.map { Problem(id: name, cause: "run 1", light: $0) }
  }
}

private let rows = [
  Row("fine", nil), Row("lead", .finding), Row("sweep", .failed), Row("green", .good),
  Row("page", .attention),
]

@Test func withNothingAcknowledgedEveryProblemIsActiveInItsOrder() {
  let split = ProblemSplit(rows, acknowledgments: Acknowledgments(), problem: \.problem)
  #expect(split.active.map(\.name) == ["lead", "sweep", "page"])
  #expect(split.acknowledged.isEmpty)
  #expect(split.activeProblems == split.active.compactMap(\.problem))
  #expect(split.count == 3 && split.worst == .failed)
  #expect(split.bar == BarState(count: "3", dot: .failed))
}

@Test func anAcknowledgedRowLeavesTheCountAndTheDot() {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(Problem(id: "sweep", cause: "run 1", light: .failed))
  let split = ProblemSplit(rows, acknowledgments: acknowledgments, problem: \.problem)
  #expect(split.active.map(\.name) == ["lead", "page"])
  #expect(split.acknowledged.map(\.name) == ["sweep"])
  #expect(split.bar == BarState(count: "2", dot: .attention))
}

@Test func withEveryProblemAcknowledgedTheBarIsClear() {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(rows.compactMap(\.problem))
  let split = ProblemSplit(rows, acknowledgments: acknowledgments, problem: \.problem)
  #expect(split.active.isEmpty && split.acknowledged.count == 3)
  #expect(split.worst == nil && split.bar == BarState(count: nil, dot: nil))
}

@Test func theProblemsOfSeveralSectionsMakeOneBar() {
  let problems = rows.compactMap(\.problem) + [Problem(id: "x", cause: "", light: .unknown)]
  let split = ProblemSplit(problems, acknowledgments: Acknowledgments())
  #expect(split.count == 4 && split.worst == .failed)
}

@Test(arguments: [(0, false), (1, false), (2, true), (3, true)])
func acknowledgeAllIsOfferedFromTwo(count: Int, offered: Bool) {
  let problems = (0..<count).map { Problem(id: "\($0)", cause: "", light: .attention) }
  let split = ProblemSplit(problems, acknowledgments: Acknowledgments())
  #expect(split.offersAcknowledgeAll == offered)
}
