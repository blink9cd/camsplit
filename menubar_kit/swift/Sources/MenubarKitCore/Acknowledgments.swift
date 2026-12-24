import Foundation

/// What a row missing from a source that was read means.
public enum AbsentRow: Sendable, Equatable {
  /// It recovered: a list that holds problems only, fresh and whole, dropped it.
  case recovered
  /// Nothing is known: the source may leave out a row for other reasons.
  case unknown
}

/// The problems the user has seen and has nothing to do about. One stays quiet while its row
/// fails for nothing but causes it was acknowledged for, at a light no worse. It returns when
/// a cause is added, the light gets worse, or the row recovered since. A passing extra cause
/// does not make the known failure new again, and a look that could not judge the row
/// (`unknown`) changes nothing: it says neither how bad a cause is nor that one has gone.
public struct Acknowledgments: Sendable, Equatable {
  /// One cause a row was acknowledged for.
  private struct Known: Sendable, Equatable {
    /// The cause; nil for a row that named none, which says nothing about one that names some.
    let cause: String?
    /// The light it was acknowledged at.
    let light: Light
  }

  /// What one row was acknowledged for, the cause acknowledged longest ago first. Never empty,
  /// and no cause is in it twice. The lights differ only where a row that could not be judged,
  /// or that remembers its causes, was acknowledged on top of what was known.
  private struct Entry: Sendable, Equatable {
    let all: [Known]

    /// Whether `row` fails for nothing new, at a light no worse than its causes were
    /// acknowledged at.
    func quiets(_ row: Problem) -> Bool {
      let known = known(in: row)
      return known.count == Self.causes(row).count && !Self.isWorse(row, than: known)
    }

    /// The causes left after `row`, a problem, was seen in this entry's place, each at its own
    /// light: all of them where one left out is only unseen. A new cause beside known ones may
    /// be what made the light worse.
    func settled(by row: Problem) -> Set<String?> {
      let known = known(in: row)
      let present = Set(known.map(\.cause))
      let everything = Set(all.map(\.cause))
      // The same failure got worse. That says nothing of what a sample left out.
      if known.count == Self.causes(row).count && Self.isWorse(row, than: known) {
        return row.remembersCauses ? everything.subtracting(present) : []
      }
      return row.remembersCauses || row.light == .unknown ? everything : present
    }

    /// The part of this entry that `row` still fails for.
    private func known(in row: Problem) -> [Known] {
      let causes = Self.causes(row)
      return all.filter { causes.contains($0.cause) }
    }

    /// Whether `row` was judged, and its light is worse than every light in `known`.
    private static func isWorse(_ row: Problem, than known: [Known]) -> Bool {
      row.light != .unknown && known.allSatisfy { row.light.rank < $0.light.rank }
    }

    /// `row`'s causes as an entry keeps them.
    private static func causes(_ row: Problem) -> Set<String?> {
      row.causes.isEmpty ? [nil] : Set(row.causes.map(Optional.some))
    }

    /// Everything in `all`, nil when that is nothing.
    init?(_ all: [Known]) {
      if all.isEmpty { return nil }
      self.all = all
    }

    /// `row` acknowledged as it stands, on top of `before`: its causes are now the newest, each
    /// at the worse of its lights. A row that remembers its causes keeps the newest
    /// `rememberedLimit`, but never fewer than it has now, or it would not go quiet.
    init(_ row: Problem, onTopOf before: [Known]) {
      let causes = Self.causes(row)
      var worse: [String?: Light] = [:]
      for known in before where known.light.rank < row.light.rank {
        worse[known.cause] = known.light
      }
      let sorted: [String?] = row.causes.isEmpty ? [nil] : row.causes.sorted()
      let newest = sorted.map { Known(cause: $0, light: worse[$0] ?? row.light) }
      let all = before.filter { !causes.contains($0.cause) } + newest
      let limit = row.remembersCauses ? max(rememberedLimit, newest.count) : all.count
      self.all = all.suffix(limit)
    }
  }

  /// The most causes kept for a row that remembers them (`Problem.remembersCauses`), which
  /// would otherwise only ever grow. The ones acknowledged longest ago go first.
  static let rememberedLimit = 500

  /// The acknowledged rows by id.
  private var entries: [String: Entry]

  /// Nothing acknowledged.
  public init() {
    entries = [:]
  }

  /// Whether nothing is acknowledged.
  public var isEmpty: Bool { entries.isEmpty }

