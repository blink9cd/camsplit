import AppKit
import DockCore
import Foundation
import Testing
import os

@testable import DockLive

// The cover loader at the file system: a listed file in the item's folder, read only when
// it is a regular file that is no link and stays in the item, else the app icon. Every
// file lives in a temporary folder of the test's own.

/// A cover spec naming `cover.png` and `folder.png`, with or without the embedded picture.
private func coverSpec(embedded: Bool = false) throws -> CoverSpec {
  let text = #"{"files": ["cover.png", "folder.png"], "embedded": \#(embedded)}"#
  return try JSONDecoder().decode(CoverSpec.self, from: Data(text.utf8))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderReadsAListedFile() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try pngData().write(to: URL(filePath: item).appending(path: "Cover.png"))
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .file("Cover.png"))
  #expect(cover.image.size.width > 0)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderRefusesALinkLeavingTheItem() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try pngData().write(to: URL(filePath: scratch.path("outside.png")))
  try FileManager.default.createSymbolicLink(
    atPath: item + "/cover.png", withDestinationPath: scratch.path("outside.png"))
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .appIcon)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderRefusesALinkEvenInsideTheItem() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try pngData().write(to: URL(filePath: item).appending(path: "art.png"))
  try FileManager.default.createSymbolicLink(
    atPath: item + "/cover.png", withDestinationPath: item + "/art.png")
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .appIcon)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderRefusesAPipeWithoutHanging() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  #expect(mkfifo(item + "/cover.png", 0o600) == 0)
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .appIcon)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderFallsBackToTheAppIcon() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try Data("not a picture".utf8).write(to: URL(filePath: item).appending(path: "cover.png"))
  // The embedded picture is tried, but the first track is not there.
  let cover = await CoverLoader().cover(
    item: item, spec: try coverSpec(embedded: true), embeddedTracks: [item + "/01 Missing.mp3"])
  #expect(cover.source == .appIcon)
  #expect(cover.image.size.width > 0)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderCachesEachItemsCover() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let cover = URL(filePath: item).appending(path: "cover.png")
  try pngData().write(to: cover)
  let loader = CoverLoader()
  let first = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  try FileManager.default.removeItem(at: cover)
  let second = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(first.source == .file("cover.png"))
  #expect(second.source == .file("cover.png"))
}

/// A load that ignores cancellation and never answers until the test lets it go, so the
/// race can end only by its timer.
private final class StuckLoad: Sendable {
  private let waiting = OSAllocatedUnfairLock<CheckedContinuation<Void, Never>?>(
    initialState: nil)

  /// Waits until ``release()``, deaf to cancellation, then answers nothing.
  func load() async -> Data? {
    await withCheckedContinuation { continuation in
      waiting.withLock { $0 = continuation }
    }
    return nil
  }

  /// Lets a waiting load end, so no task outlives the test.
  func release() {
    let held = waiting.withLock { state in
      defer { state = nil }
      return state
    }
    held?.resume()
  }
}

@Test(.timeLimit(.minutes(1)))
func theEmbeddedTimeoutAnswersWhileTheLoadIgnoresCancellation() async {
  let stuck = StuckLoad()
  let clock = ContinuousClock()
  let started = clock.now
  let answer = await CoverLoader.firstAnswer(within: 0.2) { await stuck.load() }
  let waited = clock.now - started
  stuck.release()
  #expect(answer == nil)
  #expect(waited < .seconds(5))
}

// A decompression bomb: a cover file far under the byte cap declaring a picture far past
// any shown size is decoded only to ``CoverSpec/maxPixelSize``.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderDecodesALargeCoverNoLargerThanTheCap() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let data = try pngData(side: 4096)
  #expect(CoverSpec.admits(byteCount: data.count))
  try data.write(to: URL(filePath: item).appending(path: "cover.png"))
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .file("cover.png"))
  #expect(widestPixels(cover.image) > 0)
  #expect(widestPixels(cover.image) <= CoverSpec.maxPixelSize)
}

// A track past ``CoverSpec/maxTrackBytes`` is never handed to AVFoundation, nor a link.
// The large file is sparse, so it takes no space on disk.
@Test(.timeLimit(.minutes(1)))
func aTrackPastTheBoundIsNotHandedToAVFoundation() throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let track = item + "/01 Long.flac"
  #expect(FileManager.default.createFile(atPath: track, contents: Data("x".utf8)))
  #expect(CoverLoader.admitsTrack(track, inside: item))
  #expect(truncate(track, off_t(CoverSpec.maxTrackBytes + 1)) == 0)
  #expect(!CoverLoader.admitsTrack(track, inside: item))
  let link = item + "/02 Link.flac"
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: track)
  #expect(!CoverLoader.admitsTrack(link, inside: item))
}

@Test(.timeLimit(.minutes(1)))
func theEmbeddedTimeoutPassesOnAnAnswerInTime() async {
  let answer = await CoverLoader.firstAnswer(within: 30) { Data("picture".utf8) }
  #expect(answer == Data("picture".utf8))
}

// A small cover file declaring a raster past ``CoverSpec/maxSourcePixels`` is refused
// before any decode, so the app icon shows.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderRefusesACoverDeclaringAHugeRaster() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let data = try blackPNGData(side: 12_000)
  #expect(CoverSpec.admits(byteCount: data.count))
  try data.write(to: URL(filePath: item).appending(path: "cover.png"))
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .appIcon)
}

// The same picture within the bound is shown, so the refusal above is the bound's.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderShowsTheSamePictureWithinTheBound() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  try blackPNGData(side: 2_000).write(to: URL(filePath: item).appending(path: "cover.png"))
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .file("cover.png"))
}

