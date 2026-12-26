// Reads the selected run's track or global-action record into ``StatusModel/tracks``.
import DockCore
import Foundation

extension StatusModel {
  /// Read the selected run's record into the track pane, off the main actor. A running
  /// run's record is read again on each progress line, so its table fills in as it goes.
  ///
  /// The cover is looked for only once the rows it takes its tracks from are this run's:
  /// right away when the run has no record, else when its record is read. The
  /// record is read through its action's own guide when it has one (``RunDetail/tracks``),
  /// and once more when the run ends, so a pending track reads not reached.
  func loadRecord() {
    guard let detail, let path = detail.recordPath, detail.usesRecord else {
      loadedRecord = nil
      tracksRecord = nil
      tracks = .none
      recordRead = nil
      loadCover()
      return
    }
    let running = selectionIsRunning
    let key = recordKey(detail, path: path)
    guard key != loadedRecord else { return }
    loadedRecord = key
    hold { [weak self] in
      // Global actions emitting `records/<job_id>.json` decode schema-1 `GlobalRecord` JSON.
      if detail.usesGlobalRecord {
        let decoded = await Task.detached {
          GlobalRecordDecode.decode(
            RecordFile.read(detail, maxBytes: GlobalRecordDecode.maxBytes) ?? Data())
        }.value
        guard let self, loadedRecord == key else { return }
        switch decoded {
        case .success(let record): tracks = .global(record)
        case .failure(let reason): tracks = .unavailable(reason.message)
        }
        recordRead = nil
        tracksRecord = key
        loadCover()
        showPane()
        return
      }
      // Read under the row's record base when it has one, else under its item.
      let read = await Task.detached {
        // A missing record, or one whose links lead out of its folder, reads as empty,
        // which DockCore reports as unavailable.
        TrackRecord.document(RecordFile.read(detail, maxBytes: TrackRecord.maxBytes) ?? Data())
      }.value
      guard let self, loadedRecord == key else { return }
      let rows = detail.tracks.map { spec in
        read.flatMap { TrackRecord.rows($0, spec: spec, running: running) }
      }
      switch rows {
      case .success(let rows): tracks = .rows(rows)
      case .failure(let reason): tracks = .unavailable(reason.message)
      case nil: tracks = .none
      }
      recordRead = ReadRecord(jobID: detail.row.id, document: try? read.get())
      tracksRecord = key
      loadCover()
      showPane()
    }
  }
}