  /// The causes the row named `id` is acknowledged for now, for reading only: ask `suppresses`
  /// whether it stays quiet. Empty when it is not acknowledged, or named no cause.
  public func causes(of id: String) -> Set<String> {
    Set(entries[id]?.all.compactMap(\.cause) ?? [])
  }

  /// Whether `problem` stays quiet: it is still a problem, and its row was acknowledged for
  /// each of its causes, and perhaps others since cleared, at a light as bad or worse. One that
  /// could not be judged (`unknown`) is quiet whatever light they were acknowledged at.
  public func suppresses(_ problem: Problem) -> Bool {
    guard problem.light.isProblem, let entry = entries[problem.id] else { return false }
    return entry.quiets(problem)
  }

  /// Acknowledge `problem` as it stands, in place of anything its row was acknowledged for
  /// before. A row that could not be judged (`unknown`) says nothing about the failure it had,
  /// and one that remembers its causes nothing about those it leaves out, so what was known is
  /// kept beside what it has now. A light that is no problem is left alone.
  public mutating func acknowledge(_ problem: Problem) {
    guard problem.light.isProblem else { return }
    var before: [Known] = []
    if problem.light == .unknown || problem.remembersCauses, let entry = entries[problem.id] {
      let left = entry.settled(by: problem)
      before = entry.all.filter { left.contains($0.cause) }
    }
    entries[problem.id] = Entry(problem, onTopOf: before)
  }

  /// Acknowledge every one of `problems`: Acknowledge all.
  public mutating func acknowledge(_ problems: [Problem]) {
    for problem in problems { acknowledge(problem) }
  }

  /// Bring the row named `id` back; harmless when it was not acknowledged.
  public mutating func undo(_ id: String) {
    entries[id] = nil
  }

  /// Drop what no longer holds, after each read of the tray's source.
  ///
  /// `shown` is every row now shown, acknowledged ones included. An entry is narrowed to the
  /// causes its row still has, so one that cleared and later returns is new. An added cause
  /// shows the row but leaves the known ones known. The entry is dropped when the same causes
  /// have a worse light, when the row has none of them, and when the light is `good`. A row
  /// that is `unknown` could not be judged, and one that is `off` or `waiting` has said
  /// nothing, so its entry is kept whole. A row that remembers its causes loses none for
  /// leaving them out, even at a `good` light: being named in `healthy` clears it, and a worse
  /// light clears the causes it then has. `healthy` names rows known to have recovered that are
  /// not in `shown`. `readable` is false when the source could not be read or was stale:
  /// nothing is known then, so nothing changes. `absent` says what a row in neither list means.
  /// A tray with several sources passes `.unknown` and names the recovered rows of each source
  /// it did read in `healthy`.
  public mutating func reconcile(
    shown: [Problem], healthy: Set<String> = [], readable: Bool, absent: AbsentRow
  ) {
    guard readable else { return }
    let rows = Dictionary(grouping: shown, by: \.id)
    var kept: [String: Entry] = [:]
    for (id, entry) in entries {
      if let mine = rows[id] {
        kept[id] = settled(entry, by: mine, isHealthy: healthy.contains(id))
      } else if absent == .unknown && !healthy.contains(id) {
        kept[id] = entry
      }
    }
    entries = kept
  }

  /// What `rows`, the rows `entry` is for, leave of it together; whole when one of them says
  /// nothing, and nil when none of them leaves any.
  private func settled(_ entry: Entry, by rows: [Problem], isHealthy: Bool) -> Entry? {
    if rows.contains(where: { Self.saysNothing($0, isHealthy: isHealthy) }) { return entry }
    let left = Set(rows.filter(\.light.isProblem).flatMap(entry.settled))
    return Entry(entry.all.filter { left.contains($0.cause) })
  }

  /// Whether `row` neither fails nor is known to be well. A clean sample proves nothing by
  /// itself, so a row that remembers its causes is well only when it is named healthy.
  private static func saysNothing(_ row: Problem, isHealthy: Bool) -> Bool {
    if row.light == .good { return row.remembersCauses && !isHealthy }
    return row.light == .off || row.light == .waiting
  }
}

// How acknowledgments are kept: each row's id, over its causes and its worst light's stored
// name, which is all there is when every cause has that light and is named. A cause at another
// light, and a row that named no cause beside ones that did, are kept under keys of their own,
// so an entry kept before those existed still reads back.
extension Acknowledgments {
  /// The key of an entry's list of causes, the one acknowledged longest ago first.
  private static let causesKey = "causes"
  /// The key of an entry's worst light, by its `Light.storedName`.
  private static let lightKey = "light"
  /// The key of the lights that differ from that one, by cause.
  private static let lightsKey = "lights"
  /// The key of the light of the unnamed cause, where the entry has named ones too.
  private static let unnamedKey = "unnamed"