// The strip's `Current` picture: the same cover, decoded at the strip's size, with the
// pixels its header declares and the bytes its file holds for the caption under it.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderDecodesAtTheStripsSizeWhenAskedWithItsFacts() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let data = try pngData(side: 4096)
  try data.write(to: URL(filePath: item).appending(path: "cover.png"))
  let loader = CoverLoader()
  let header = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  let strip = await loader.cover(
    item: item, spec: try coverSpec(), embeddedTracks: [], maxPixelSize: Pictures.maxPixelSize)
  #expect(widestPixels(header.image) <= CoverSpec.maxPixelSize)
  #expect(widestPixels(strip.image) > CoverSpec.maxPixelSize)
  #expect(widestPixels(strip.image) <= Pictures.maxPixelSize)
  #expect(strip.width == 4096)
  #expect(strip.height == 4096)
  #expect(strip.bytes == data.count)
}

// The app icon stands for no cover: it has no facts to caption.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theAppIconHasNoFacts() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let cover = await CoverLoader().cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .appIcon)
  #expect(cover.width == nil && cover.height == nil && cover.bytes == nil)
}

// A finished job of the item drops its covers, so a replaced cover is read again.
@MainActor
@Test(.timeLimit(.minutes(1)))
func evictingAnItemReadsItsReplacedCoverAgain() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  let other = try makeFolder("Other", in: scratch)
  let cover = URL(filePath: item).appending(path: "cover.png")
  try pngData(side: 2).write(to: cover)
  try pngData(side: 2).write(to: URL(filePath: other).appending(path: "cover.png"))
  let loader = CoverLoader()
  _ = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  _ = await loader.cover(item: other, spec: try coverSpec(), embeddedTracks: [])
  try pngData(side: 3).write(to: cover)
  try pngData(side: 3).write(to: URL(filePath: other).appending(path: "cover.png"))
  let cached = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(widestPixels(cached.image) == 2)
  loader.evict(item: item)
  let fresh = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
  #expect(widestPixels(fresh.image) == 3)
  let untouched = await loader.cover(item: other, spec: try coverSpec(), embeddedTracks: [])
  #expect(widestPixels(untouched.image) == 2)
}

// A regular file item (such as one dropped track) finds its album's cover in its parent
// folder, while staying inside that folder.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderFindsACoverBesideAFileItem() async throws {
  let scratch = try LiveScratch()
  let album = try makeFolder("Album", in: scratch)
  let track = URL(filePath: album).appending(path: "01 Song.mp3")
  try Data("mp3".utf8).write(to: track)
  try pngData(side: 4).write(to: URL(filePath: album).appending(path: "cover.png"))
  let cover = await CoverLoader().cover(
    item: track.path(percentEncoded: false), spec: try coverSpec(), embeddedTracks: [])
  #expect(cover.source == .file("cover.png"))
}

/// An `Album` in *scratch* whose tracks hold *pictures* in order, nil for a bare track, and
/// the tracks' paths.
private func writeTracks(
  _ pictures: [Data?], in scratch: borrowing LiveScratch
) throws -> (item: String, tracks: [String]) {
  let item = try makeFolder("Album", in: scratch)
  let tracks = pictures.indices.map { item + "/0\($0 + 1) Song.mp3" }
  for (track, picture) in zip(tracks, pictures) {
    try mp3Data(picture: picture).write(to: URL(filePath: track))
  }
  return (item, tracks)
}

// A bare first track does not hide the picture a later one carries.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderFindsALaterTracksPicture() async throws {
  let scratch = try LiveScratch()
  let (item, tracks) = try writeTracks([nil, try pngData(side: 5)], in: scratch)
  let cover = await CoverLoader().cover(
    item: item, spec: try coverSpec(embedded: true), embeddedTracks: tracks)
  #expect(cover.source == .embedded)
  #expect(cover.width == 5)
}

// The first track carrying a picture wins; one whose picture cannot be shown is passed over.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderTriesTheTracksInOrder() async throws {
  let scratch = try LiveScratch()
  let broken = Data("not a picture".utf8)
  let (item, tracks) = try writeTracks(
    [broken, try pngData(side: 5), try pngData(side: 6)], in: scratch)
  let spec = try coverSpec(embedded: true)
  let loader = CoverLoader()
  #expect(await loader.cover(item: item, spec: spec, embeddedTracks: tracks).width == 5)
  // The whole list is the cache's key, so a change past the first track is looked up again.
  let changed = [tracks[0], tracks[2]]
  #expect(await loader.cover(item: item, spec: spec, embeddedTracks: changed).width == 6)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderReadsNoTrackUnlessTheCoverAsksForIt() async throws {
  let scratch = try LiveScratch()
  let (item, tracks) = try writeTracks([try pngData()], in: scratch)
  let cover = await CoverLoader().cover(
    item: item, spec: try coverSpec(), embeddedTracks: tracks)
  #expect(cover.source == .appIcon)
}

// The covers kept are bounded: past the bound the one used longest ago is read again.
@MainActor
@Test(.timeLimit(.minutes(1)))
func theCoverLoaderKeepsNoMoreCoversThanItsCapacity() async throws {
  let scratch = try LiveScratch()
  let items = try ["A", "B"].map { try makeFolder($0, in: scratch) }
  let loader = CoverLoader(capacity: 1)
  for side in [2, 3] {
    for item in items {
      try pngData(side: side).write(to: URL(filePath: item + "/cover.png"))
      let cover = await loader.cover(item: item, spec: try coverSpec(), embeddedTracks: [])
      #expect(cover.width == side)
    }
  }
}
