import Testing

@testable import DockCore

// A read that began before its item was evicted must not put its old result back in the
// cache: each item's generation, taken when the read begins, is compared when it ends.

@Test func aReadWithNoEvictionMeanwhileIsKept() {
  let generations = ItemGenerations()
  let began = generations.current("/music/A")
  #expect(generations.admits(began, item: "/music/A"))
}

@Test func aReadSpanningAnEvictionOfItsItemIsDropped() {
  var generations = ItemGenerations()
  let began = generations.current("/music/A")
  generations.bump("/music/A")
  #expect(!generations.admits(began, item: "/music/A"))
  // A read begun after the eviction is kept.
  #expect(generations.admits(generations.current("/music/A"), item: "/music/A"))
}

@Test func anEvictionOfAnotherItemKeepsTheRead() {
  var generations = ItemGenerations()
  let began = generations.current("/music/A")
  generations.bump("/music/B")
  #expect(generations.admits(began, item: "/music/A"))
}
