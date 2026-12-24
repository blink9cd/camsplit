import Foundation

/// Values by key, no more of them than a capacity: past it, the value used longest ago is
/// dropped, so a window left open over a long history holds a bounded number of pictures.
public struct BoundedCache<Value> {
  /// The most values held.
  private let capacity: Int
  private var values: [String: Value] = [:]
  /// Every key held, the one used longest ago first.
  private var order: [String] = []

  public init(capacity: Int) {
    self.capacity = capacity
  }

  /// The value stored for *key*, now the last used; nil when none is held.
  public mutating func value(for key: String) -> Value? {
    guard let value = values[key] else { return nil }
    use(key)
    return value
  }

  /// Hold *value* for *key*, in place of any held before, dropping the value used longest
  /// ago when that is one too many.
  public mutating func store(_ value: Value, for key: String) {
    values[key] = value
    use(key)
    if order.count > capacity { values[order.removeFirst()] = nil }
  }

  /// Drop the value held for *key*, if any.
  public mutating func remove(key: String) {
    order.removeAll { $0 == key }
    values[key] = nil
  }

  /// Drop every value whose key starts with *prefix*.
  public mutating func remove(prefix: String) {
    order.removeAll { $0.hasPrefix(prefix) }
    values = values.filter { !$0.key.hasPrefix(prefix) }
  }

  /// Make *key* the last used.
  private mutating func use(_ key: String) {
    order.removeAll { $0 == key }
    order.append(key)
  }
}
