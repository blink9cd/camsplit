import Foundation

/// Each item's cache generation, so a read that was under way when its item was evicted
/// does not put its old result back. A loader takes the item's ``current(_:)`` as a read
/// begins, ``bump(_:)``s it on eviction, and stores the read's result only when
/// ``admits(_:item:)`` says the generation is unchanged.
public struct ItemGenerations: Sendable {
  /// Each evicted item's generation; an item never evicted is at 0.
  private var counts: [String: Int] = [:]

  public init() {}

  /// *item*'s generation now.
  public func current(_ item: String) -> Int {
    counts[item, default: 0]
  }

  /// Start a new generation of *item*: every read begun before this is dropped.
  public mutating func bump(_ item: String) {
    counts[item, default: 0] += 1
  }

  /// Whether a read of *item* begun at *generation* may store its result: no eviction of
  /// the item came since.
  public func admits(_ generation: Int, item: String) -> Bool {
    current(item) == generation
  }
}
