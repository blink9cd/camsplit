import MenubarKitCore
import Testing

// A slow check keeps its last answer, and turns overdue only after `limitSeconds` without a
// good one. The clock here is a plain number each test passes in.

@Suite("Patience")
struct PatienceTests {
  /// An invented failure the check itself answered with.
  private struct Refused: Error, Equatable {}

  /// An arbitrary clock reading for a test to start from: only differences matter.
  private let start = 5000.0

  @Test("an answer is current")
  func answered() {
    var patience = Patience<String>()
    #expect(patience.answered("ok", at: start) == .current("ok"))
  }

  @Test("a slow check holds the last answer and says how old it is")
  func heldWithItsAge() {
    var patience = Patience<String>()
    _ = patience.answered("ok", at: start)
    #expect(patience.slow(at: start + 90) == .held("ok", ageSeconds: 90))
    #expect(patience.slow(at: start + 600) == .held("ok", ageSeconds: 600))
  }

  @Test("the default limit is one hour, and exactly one hour is overdue")
  func hourBoundary() {
    #expect(defaultPatienceSeconds == 3600)
    var patience = Patience<String>()
    _ = patience.answered("ok", at: start)
    #expect(patience.slow(at: start + 3599.5) == .held("ok", ageSeconds: 3599.5))
    #expect(patience.slow(at: start + 3600) == .overdue("ok", ageSeconds: 3600))
    #expect(patience.slow(at: start + 3700) == .overdue("ok", ageSeconds: 3700))
  }

  @Test("with no answer yet it waits, counting from the first slow one")
  func neverAnswered() {
    var patience = Patience<String>()
    #expect(patience.slow(at: start) == .waiting)
    #expect(patience.slow(at: start + 3599.5) == .waiting)
    #expect(patience.slow(at: start + 3600) == .overdue(nil, ageSeconds: 3600))
  }

  @Test("an answer after overdue is current, and the count starts again from it")
  func recovery() {
    var patience = Patience<String>()
    _ = patience.slow(at: start)
    #expect(patience.slow(at: start + 4000) == .overdue(nil, ageSeconds: 4000))
    #expect(patience.answered("back", at: start + 4100) == .current("back"))
    #expect(patience.slow(at: start + 4160) == .held("back", ageSeconds: 60))
    #expect(patience.slow(at: start + 7700) == .overdue("back", ageSeconds: 3600))
  }

  @Test("a failing answer is held as it is, never cleared or replaced by an older good one")
  func failureIsHeld() {
    var patience = Patience<Result<String, Refused>>()
    _ = patience.answered(.success("ok"), at: start)
    #expect(patience.answered(.failure(Refused()), at: start + 60) == .current(.failure(Refused())))
    #expect(patience.slow(at: start + 90) == .held(.failure(Refused()), ageSeconds: 30))
    #expect(patience.slow(at: start + 3660) == .overdue(.failure(Refused()), ageSeconds: 3600))
  }

  @Test("a newer answer replaces the one held")
  func newestAnswerIsHeld() {
    var patience = Patience<Int>()
    _ = patience.answered(1, at: start)
    _ = patience.answered(2, at: start + 10)
    #expect(patience.slow(at: start + 15) == .held(2, ageSeconds: 5))
  }

  @Test("a clock that moves back never lowers the age, and counting goes on from there")
  func clockMovesBack() {
    var patience = Patience<String>()
    _ = patience.answered("ok", at: start)
    #expect(patience.slow(at: start + 1800) == .held("ok", ageSeconds: 1800))
    #expect(patience.slow(at: start - 9000) == .held("ok", ageSeconds: 1800))
    #expect(patience.slow(at: start - 7200) == .overdue("ok", ageSeconds: 3600))
  }

  @Test("a clock that moves back right after an answer gives an age of zero, never less")
  func clockMovesBackAfterAnAnswer() {
    var patience = Patience<String>()
    _ = patience.answered("ok", at: start)
    #expect(patience.slow(at: start - 50) == .held("ok", ageSeconds: 0))
  }

  @Test("an answer on a clock that moved back is counted from its own reading")
  func answeredAfterTheClockMovedBack() {
    var patience = Patience<String>()
    _ = patience.answered("old", at: start)
    _ = patience.answered("new", at: start - 100)
    #expect(patience.slow(at: start - 40) == .held("new", ageSeconds: 60))
  }

  /// The clock a tray passes stops while the Mac sleeps, so a night asleep is no gap in the
  /// readings, and many short waking stretches still add up: a hung check cannot hide.
  @Test("awake stretches between sleeps add up to overdue at exactly one hour")
  func awakeTimeAddsUp() {
    var patience = Patience<String>()
    _ = patience.answered("ok", at: start)
    for stretch in 1...11 {
      let awake = Double(stretch) * 300
      #expect(patience.slow(at: start + awake) == .held("ok", ageSeconds: awake))
    }
    #expect(patience.slow(at: start + 3600) == .overdue("ok", ageSeconds: 3600))
  }

  @Test("a tray can pass its own limit")
  func ownLimit() {
    var patience = Patience<String>(limitSeconds: 30)
    _ = patience.answered("ok", at: start)
    #expect(patience.slow(at: start + 29) == .held("ok", ageSeconds: 29))
    #expect(patience.slow(at: start + 30) == .overdue("ok", ageSeconds: 30))
  }
}
