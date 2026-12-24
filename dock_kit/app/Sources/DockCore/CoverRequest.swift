import Foundation

/// One cover lookup the window asked for: the selected running job, its item, the manifest's
/// cover section, and the tracks as the run's rows named them when asked.
///
/// A lookup ends after the selection may have moved on, or after the run's rows were read
/// again, so the window keeps the request it asked for last and shows an answer only when the
/// answer's request still is that one (``isAnswered(current:)``).
public struct CoverRequest: Equatable, Sendable {
  /// The selected job, running when the lookup was asked for.
  public let jobID: String
  /// The job's item folder.
  public let item: String
  /// The manifest's cover section.
  public let spec: CoverSpec
  /// The tracks whose embedded pictures are tried, in order, for a missing cover; none
  /// before the run's rows are read.
  public let embeddedTracks: [String]

  /// A request for these parts as they are.
  public init(jobID: String, item: String, spec: CoverSpec, embeddedTracks: [String]) {
    self.jobID = jobID
    self.item = item
    self.spec = spec
    self.embeddedTracks = embeddedTracks
  }

  /// The lookup for *selection*, or nil when no cover shows: the selection is not the
  /// running job, it has no item, or the manifest names no cover. *rows* are the selected
  /// run's rows as last read, so call this only once they are, never with another run's.
  public static func make(
    selection: String?, runningJobID: String?, item: String?, spec: CoverSpec?,
    rows: [TrackRow]
  ) -> CoverRequest? {
    guard let selection, selection == runningJobID, let item, let spec else { return nil }
    return CoverRequest(
      jobID: selection, item: item, spec: spec,
      embeddedTracks: CoverChoice.embeddedTracks(item: item, rows: rows))
  }

  /// The lookup for the picture strip's `Current` on *detail*'s finished row, or nil when
  /// the manifest names no cover (*spec*), so the strip says `No cover`. *rows* are the
  /// row's own, as for ``make(selection:runningJobID:item:spec:rows:)``.
  public static func current(detail: RunDetail, spec: CoverSpec?, rows: [TrackRow])
    -> CoverRequest?
  {
    guard let spec else { return nil }
    return CoverRequest(
      jobID: detail.row.id, item: detail.item, spec: spec,
      embeddedTracks: CoverChoice.embeddedTracks(item: detail.item, rows: rows))
  }

  /// Whether this lookup's answer is shown: only while it is still the *current* request,
  /// so a lookup for another run, or one asked for before the rows were read, is dropped.
  public func isAnswered(current: CoverRequest?) -> Bool {
    self == current
  }
}
