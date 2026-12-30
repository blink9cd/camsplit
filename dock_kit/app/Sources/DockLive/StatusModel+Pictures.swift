// The picture strip's state: which pictures the selected finished row shows, read from
// the item's folder and its record's, and the caches dropped when a job of an item finishes.
//
// Excluded from coverage as a real-host seam: it reads files through `PictureLoader` and
// `CoverLoader`. Which pictures show, which file each shows, which items finished between
// two reads, and the `Current` lookup are DockCore's (`Pictures`, `CoverRequest`), and so is
// which kind of strip a row gets (`CoverPanelMode`).
import DockCore
import Foundation

extension StatusModel {
  /// Drop the cached covers and pictures of every item a job of which finished between
  /// *previous* and *current*, so `Current` is the new cover after a run replaced it.
  func evictFinished(previous: StatusDocument?, current: StatusDocument) {
    for item in Pictures.finishedItems(previous: previous, current: current) {
      covers.evict(item: item)
      pictures.evict(item: item)
      thumbnails.evict(item: item)
      thumbnailEpochs.bump(item)
    }
  }

  /// Hide the strip until it is loaded again.
  func clearPictures() {
    loadedPictures = nil
    picturesPending = false
    pictureStrip = nil
  }

  /// Load the strip of the selected run when it is a finished row with pictures to show
  /// (``Pictures/shown(for:)``), images its record names, or a cover the manifest wants on
  /// every finished row, else hide it; waits while ``tracks`` holds another run's
  /// rows, since loading the cover then calls this again. An unchanged strip is not read
  /// again; the key holds the item's newest finished job, so a new finish reads it again,
  /// and the record read it came from, so a record read again has its images read again.
  func loadPictures() {
    guard loadedRecord == tracksRecord else { return }
    guard let detail, let status, detail.record != nil else { return clearPictures() }
    let shown = Pictures.shown(for: detail)
    let media = recordedMedia(detail)
    // A run of no item (a global action's) has no cover to show or to miss.
    let everyRow = status.cover?.showOnFinished == true && !detail.item.isEmpty
    guard !shown.isEmpty || media != nil || everyRow else { return clearPictures() }
    var rows: [TrackRow] = []
    if case .rows(let read) = tracks { rows = read }
    let request = CoverRequest.current(detail: detail, spec: status.cover, rows: rows)
    let newest = Pictures.newestFinished(item: detail.item, in: status) ?? ""
    // Every track counts, since any of them may carry the cover.
    let parts = [
      detail.row.id, newest, loadedRecord ?? "", "\(shown)", "\(String(describing: media))",
    ]
    let key = (parts + (request?.embeddedTracks ?? [])).joined(separator: "\u{0}")
    guard key != loadedPictures else { return }
    loadedPictures = key
    picturesPending = true
    hold { [weak self] in
      guard let self else { return }
      let mode = await panelMode(
        shown, media: media, item: detail.item, cover: everyRow ? status.cover : nil)
      let content = await readStrip(mode, detail: detail, current: request)
      guard loadedPictures == key else { return }
      pictureStrip = content
      picturesPending = false
      showPane()
    }
  }

  /// Which strip shows: *shown*'s pictures when one of their files exists in *item*, else
  /// the record's *media*, else the item's cover alone where *cover* asks for it.
  private func panelMode(
    _ shown: [PictureInfo], media: MediaPaths?, item: String, cover: CoverSpec?
  ) async -> CoverPanelMode {
    let found = await Task.detached {
      Pictures.strip(shown: shown, item: item, exists: Self.regularFileExists)
    }.value
    return CoverPanelMode.finished(pictures: found, media: media, cover: cover)
  }

  /// Whether *path* is a regular file (not a directory or symlink), checked via `lstat`.
  private nonisolated static func regularFileExists(_ path: String) -> Bool {
    var info = stat()
    return lstat(path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFREG
  }

  /// The tiles *mode* asks for on *detail*'s row, each picture read as its kind is; nil
  /// for none. *current* is the lookup of the item's cover, nil when the manifest names no
  /// cover, which reads as `No cover`.
  private func readStrip(
    _ mode: CoverPanelMode, detail: RunDetail, current: CoverRequest?
  ) async -> PictureStripContent? {
    let squareness = status?.cover?.showSquareness == true
    var tiles: [StripTile] = []
    switch mode {
    case .none:
      return nil
    case .current:
      tiles = [.current(await currentCover(current), showSquareness: squareness)]
    case .pair(let media):
      for (side, label) in [
        (media.before, detail.media?.beforeLabel), (media.after, detail.media?.afterLabel),
      ] {
        tiles.append(
          await .media(
            side, label: label ?? "", from: pictures, recordDir: detail.recordDir,
            showSquareness: squareness))
      }
    case .unchanged(let side, let label):
      let tile = await StripTile.media(
        side, label: label, from: pictures, recordDir: detail.recordDir, showSquareness: squareness)
      tiles = [tile]
    case .strip(let before, let found):
      if let before {
        tiles.append(
          await .media(
            before, label: detail.media?.beforeLabel ?? "", from: pictures,
            recordDir: detail.recordDir,
            showSquareness: squareness))
      }
      tiles.append(.current(await currentCover(current), showSquareness: squareness))
      for each in found {
        let picture = await pictures.picture(path: each.path, item: detail.item)
        tiles.append(.picture(each.info, picture, showSquareness: squareness))
      }
    }
    return PictureStripContent(tiles: tiles, showsSquareness: squareness)
  }

  /// The item's cover at the strip's size, or nil when the manifest names none or none
  /// is found, which the strip shows as `No cover`.
  ///
  /// A run whose record gives no tracks takes them where the item's thumbnail does
  /// (``recordedTracks(of:)``), so the two agree; an app that asks for neither the thumbnail
  /// nor this cover on every finished row looks in the run's own tracks only.
  private func currentCover(_ request: CoverRequest?) async -> CoverLoader.Cover? {
    guard let request else { return nil }
    let spec = request.spec
    if let found = await stripCover(request, tracks: request.embeddedTracks) { return found }
    guard request.embeddedTracks.isEmpty, spec.embedded, spec.showOnFinished || spec.rowThumbnail
    else { return nil }
    let tracks = await recordedTracks(of: request.item)
    return tracks.isEmpty ? nil : await stripCover(request, tracks: tracks)
  }

  /// The cover *request* asks for at the strip's size, looked for in *tracks* after the
  /// listed files; nil when none is found.
  private func stripCover(_ request: CoverRequest, tracks: [String]) async -> CoverLoader.Cover? {
    let found = await covers.cover(
      item: request.item, spec: request.spec, embeddedTracks: tracks,
      maxPixelSize: Pictures.maxPixelSize)
    return found.source == .appIcon ? nil : found
  }
}
