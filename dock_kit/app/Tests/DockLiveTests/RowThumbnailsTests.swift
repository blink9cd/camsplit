import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// The Done list's thumbnails at the file system: small, read once per item, a few at a
// time, and bounded however long the history is.

/// A cover spec naming `cover.png`, with the embedded picture as its fallback or not.
private func rowSpec(embedded: Bool = false) throws -> CoverSpec {
  let text = #"{"files": ["cover.png"], "embedded": \#(embedded), "row_thumbnail": true}"#
  return try JSONDecoder().decode(CoverSpec.self, from: Data(text.utf8))
}

/// Counts the loads that asked for an item's tracks, and how many did so at once.
@MainActor
private final class TrackReads {
  private(set) var count = 0
  private(set) var most = 0
  private var active = 0
  /// While set, a read under way ends only when its task is canceled.
  var held = false

  /// No track, after a wait long enough for the other loads to overlap this one.
  func read() async -> [String] {
    count += 1
    active += 1
    most = max(most, active)
    repeat {
      try? await Task.sleep(for: .milliseconds(30))
    } while held && (try? Task.checkCancellation()) != nil
    active -= 1
    return []
  }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRowsThumbnailIsDecodedSmall() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try pngData(side: 1024).write(to: URL(filePath: item + "/cover.png"))
  let image = await RowThumbnails().thumbnail(item: item, spec: try rowSpec()) { [] }
  #expect(widestPixels(try #require(image)) == 96)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRowsThumbnailFallsBackToATracksPicture() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let track = item + "/02 Song.mp3"
  try mp3Data(picture: try pngData(side: 5)).write(to: URL(filePath: track))
  let thumbnails = RowThumbnails()
  let image = await thumbnails.thumbnail(item: item, spec: try rowSpec(embedded: true)) {
    [track]
  }
  #expect(widestPixels(try #require(image)) == 5)
}

// The record behind the tracks is read only when it is needed: no cover file, and a cover
// that asks for the tracks' pictures. No cover at all is remembered too.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aRowsTracksAreReadOnlyWhenNeededAndOnce() async throws {
  let scratch = try LiveScratch()
  let covered = try makeFolder("Covered", in: scratch)
  try pngData().write(to: URL(filePath: covered + "/cover.png"))
  let bare = try makeFolder("Bare", in: scratch)
  let reads = TrackReads()
  let thumbnails = RowThumbnails()
  _ = await thumbnails.thumbnail(
    item: covered, spec: try rowSpec(embedded: true), tracks: reads.read)
  _ = await thumbnails.thumbnail(item: bare, spec: try rowSpec(), tracks: reads.read)
  #expect(reads.count == 0)
  let other = try makeFolder("Other", in: scratch)
  for _ in 0..<2 {
    let image = await thumbnails.thumbnail(
      item: other, spec: try rowSpec(embedded: true), tracks: reads.read)
    #expect(image == nil)
  }
  #expect(reads.count == 1)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRowsThumbnailIsKeptUntilItsItemIsEvicted() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let file = URL(filePath: item + "/cover.png")
  try pngData(side: 2).write(to: file)
  let thumbnails = RowThumbnails()
  let load = { await thumbnails.thumbnail(item: item, spec: try rowSpec()) { [] } }
  #expect(widestPixels(try #require(try await load())) == 2)
  try pngData(side: 3).write(to: file)
  #expect(widestPixels(try #require(try await load())) == 2)
  thumbnails.evict(item: item)
  #expect(widestPixels(try #require(try await load())) == 3)
}

// A load under way when its item is evicted must not put the old picture back.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aThumbnailLoadOvertakenByAnEvictionIsNotKept() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let thumbnails = RowThumbnails()
  let overtaken = await thumbnails.thumbnail(item: item, spec: try rowSpec(embedded: true)) {
    thumbnails.evict(item: item)
    return []
  }
  #expect(overtaken == nil)
  try pngData().write(to: URL(filePath: item + "/cover.png"))
  let fresh = await thumbnails.thumbnail(item: item, spec: try rowSpec(embedded: true)) { [] }
  #expect(fresh != nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func onlyAFewThumbnailsLoadAtOnceAndEveryOneEnds() async throws {
  let scratch = try LiveScratch()
  let items = try (0..<12).map { try makeFolder("Album \($0)", in: scratch) }
  let spec = try rowSpec(embedded: true)
  let reads = TrackReads()
  let thumbnails = RowThumbnails(concurrent: 2)
  let loads = items.map { item in
    Task { _ = await thumbnails.thumbnail(item: item, spec: spec, tracks: reads.read) }
  }
  for load in loads { await load.value }
  #expect(reads.count == items.count)
  #expect(reads.most == 2)
}

// A row scrolled away before its turn gives the turn up and reads nothing, and the loads
// behind it still get theirs.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aRowScrolledAwayBeforeItsTurnReadsNothing() async throws {
  let scratch = try LiveScratch()
  let items = try (0..<3).map { try makeFolder("Album \($0)", in: scratch) }
  let spec = try rowSpec(embedded: true)
  let reads = TrackReads()
  let thumbnails = RowThumbnails(concurrent: 1)
  let start = { (item: String) in
    Task { _ = await thumbnails.thumbnail(item: item, spec: spec, tracks: reads.read) }
  }
  // The first load holds the one turn until the second, waiting for it, was canceled.
  reads.held = true
  let first = start(items[0])
  #expect(await eventually(within: 30) { reads.count == 1 })
  let scrolledAway = start(items[1])
  let last = start(items[2])
  try await Task.sleep(for: .milliseconds(100))
  scrolledAway.cancel()
  await scrolledAway.value
  #expect(reads.count == 1)
  reads.held = false
  await first.value
  await last.value
  #expect(reads.count == 2)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theThumbnailsKeptAreBounded() async throws {
  let scratch = try LiveScratch()
  let items = try ["A", "B"].map { try makeFolder($0, in: scratch) }
  let thumbnails = RowThumbnails(capacity: 1)
  for side in [2, 3] {
    for item in items {
      try pngData(side: side).write(to: URL(filePath: item + "/cover.png"))
      let image = await thumbnails.thumbnail(item: item, spec: try rowSpec()) { [] }
      #expect(widestPixels(try #require(image)) == side)
    }
  }
}
