import Foundation
import Testing

@testable import MenubarKitCore

/// Defaults held in memory, so no test writes a preferences file on the host.
private final class MemoryDefaults: UserDefaults, @unchecked Sendable {
  var values: [String: Any] = [:]
  var writes = 0

  override func object(forKey key: String) -> Any? { values[key] }

  override func set(_ value: Any?, forKey key: String) {
    values[key] = value
    writes += 1
  }

  override func removeObject(forKey key: String) {
    values[key] = nil
    writes += 1
  }
}

private let failing = Problem(id: "sweep", cause: "run 1", light: .failed)

@Test(arguments: [Light.good, .attention, .failed, .unknown, .finding, .off, .waiting])
func aLightReadsBackFromItsStoredName(light: Light) {
  #expect(Light(storedName: light.storedName) == light)
}

@Test func theStoredNamesNeverChange() {
  // Written into every tray's preferences: renaming one would bring its rows back.
  #expect(
    [Light.failed, .attention, .unknown, .finding].map(\.storedName) == [
      "failed", "attention", "unknown", "finding",
    ])
  #expect(Light(storedName: "purple") == nil)
}

@Test func acknowledgmentsReadBackAsTheyWereStored() {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge([
    failing, Problem(id: "other", causes: [], light: .finding),
    Problem(id: "third", causes: ["b", "a"], light: .attention),
  ])
  #expect(Acknowledgments(stored: acknowledgments.stored) == acknowledgments)
  let third = acknowledgments.stored["third"]
  #expect(third?["causes"] as? [String] == ["a", "b"])
  #expect(third?["light"] as? String == "attention")
  #expect(PropertyListSerialization.propertyList(acknowledgments.stored, isValidFor: .binary))
}

@Test func anythingMalformedReadsAsEmpty() {
  let good: [String: Any] = ["causes": ["run 1"], "light": "failed"]
  let malformed: [Any?] = [
    nil, 7, "text", Data([1]), ["sweep": "attention"], [good],
    ["sweep": good, "other": ["causes": ["x"]]],
    ["sweep": good, "other": ["light": "failed"]],
    ["sweep": good, "other": ["causes": ["x"], "light": "purple"]],
    ["sweep": good, "other": ["causes": "x", "light": "failed"]],
    ["sweep": ["causes": ["x", 7], "light": "failed"]],
    ["sweep": ["causes": ["x"], "light": 7]],
  ]
  #expect(!Acknowledgments(stored: ["sweep": good]).isEmpty)
  for value in malformed {
    #expect(Acknowledgments(stored: value).isEmpty)
  }
}

@Test @MainActor func theStoreKeepsAcknowledgmentsUnderItsKey() throws {
  let defaults = try #require(MemoryDefaults(suiteName: nil))
  let store = UserDefaultsAcknowledgmentStore(defaults: defaults)
  #expect(store.load().isEmpty)
  var acknowledgments = store.load()
  acknowledgments.acknowledge(failing)
  store.save(acknowledgments)
  #expect(defaults.values.keys.sorted() == ["acknowledgedProblems"])
  #expect(store.load() == acknowledgments)
  #expect(UserDefaultsAcknowledgmentStore(defaults: defaults, key: "other").load().isEmpty)
  // An empty set leaves no key behind.
  store.save(Acknowledgments())
  #expect(defaults.values.isEmpty)
}

@Test @MainActor func anUpdateSavesOnlyAChange() throws {
  let defaults = try #require(MemoryDefaults(suiteName: nil))
  let store = UserDefaultsAcknowledgmentStore(defaults: defaults)
  var acknowledgments = store.load()
  store.update(&acknowledgments) { $0.acknowledge(failing) }
  #expect(acknowledgments.suppresses(failing) && defaults.writes == 1)
  store.update(&acknowledgments) {
    $0.reconcile(shown: [failing], readable: true, absent: .recovered)
  }
  #expect(defaults.writes == 1)
  store.update(&acknowledgments) { $0.undo("sweep") }
  #expect(store.load().isEmpty && defaults.writes == 2)
}
