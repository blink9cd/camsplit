// The cover beside a running run's title, and the picture strip's `Current`: a file in the
// item's folder, the first embedded picture its tracks carry, or the app icon.
//
// Excluded from coverage as a real-host seam: it reads files through `CoverFile` and a
// track's picture through AVFoundation. Which file is the cover, which tracks are tried, and
// how large a picture may be are DockCore's (`CoverChoice`, `CoverSpec`), tested there.
import AVFoundation
import AppKit
import DockCore
import os

/// Finds and caches each item's cover. Every read is bounded by ``CoverSpec/maxBytes`` and
/// goes through ``CoverFile``, so a link, a pipe, or a file outside the item is never read.
@MainActor
final class CoverLoader {
  /// Where a cover came from.
  enum Source: Equatable {
    /// The file of that name in the item's folder.
    case file(String)
    /// The first embedded picture found among the tracks.
    case embedded
    /// No picture was found: the app's own icon.
    case appIcon
  }

  /// A cover, where it came from, and, for a picture found, the pixels its header
  /// declares and the bytes it holds, for the strip's caption; all nil for the app icon.
  struct Cover {
    let image: NSImage
    let source: Source
    var width: Int?
    var height: Int?
    var bytes: Int?
  }

  /// The longest the search for an embedded picture may take, every track tried counted,
  /// before the app icon is shown.
  static let embeddedTimeoutSeconds: Double = 5

  /// The most covers kept. A finished row may show one, at up to a megabyte each, so a walk
  /// down a long history would otherwise keep one for every item on it.
  static let defaultCapacity = 48

  /// Each cover found, by item, size, and tracks: a run's tracks are known only once its
  /// record is, so a cover found before that is looked for again after, as is one whose
  /// later tracks changed, any of which may carry the picture.
  private var cache: BoundedCache<Cover>
  /// Each item's generation, bumped by ``evict(item:)``.
  private var generations = ItemGenerations()

  /// A loader keeping at most *capacity* covers.
  init(capacity: Int = CoverLoader.defaultCapacity) {
    cache = BoundedCache(capacity: capacity)
  }

  /// *item*'s cover decoded no larger than *maxPixelSize* (the header's cap, or
  /// ``Pictures/maxPixelSize`` for the strip), found once and then cached until
  /// ``evict(item:)``.
  func cover(
    item: String, spec: CoverSpec, embeddedTracks: [String],
    maxPixelSize: Int = CoverSpec.maxPixelSize
  ) async -> Cover {
    let key =
      Self.key(item: item) + "\(maxPixelSize)\u{0}" + embeddedTracks.joined(separator: "\u{0}")
    if let cached = cache.value(for: key) { return cached }
    let generation = generations.current(item)
    let found = await Self.find(
      item: item, spec: spec, embeddedTracks: embeddedTracks, maxPixelSize: maxPixelSize)
    // An eviction while this lookup ran means the cover may have changed under it.
    if generations.admits(generation, item: item) { cache.store(found, for: key) }
    return found
  }

  /// Drop every cached cover of *item*, at every size, so it is looked for again when next
  /// asked for, and any lookup of it still under way stores nothing: the window does so
  /// whenever a job of the item finishes.
  func evict(item: String) {
    generations.bump(item)
    cache.remove(prefix: Self.key(item: item))
  }

  /// The cache key's start for *item*: a path never holds a NUL, so no other item's keys
  /// start with it.
  private static func key(item: String) -> String {
    item + "\u{0}"
  }

  /// The listed file, else the first embedded picture among *embeddedTracks* when the spec
  /// asks for it, else the icon; read anew, whatever is cached.
  static func find(
    item: String, spec: CoverSpec, embeddedTracks: [String], maxPixelSize: Int
  ) async -> Cover {
    let folder = CoverFile.folder(for: item)
    if let (data, name) = await fileData(item: folder, spec: spec),
      let found = await Thumbnail.decode(data, maxPixelSize: maxPixelSize)
    {
      return cover(found, source: .file(name), bytes: data.count)
    }
    if spec.embedded, !embeddedTracks.isEmpty,
      let data = await embeddedData(tracks: embeddedTracks, item: folder),
      let found = await Thumbnail.decode(data, maxPixelSize: maxPixelSize)
    {
      return cover(found, source: .embedded, bytes: data.count)
    }
    return Cover(image: NSApplication.shared.applicationIconImage, source: .appIcon)
  }

