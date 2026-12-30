// What the selected run's record adds to its pane beside the track table: the run's notes
// and callouts, and its before and after images; and the Done list's thumbnails.
//
// Excluded from coverage as a real-host seam: it reads files through `PictureLoader` and
// `RowThumbnails`. Which callouts and notes show, and what a side of the media holds, are
// DockCore's (`Callouts`, `TrackRecord.runNotes`, `MediaSide`), tested there.
import AppKit
import DockCore

/// A run's record as last read, and the run whose it is.
struct ReadRecord {
  let jobID: String
  /// The record, or nil when it could not be read.
  let document: JSONValue?
}

extension StatusModel {
  /// The most runs of an item whose records are read for a track list (``recordedTracks(of:)``).
  private static let maxRecordsTried = 5

  /// What tells one read of *detail*'s record, at *path*, from another. The run itself: an
  /// undo and the run it undoes name one file, and each reads its own side of it. The newest
  /// finished run of the item, or of the same file, which may have rewritten it. And, while
  /// the run goes on, its progress line.
  func recordKey(_ detail: RunDetail, path: String) -> String {
    let writer = status?.history.first { run in
      if !detail.item.isEmpty, run.item == detail.item { return true }
      let named = run.record.flatMap {
        RecordPath.resolve(item: run.item, record: $0, base: run.recordBase)
      }
      return named == path
    }
    let progress = selectionIsRunning ? status?.running?.progress ?? "" : ""
    return [detail.row.id, path, writer?.jobID ?? "", progress, String(selectionIsRunning)]
      .joined(separator: "\u{0}")
  }

  /// The selected run's record, once read; nil before then, and never another run's.
  private var selectedRecord: JSONValue? {
    recordRead?.jobID == selection ? recordRead?.document : nil
  }

  /// The selected run's notes about the whole item, none until its record is read.
  var runNotes: [String] {
    guard let record = selectedRecord, let spec = detail?.tracks else { return [] }
    return TrackRecord.runNotes(record, spec: spec)
  }

  /// The selected run's whole-step error lines, none until its record is read.
  var runErrors: [String] {
    guard let record = selectedRecord, let spec = detail?.tracks else { return [] }
    return TrackRecord.runErrors(record, spec: spec)
  }

  /// What the selected run left to review: whole-step errors from its record ahead of its
  /// action's callouts. None until its record is read, so a line never shows its fallback
  /// first and its own words after.
  var callouts: [ShownCallout] {
    guard let detail, loadedRecord == tracksRecord else { return [] }
    return Callouts.forRunErrors(runErrors) + detail.callouts(loaded: selectedRecord)
  }

  /// The images the selected run's record names, or nil when it names none.
  func recordedMedia(_ detail: RunDetail) -> MediaPaths? {
    MediaPaths.extract(from: selectedRecord, spec: detail.media)
  }

  /// *item*'s thumbnail for its Done rows, or nil when the manifest asks for none or the
  /// item has no cover.
  func rowThumbnail(item: String) async -> NSImage? {
    guard let spec = status?.cover, spec.rowThumbnail, !item.isEmpty else { return nil }
    return await thumbnails.thumbnail(item: item, spec: spec) { [weak self] in
      await self?.recordedTracks(of: item) ?? []
    }
  }

  /// The item of each finished job, by job id, for the Done rows' thumbnails; none when
  /// the manifest asks for no thumbnails.
  var thumbnailItems: [String: String] {
    guard let status, status.cover?.rowThumbnail == true else { return [:] }
    return Dictionary(status.history.map { ($0.jobID, $0.item) }) { first, _ in first }
  }

  /// The tracks *item*'s newest finished run with a readable track list names, as files in
  /// the item; none when none of its newest ``maxRecordsTried`` runs with a record has one.
  func recordedTracks(of item: String) async -> [String] {
    guard let status else { return [] }
    let runs = status.history.lazy.filter { $0.item == item }
      .compactMap { RunDetails.detail(jobID: $0.jobID, in: status) }
      .filter { $0.recordPath != nil && $0.tracks != nil }
    let tried = Array(runs.prefix(Self.maxRecordsTried))
    return await Task.detached {
      let folder = CoverFile.folder(for: item)
      for run in tried {
        guard let spec = run.tracks,
          let data = RecordFile.read(run, maxBytes: TrackRecord.maxBytes),
          let rows = try? TrackRecord.rows(data, spec: spec).get()
        else { continue }
        let tracks = CoverChoice.embeddedTracks(item: folder, rows: rows)
        if !tracks.isEmpty { return tracks }
      }
      return []
    }.value
  }
}

extension RunDetail {
  /// Whether anything the pane shows is read from this run's record: its tracks, its images,
  /// or its action's callouts, which may name a field of it.
  var usesRecord: Bool {
    let declaring = actions.first { $0.name == row.action }
    return tracks != nil || media != nil || declaring?.callouts.isEmpty == false
      || usesGlobalRecord || (item.isEmpty && recordPath != nil)
  }
}
