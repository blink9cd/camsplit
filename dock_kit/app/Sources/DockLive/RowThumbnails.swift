// The covers beside the Done list's rows: one small picture per item, read when its row
// appears.
//
// Excluded from coverage as a real-host seam: it reads files through `CoverLoader`. Which
// file or track is the cover is DockCore's (`CoverChoice`); the reads, the bound on how many
// run at once, and what is kept are tested in `RowThumbnailsTests`.
import AppKit
import DockCore

/// Reads and keeps each item's thumbnail, a few items at a time, until the item is evicted
/// or ``capacity`` newer ones have taken its place.
@MainActor
final class RowThumbnails {
  /// The longer side a thumbnail is decoded to, in pixels: three times its 28 points.
  static let maxPixelSize = 96
  /// The most thumbnails kept: more than any window shows rows at once, at some 40 KB each.
  static let defaultCapacity = 128
  /// The most items read at once, so a fast scroll through a long history stays a short
  /// queue of reads and never a burst of them.
  static let defaultConcurrent = 3

  /// One item's read: its thumbnail, or nil when it has no cover.
  private struct Entry {
    let image: NSImage?
  }

  private var cache: BoundedCache<Entry>
  /// Each item's generation, bumped by ``evict(item:)``.
  private var generations = ItemGenerations()
  private let gate: LoadGate

  /// Thumbnails read *concurrent* at a time, at most *capacity* kept.
  init(
    capacity: Int = RowThumbnails.defaultCapacity,
    concurrent: Int = RowThumbnails.defaultConcurrent
  ) {
    cache = BoundedCache(capacity: capacity)
    gate = LoadGate(width: concurrent)
  }

  /// *item*'s cover, small; nil when it has none, or when the caller's task was canceled
  /// (its row scrolled away) before the read's turn came. *tracks* gives the files whose
  /// embedded pictures stand in for a missing cover file: reading a run's record for them
  /// costs far more than looking for a file, so it is asked only when that is needed.
  func thumbnail(
    item: String, spec: CoverSpec, tracks: () async -> [String]
  ) async -> NSImage? {
    if let cached = cache.value(for: item) { return cached.image }
    guard await gate.enter() else { return nil }
    defer { gate.leave() }
    // Another row of the same item may have read it while this one waited.
    if let cached = cache.value(for: item) { return cached.image }
    let generation = generations.current(item)
    var found = await CoverLoader.find(
      item: item, spec: spec, embeddedTracks: [], maxPixelSize: Self.maxPixelSize)
    if found.source == .appIcon, spec.embedded {
      found = await CoverLoader.find(
        item: item, spec: spec, embeddedTracks: await tracks(), maxPixelSize: Self.maxPixelSize)
    }
    let image = found.source == .appIcon ? nil : found.image
    if generations.admits(generation, item: item) { cache.store(Entry(image: image), for: item) }
    return image
  }

  /// Drop *item*'s thumbnail, so it is read again when next asked for, and any read of it
  /// still under way stores nothing.
  func evict(item: String) {
    generations.bump(item)
    cache.remove(key: item)
  }
}

/// Lets a set number of loads run at once and has the rest wait their turn, in order.
@MainActor
final class LoadGate {
  /// The turns not taken.
  private var free: Int
  /// Every load waiting, first come first; each resumes with whether it got its turn.
  private var waiting: [(id: UUID, turn: CheckedContinuation<Bool, Never>)] = []

  init(width: Int) {
    free = width
  }

  /// Wait for a turn; false, with no turn taken, when the caller's task was canceled first.
  /// Each true must be matched by one ``leave()``.
  func enter() async -> Bool {
    guard (try? Task.checkCancellation()) != nil else { return false }
    if free > 0 {
      free -= 1
      return true
    }
    let id = UUID()
    return await withTaskCancellationHandler {
      await withCheckedContinuation { waiting.append((id, $0)) }
    } onCancel: {
      // Runs on the main actor after the wait above has been listed, whichever came first.
      Task { @MainActor in self.abandon(id) }
    }
  }

  /// Give the turn to the first load waiting, or free it.
  func leave() {
    guard !waiting.isEmpty else {
      free += 1
      return
    }
    waiting.removeFirst().turn.resume(returning: true)
  }

  /// End the wait of the load *id*, when it still waits.
  private func abandon(_ id: UUID) {
    guard let index = waiting.firstIndex(where: { $0.id == id }) else { return }
    waiting.remove(at: index).turn.resume(returning: false)
  }
}
