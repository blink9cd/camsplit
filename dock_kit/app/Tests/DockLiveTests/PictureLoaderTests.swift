import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// The picture loader at the file system: a picture in the item's folder, read only when
// every part of its path inside the item is no link, it is a regular file within the byte
// cap, and its header declares a raster within the bound; decoded no larger than the
// strip's cap, and read again once its item is evicted. Every file lives in a temporary
// folder of the test's own.

/// The picture at *relative* inside a fresh `Album` in *scratch*, written as *data*, and
/// the album's path.
private func writePicture(
  _ data: Data, at relative: String, in scratch: borrowing LiveScratch
) throws -> (item: String, path: String) {
  let item = try makeFolder("Album", in: scratch)
  let path = item + "/" + relative
  try FileManager.default.createDirectory(
    atPath: (path as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
  try data.write(to: URL(filePath: path))
  return (item, path)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderReadsAPictureInsideTheItem() async throws {
  let scratch = try LiveScratch()
  let data = try pngData(side: 3)
  let (item, path) = try writePicture(data, at: "art/front.png", in: scratch)
  let picture = try #require(await PictureLoader().picture(path: path, item: item))
  #expect(widestPixels(picture.image) == 3)
  #expect(picture.width == 3)
  #expect(picture.height == 3)
  #expect(picture.bytes == data.count)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAFolderLinkAlongThePath() async throws {
  let scratch = try LiveScratch()
  let outside = try makeFolder("Outside", in: scratch)
  try pngData().write(to: URL(filePath: outside).appending(path: "front.png"))
  let item = try makeFolder("Album", in: scratch)
  try FileManager.default.createSymbolicLink(atPath: item + "/art", withDestinationPath: outside)
  #expect(await PictureLoader().picture(path: item + "/art/front.png", item: item) == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesALinkEvenInsideTheItem() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(try pngData(), at: "real/front.png", in: scratch)
  try FileManager.default.createSymbolicLink(
    atPath: item + "/art", withDestinationPath: item + "/real")
  try FileManager.default.createSymbolicLink(atPath: item + "/front.png", withDestinationPath: path)
  let loader = PictureLoader()
  #expect(await loader.picture(path: item + "/art/front.png", item: item) == nil)
  #expect(await loader.picture(path: item + "/front.png", item: item) == nil)
  #expect(await loader.picture(path: path, item: item) != nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAPathOutsideTheItem() async throws {
  let scratch = try LiveScratch()
  let (item, _) = try writePicture(try pngData(), at: "front.png", in: scratch)
  try pngData().write(to: URL(filePath: scratch.path("outside.png")))
  let loader = PictureLoader()
  #expect(await loader.picture(path: scratch.path("outside.png"), item: item) == nil)
  #expect(await loader.picture(path: item + "/../outside.png", item: item) == nil)
  #expect(await loader.picture(path: item + "/missing.png", item: item) == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAPipeWithoutHanging() async throws {
  let scratch = try LiveScratch()
  let item = try makeFolder("Album", in: scratch)
  #expect(mkfifo(item + "/front.png", 0o600) == 0)
  #expect(await PictureLoader().picture(path: item + "/front.png", item: item) == nil)
}

// A file past ``CoverSpec/maxBytes`` is refused; it is sparse, so it takes no space.
@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAnOversizedFile() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(try pngData(), at: "front.png", in: scratch)
  #expect(truncate(path, off_t(CoverSpec.maxBytes + 1)) == 0)
  #expect(await PictureLoader().picture(path: path, item: item) == nil)
}

// A small file declaring a raster past ``CoverSpec/maxSourcePixels`` is refused before
// any decode, while the same picture within the bound is read.
@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAPictureDeclaringAHugeRaster() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(try blackPNGData(side: 12_000), at: "huge.png", in: scratch)
  #expect(await PictureLoader().picture(path: path, item: item) == nil)
  try blackPNGData(side: 2_000).write(to: URL(filePath: item + "/fits.png"))
  let fits = try #require(await PictureLoader().picture(path: item + "/fits.png", item: item))
  #expect(fits.width == 2_000)
}

// A picture far past the strip's size is decoded only to ``Pictures/maxPixelSize``, past
// the cover's own cap, while its caption reads the size its header declares.
@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderDecodesNoLargerThanTheStripsCap() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(try pngData(side: 4096), at: "front.png", in: scratch)
  let picture = try #require(await PictureLoader().picture(path: path, item: item))
  #expect(widestPixels(picture.image) > CoverSpec.maxPixelSize)
  #expect(widestPixels(picture.image) <= Pictures.maxPixelSize)
  #expect(picture.width == 4096)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func thePictureLoaderRefusesAFileThatIsNoPicture() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(Data("not a picture".utf8), at: "front.png", in: scratch)
  #expect(await PictureLoader().picture(path: path, item: item) == nil)
}

// Each picture is cached until its item is evicted, when a replaced file is read again;
// another item's stays cached.
@MainActor
@Test(.timeLimit(.minutes(1)))
func evictingAnItemReadsItsReplacedPictureAgain() async throws {
  let scratch = try LiveScratch()
  let (item, path) = try writePicture(try pngData(side: 2), at: "front.png", in: scratch)
  let other = try makeFolder("Other", in: scratch)
  try pngData(side: 2).write(to: URL(filePath: other + "/front.png"))
  let loader = PictureLoader()
  _ = await loader.picture(path: path, item: item)
  _ = await loader.picture(path: other + "/front.png", item: other)
  try pngData(side: 3).write(to: URL(filePath: path))
  try pngData(side: 3).write(to: URL(filePath: other + "/front.png"))
  #expect(await loader.picture(path: path, item: item)?.width == 2)
  loader.evict(item: item)
  #expect(await loader.picture(path: path, item: item)?.width == 3)
  #expect(await loader.picture(path: other + "/front.png", item: other)?.width == 2)
}