  /// The cover *thumbnail* from *source*, whose bytes number *bytes*.
  private static func cover(_ thumbnail: Thumbnail, source: Source, bytes: Int) -> Cover {
    Cover(
      image: thumbnail.image, source: source, width: thumbnail.width,
      height: thumbnail.height, bytes: bytes)
  }

  /// Whether the track *track* may be handed to AVFoundation: a regular file, no link,
  /// inside *item*, and within ``CoverSpec/maxTrackBytes``.
  nonisolated static func admitsTrack(_ track: String, inside item: String) -> Bool {
    guard let size = CoverFile.plainFileSize(track, inside: item) else { return false }
    return CoverSpec.admitsTrack(byteCount: size)
  }

  /// The listed cover file's bytes and name, read off the main actor; nil when no listed
  /// file is there, or the one there is refused or past the cap.
  nonisolated private static func fileData(item: String, spec: CoverSpec) async -> (Data, String)? {
    await Task.detached {
      guard let name = CoverChoice.file(in: CoverFile.names(in: item), spec: spec),
        let data = CoverFile.read(name: name, inside: item, maxBytes: CoverSpec.maxBytes),
        CoverSpec.admits(byteCount: data.count)
      else { return nil }
      return (data, name)
    }.value
  }

  /// The first embedded picture among *tracks*, in order, that can be shown: its track a
  /// plain file inside the item within ``CoverSpec/maxTrackBytes``, and the picture within
  /// both caps. A track without one is passed over. Nil when none has one, or past
  /// ``embeddedTimeoutSeconds`` over all of them.
  nonisolated private static func embeddedData(tracks: [String], item: String) async -> Data? {
    await firstAnswer(within: embeddedTimeoutSeconds) {
      for track in tracks {
        // Set once the timer has answered: nothing waits for the tracks left.
        guard (try? Task.checkCancellation()) != nil else { return nil }
        if admitsTrack(track, inside: item), let data = await artwork(of: track),
          Thumbnail.admits(data)
        {
          return data
        }
      }
      return nil
    }
  }

  /// The common artwork AVFoundation reads from *track*, within the cap, or nil.
  nonisolated private static func artwork(of track: String) async -> Data? {
    let asset = AVURLAsset(url: URL(filePath: track))
    guard let metadata = try? await asset.load(.commonMetadata) else { return nil }
    let items = AVMetadataItem.metadataItems(
      from: metadata, filteredByIdentifier: .commonIdentifierArtwork)
    guard let first = items.first, let data = try? await first.load(.dataValue),
      CoverSpec.admits(byteCount: data.count)
    else { return nil }
    return data
  }

  /// *work*'s answer, or nil when *seconds* pass before it answers.
  ///
  /// The work and the timer each run on an unstructured task, and the first to finish
  /// resumes the one continuation, and neither is ever awaited: a timer that wins cancels
  /// the work, and a timer that loses finds the answer given and does nothing. A task group
  /// would not do: it waits for every child, so a load deaf to cancellation, as
  /// AVFoundation's may be, would hold the window past the timeout.
  nonisolated static func firstAnswer(
    within seconds: Double, of work: @escaping @Sendable () async -> Data?
  ) async -> Data? {
    await withCheckedContinuation { continuation in
      let answer = AnswerOnce(continuation)
      let timerBox = OSAllocatedUnfairLock<Task<Void, Never>?>(initialState: nil)
      let worker = Task {
        let result = await work()
        if answer.resume(returning: result) {
          timerBox.withLock { $0 }?.cancel()
        }
      }
      let timer = Task {
        try? await Task.sleep(for: .seconds(seconds))
        if answer.resume(returning: nil) { worker.cancel() }
      }
      timerBox.withLock { $0 = timer }
      if answer.isResolved { timer.cancel() }
    }
  }
}

/// A continuation resumed at most once, by whichever racer answers first.
private final class AnswerOnce: Sendable {
  /// The continuation until it is resumed, then nil.
  private let waiting: OSAllocatedUnfairLock<CheckedContinuation<Data?, Never>?>

  init(_ continuation: CheckedContinuation<Data?, Never>) {
    waiting = OSAllocatedUnfairLock(initialState: continuation)
  }

  /// Whether the continuation has already been resumed.
  var isResolved: Bool {
    waiting.withLock { $0 == nil }
  }

  /// Resume with *value* unless already resumed; true when this call resumed it.
  @discardableResult
  func resume(returning value: Data?) -> Bool {
    let held = waiting.withLock { state in
      defer { state = nil }
      return state
    }
    held?.resume(returning: value)
    return held != nil
  }
}
