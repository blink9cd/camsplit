import Foundation

/// The finished runs the user has opened, which the Dock badge no longer counts. The app
/// keeps it in the state folder as `app-seen.json`: the job ids opened, and
/// `since`, the time the file was first made. A run that ended before `since` counts as
/// seen, so the first launch with the file shows no backlog of older runs.
public struct Seen: Equatable, Sendable {
  /// The file's name in the state folder.
  public static let fileName = "app-seen.json"
  /// The history `values` key a tool writes its summary's count of runs needing a look
  /// under; `dock_kit.md` documents it as the contract every tool's summary follows.
  public static let lookKey = "look"
  /// The most the file is read. Writing keeps it far under this (``maxUnlistedJobs``), so
  /// only a hand edit or damage passes it, and that reads as ``unreadable``.
  public static let maxBytes = 64 * 1024
  /// The most opened ids kept for runs the status does not list, beside every listed one.
  /// A job id takes 32 bytes in the file, so the window's 200 listed runs and these come to
  /// about 25 KiB, under half of ``maxBytes``. Past it the oldest go first: such a run, if
  /// it comes back into view, shows its mark again, which is safe, where a cliff is not.
  public static let maxUnlistedJobs = 600
  /// What a file that is there but cannot be read gives: no run opened, and a `since` of
  /// the epoch, before every run. A damaged file's `since` cannot be trusted or recovered
  /// (a read cut at the cap loses it, as keys are sorted and `jobs` comes first), and a
  /// `since` of now would cover every run, so each unread run would lose its mark and, as
  /// checked, be removed by Clear Checked and the age-out. Too many marks are
  /// safe: opening a run clears its mark.
  public static let unreadable = Seen(since: "1970-01-01T00:00:00Z", jobs: [])

  /// When the file was first made, ISO UTC, as the history writes its times.
  public let since: String
  /// The job ids opened, each still in the history file when last pruned.
  public let jobs: Set<String>

  public init(since: String, jobs: Set<String>) {
    self.since = since
    self.jobs = jobs
  }

  /// The file's shape on disk.
  private struct File: Codable {
    let since: String
    let jobs: [String]
  }

  /// A new file: since *now*, no job opened.
  public static func fresh(now: Date) -> Seen {
    Seen(since: now.formatted(.iso8601), jobs: [])
  }

  /// The file in *data*. A missing one (nil) starts fresh from *now*, so the first launch
  /// shows no backlog; an oversized or unreadable one, or one whose `since` is no time, is
  /// ``unreadable``, never fresh. One whose `since` is later than *now* keeps its jobs with
  /// ``unreadable``'s `since`, the epoch. The app writes `since` once, at *now*, so a later
  /// one comes from a clock stepped back, a hand edit, or damage, and it would cover every
  /// run by its time: each run needing a look would lose its mark and, as checked, be
  /// removed. The jobs are still runs the owner opened, so they keep their marks cleared.
  public static func read(_ data: Data?, now: Date) -> Seen {
    guard let data else { return fresh(now: now) }
    guard data.count <= maxBytes,
      let file = try? JSONDecoder().decode(File.self, from: data),
      let start = date(file.since)
    else { return unreadable }
    let since = start <= now ? file.since : unreadable.since
    return Seen(since: since, jobs: Set(file.jobs))
  }

  /// The file's whole content: compact JSON, keys and jobs sorted, so an unchanged file
  /// writes the same bytes.
  public var data: Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    let encoded = try? encoder.encode(File(since: since, jobs: jobs.sorted()))
    let body =
      encoded
      ?? Data()  // coverage: ignore: encoding strings and an array of strings cannot fail
    return body + Data("\n".utf8)
  }

  /// The file's path in the state folder *stateDir*.
  public static func path(stateDir: String) -> String {
    (stateDir as NSString).appendingPathComponent(fileName)
  }

  /// Whether *record* counts as opened: its job is listed, or it ended before ``since``. A
  /// run whose end cannot be read is never seen by its time, only by being opened.
  public func covers(_ record: HistoryRecord) -> Bool {
    if jobs.contains(record.jobID) { return true }
    guard let ended = Self.date(record.ended), let start = Self.date(since) else {
      return false
    }
    return ended < start
  }

  /// This file with the finished run *jobID* opened; unchanged, so not written, when
  /// *jobID* is nil, not finished, or already counts as opened. Its jobs are pruned to
  /// those *status* lists when it lists the whole history file. Otherwise a run past the
  /// rows shown is still in the file, and comes back into view once newer runs are
  /// cleared, so its mark is kept, for the newest ``maxUnlistedJobs`` such runs only.
  public func marking(_ jobID: String?, in status: StatusDocument) -> Seen {
    guard let jobID, let record = status.history.first(where: { $0.jobID == jobID }),
      !covers(record)
    else { return self }
    let listed = Set(status.history.map(\.jobID))
    let opened = jobs.union([jobID])
    let shown = opened.intersection(listed)
    guard !status.listsWholeHistory else { return Seen(since: since, jobs: shown) }
    // A job id begins with its 20-digit time, so the greatest ids are the newest runs.
    let unlisted = opened.subtracting(listed).sorted(by: >).prefix(Self.maxUnlistedJobs)
    return Seen(since: since, jobs: shown.union(unlisted))
  }

  /// Whether *record* needs a look: its summary's `look` above 0, or an exit other than 0.
  /// A run with no `look` value counts only when it failed. A stopped, refused, or timed
  /// out run's kit exit is below 0, so it counts too: it did not finish.
  public static func needsLook(_ record: HistoryRecord) -> Bool {
    record.exitCode != 0 || (record.values[lookKey].flatMap { Int($0) } ?? 0) > 0
  }

  /// Whether *record* needs a check: it needs a look (``needsLook(_:)``) and
  /// this file does not cover it. The badge counts these and the Done list marks them,
  /// through this one predicate, so the two never differ.
  public func needsCheck(_ record: HistoryRecord) -> Bool {
    Self.needsLook(record) && !covers(record)
  }

  /// *text* as a time, or nil when it is no ISO 8601 time.
  static func date(_ text: String) -> Date? {
    try? Date(text, strategy: .iso8601)
  }
}
