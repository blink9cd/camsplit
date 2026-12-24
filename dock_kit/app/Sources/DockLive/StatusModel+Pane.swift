// What the pane draws: one run's header, tracks, pictures, and notes, taken together and
// replaced together, so moving between runs is a single redraw.
//
// Excluded from coverage as a real-host seam: it gathers what the model read. When the pane
// moves on is DockCore's (`PaneSwap`), tested there; the gathering is tested in
// `ShownPaneTests`.
import DockCore

/// Everything the pane draws of one run.
struct ShownPane {
  /// The run, whose buttons act on it.
  var detail: RunDetail
  /// Its tracks, or why there are none.
  var tracks: TrackPane = .none
  /// Its cover, while it runs.
  var cover: CoverLoader.Cover?
  /// How far it has come, while it runs.
  var progress: PaneProgress?
  /// Its picture strip, or nil for none.
  var strip: PictureStripContent?
  /// What it left to review.
  var callouts: [ShownCallout] = []
  /// Its notes about the whole item.
  var notes: [String] = []
  /// Why it has no track list, or nil.
  var noTrackListText: String?
}

extension StatusModel {
  /// How long the last run's pane may stay up while the selected one is read.
  static let swapLimit: Duration = .seconds(1)

  /// Whether the pane shows the selected run. While it does not, its buttons do nothing: they
  /// are the last run's, and graying them for a moment would be a flicker of its own.
  var paneIsCurrent: Bool { shown?.detail.row.id == selection }

  /// Bring the pane up to date with the selected run, as ``PaneSwap`` says; *late* once it
  /// has been waited for long enough. Empties it when nothing listed is selected.
  func showPane(late: Bool = false) {
    guard let detail else {
      shown = nil
      return
    }
    let recordRead = loadedRecord == tracksRecord
    let next = PaneSwap.next(
      shown: shown?.detail.row.id, selection: detail.row.id, recordRead: recordRead,
      picturesRead: !picturesPending && !coverPending, late: late)
    switch next {
    case .keep: return
    case .header:
      var pane = shown ?? ShownPane(detail: detail)
      pane.detail = detail
      pane.progress = paneProgress(pane.tracks)
      shown = pane
    case .all:
      // Late, the track table may still hold the last run's rows.
      let own = recordRead ? tracks : .none
      // Reading the same run's pictures or cover again (a click away and straight back)
      // leaves the ones on show up until the new ones are in.
      let strip = picturesPending && paneIsCurrent ? shown?.strip : pictureStrip
      let cover = coverPending && paneIsCurrent ? shown?.cover : cover
      shown = ShownPane(
        detail: detail, tracks: own, cover: cover, progress: paneProgress(own),
        strip: strip, callouts: callouts, notes: runNotes,
        noTrackListText: noTrackListText)
    }
  }

  /// Start the wait for the run now selected, ending any wait for an earlier selection.
  func limitSwap() {
    swapWait += 1
    guard selection != nil, !paneIsCurrent else { return }
    let (wait, limit) = (swapWait, swapLimit)
    hold { [weak self] in
      try? await Task.sleep(for: limit)
      self?.endSwapWait(wait)
    }
  }

  /// The wait numbered *wait* is over: show the selected run with what it has, unless it is on
  /// show already or was selected since, by a click away and back, and has a wait of its own.
  func endSwapWait(_ wait: Int) {
    guard wait == swapWait, !paneIsCurrent else { return }
    showPane(late: true)
  }

  /// Whether a button drawn on *detail* may act: only while that is the run selected.
  func takesPress(on detail: RunDetail) -> Bool { detail.row.id == selection }

  /// The running run's progress bar over its rows in *tracks*, or nil for none.
  private func paneProgress(_ tracks: TrackPane) -> PaneProgress? {
    guard selectionIsRunning, case .rows(let rows) = tracks else { return nil }
    return PaneProgress.of(rows, values: status?.running?.progressValues)
  }

  /// Find the running run's cover when it is selected and the manifest names one; any
  /// other selection shows none. Call it only once ``tracks`` holds the selected run's
  /// rows, as the picture strip, loaded here too, needs. A lookup that ends after a newer
  /// one was asked for is dropped.
  func loadCover() {
    loadPictures()
    var rows: [TrackRow] = []
    if case .rows(let shown) = tracks { rows = shown }
    let request = CoverRequest.make(
      selection: selection, runningJobID: status?.running?.jobID,
      item: detail.flatMap { $0.item.isEmpty ? nil : CoverFile.folder(for: $0.item) },
      spec: status?.cover, rows: rows)
    coverRequest = request
    coverPending = request != nil
    guard let request else {
      cover = nil
      return
    }
    hold { [weak self] in
      guard let self else { return }
      let found = await covers.cover(
        item: request.item, spec: request.spec, embeddedTracks: request.embeddedTracks)
      guard request.isAnswered(current: coverRequest) else { return }
      cover = found
      coverPending = false
      showPane()
    }
  }
}