  /// The form to keep: strings, and lists and dictionaries of them, fit for a property list or
  /// for JSON.
  public var stored: [String: [String: any Sendable]] {
    entries.mapValues { Self.fields($0.all) }
  }

  /// The kept form of one entry's causes, `all`.
  private static func fields(_ all: [Known]) -> [String: any Sendable] {
    let worst = Light.worst(all.map(\.light))
    let causes = all.compactMap(\.cause)
    var fields: [String: any Sendable] = [causesKey: causes]
    fields[lightKey] = worst?.storedName
    var others: [String: String] = [:]
    for known in all where known.light != worst {
      if let cause = known.cause { others[cause] = known.light.storedName }
    }
    if !others.isEmpty { fields[lightsKey] = others }
    if !causes.isEmpty, let unnamed = all.first(where: { $0.cause == nil }) {
      fields[unnamedKey] = unnamed.light.storedName
    }
    return fields
  }

  /// What `stored` gave, read back. Anything malformed, in any entry, reads as nothing
  /// acknowledged: a problem then shows again, which is the safe way to be wrong.
  public init(stored: Any?) {
    self.init()
    guard let raw = stored as? [String: [String: Any]] else { return }
    var entries: [String: Entry] = [:]
    for (id, fields) in raw {
      guard let entry = Self.entry(fields) else { return }
      entries[id] = entry
    }
    self.entries = entries
  }

  /// One entry from its kept form, nil when any part of it is malformed.
  private static func entry(_ fields: [String: Any]) -> Entry? {
    guard let causes = fields[causesKey] as? [String], let worst = light(fields[lightKey]),
      let names = (fields[lightsKey] ?? [String: String]()) as? [String: String]
    else { return nil }
    let others = names.compactMapValues(light)
    if others.count < names.count { return nil }
    var all: [Known] = []
    if let name = causes.isEmpty ? worst.storedName : fields[unnamedKey] {
      guard let unnamed = light(name) else { return nil }
      all.append(Known(cause: nil, light: unnamed))
    }
    var read: Set<String> = []
    for cause in causes where read.insert(cause).inserted {
      all.append(Known(cause: cause, light: others[cause] ?? worst))
    }
    return Entry(all)
  }

  /// The light kept as `name`, nil when it is no light's stored name.
  private static func light(_ name: Any?) -> Light? {
    (name as? String).flatMap(Light.init(storedName:))
  }
}

/// Where a tray keeps its acknowledgments between launches.
@MainActor
public protocol AcknowledgmentStore: AnyObject {
  /// What was kept; empty when nothing was, or when it cannot be read.
  func load() -> Acknowledgments
  /// Keep `acknowledgments` in place of what was kept before.
  func save(_ acknowledgments: Acknowledgments)
}

extension AcknowledgmentStore {
  /// Make `change` to `acknowledgments`, and keep the result only when it differs: a tray
  /// reconciles on every read, and most reads change nothing.
  public func update(
    _ acknowledgments: inout Acknowledgments, _ change: (inout Acknowledgments) -> Void
  ) {
    let before = acknowledgments
    change(&acknowledgments)
    if acknowledgments != before { save(acknowledgments) }
  }
}

/// Acknowledgments kept in a tray's `UserDefaults`. The defaults are the caller's to name,
/// so a test never reaches the real ones.
@MainActor
public final class UserDefaultsAcknowledgmentStore: AcknowledgmentStore {
  /// The key every tray keeps its acknowledgments under, unless it names another.
  public nonisolated static let defaultKey = "acknowledgedProblems"

  private let defaults: UserDefaults
  private let key: String

  /// A store in `defaults` under `key`.
  public init(defaults: UserDefaults, key: String = defaultKey) {
    self.defaults = defaults
    self.key = key
  }

  /// What was kept under the key; empty when it is missing or malformed.
  public func load() -> Acknowledgments {
    Acknowledgments(stored: defaults.object(forKey: key))
  }

  /// Keep `acknowledgments` under the key, or drop the key when there are none.
  public func save(_ acknowledgments: Acknowledgments) {
    if acknowledgments.isEmpty {
      defaults.removeObject(forKey: key)
    } else {
      defaults.set(acknowledgments.stored, forKey: key)
    }
  }
}
