import Testing

@testable import DockCore

@Test func aBoundedCacheKeepsWhatItHoldsWithinItsCapacity() {
  var cache = BoundedCache<Int>(capacity: 2)
  #expect(cache.value(for: "a") == nil)
  cache.store(1, for: "a")
  cache.store(2, for: "b")
  #expect(cache.value(for: "a") == 1)
  #expect(cache.value(for: "b") == 2)
}

@Test func aBoundedCacheDropsTheValueUsedLongestAgo() {
  var cache = BoundedCache<Int>(capacity: 2)
  cache.store(1, for: "a")
  cache.store(2, for: "b")
  // A read counts as a use, so "b" is now the oldest.
  #expect(cache.value(for: "a") == 1)
  cache.store(3, for: "c")
  #expect(cache.value(for: "b") == nil)
  #expect(cache.value(for: "a") == 1)
  #expect(cache.value(for: "c") == 3)
}

@Test func storingAKeyAgainReplacesItsValueAndDropsNothing() {
  var cache = BoundedCache<Int>(capacity: 2)
  cache.store(1, for: "a")
  cache.store(2, for: "b")
  cache.store(4, for: "a")
  #expect(cache.value(for: "a") == 4)
  #expect(cache.value(for: "b") == 2)
}

@Test func aBoundedCacheRemovesOneKeyAlone() {
  var cache = BoundedCache<Int>(capacity: 2)
  cache.store(1, for: "a")
  cache.store(2, for: "ab")
  cache.remove(key: "a")
  #expect(cache.value(for: "a") == nil)
  // The room it left is free again.
  cache.store(3, for: "c")
  #expect(cache.value(for: "ab") == 2)
  #expect(cache.value(for: "c") == 3)
}

@Test func aBoundedCacheRemovesByPrefix() {
  var cache = BoundedCache<Int>(capacity: 4)
  cache.store(1, for: "a\u{0}1")
  cache.store(2, for: "a\u{0}2")
  cache.store(3, for: "ab\u{0}1")
  cache.remove(prefix: "a\u{0}")
  #expect(cache.value(for: "a\u{0}1") == nil)
  #expect(cache.value(for: "a\u{0}2") == nil)
  #expect(cache.value(for: "ab\u{0}1") == 3)
}
