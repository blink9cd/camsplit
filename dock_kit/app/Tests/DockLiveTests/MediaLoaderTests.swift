import AppKit
import DockCore
import Foundation
import Testing

@testable import DockLive

// The images a run's record names, at the file system: each is read only from inside the
// record's own folder, only when no part of its path below that folder is a link, and only
// when it is a regular file within the byte and raster bounds. Every file lives in a
// temporary folder of the test's own.

/// A run's folder, `Album/.runs/7`, in *scratch*, holding *data* at *relative*.
private func recordFolder(
  _ data: Data, at relative: String, in scratch: borrowing LiveScratch
) throws -> String {
  let folder = try makeFolder("Album/.runs/7", in: scratch)
  let path = folder + "/" + relative
  try FileManager.default.createDirectory(
    atPath: (path as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
  try data.write(to: URL(filePath: path))
  return folder
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImageIsReadFromItsOwnFolder() async throws {
  let scratch = try LiveScratch()
  let data = try pngData(side: 4096)
  let folder = try recordFolder(data, at: "art/before.png", in: scratch)
  let picture = try #require(
    await PictureLoader.recordMedia(path: folder + "/art/before.png", recordDir: folder))
  #expect(widestPixels(picture.image) == Pictures.maxPixelSize)
  #expect(picture.width == 4096)
  #expect(picture.bytes == data.count)
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImageOutsideItsFolderIsRefused() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try pngData(), at: "before.png", in: scratch)
  // Inside the item, which the item's own pictures may be, but not in the record's folder.
  let album = scratch.path("Album")
  try pngData().write(to: URL(filePath: album + "/cover.png"))
  try pngData().write(to: URL(filePath: scratch.path("outside.png")))
  for path in [
    album + "/cover.png", folder + "/../../cover.png", folder + "/../7/before.png",
    folder + "//before.png", scratch.path("outside.png"), folder + "/missing.png", folder,
  ] {
    #expect(await PictureLoader.recordMedia(path: path, recordDir: folder) == nil, "\(path)")
  }
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImageThatIsALinkIsRefused() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try pngData(), at: "before.png", in: scratch)
  try pngData().write(to: URL(filePath: scratch.path("outside.png")))
  for (name, target) in [
    ("inside-link.png", folder + "/before.png"), ("outside-link.png", scratch.path("outside.png")),
  ] {
    try FileManager.default.createSymbolicLink(
      atPath: folder + "/" + name, withDestinationPath: target)
    let picture = await PictureLoader.recordMedia(path: folder + "/" + name, recordDir: folder)
    #expect(picture == nil, "\(name)")
  }
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImageThroughALinkedFolderIsRefused() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try pngData(), at: "real/before.png", in: scratch)
  let outside = try makeFolder("Outside", in: scratch)
  try pngData().write(to: URL(filePath: outside + "/before.png"))
  for (name, target) in [("inside", folder + "/real"), ("outside", outside)] {
    try FileManager.default.createSymbolicLink(
      atPath: folder + "/" + name, withDestinationPath: target)
    let path = folder + "/\(name)/before.png"
    #expect(await PictureLoader.recordMedia(path: path, recordDir: folder) == nil, "\(name)")
  }
}

// The last guard, for a folder swapped for a link between the checks and the open: the
// resolved path is opened refusing a link anywhere along it, not only at its end.
@Test func theContainedReadsOpenRefusesALinkAnywhereAlongThePath() throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(Data("x".utf8), at: "real/file", in: scratch)
  let resolved = try #require(ItemURLs.canonicalPath(URL(filePath: folder)))
  try FileManager.default.createSymbolicLink(
    atPath: resolved + "/linked", withDestinationPath: resolved + "/real")
  let flags = RecordFile.containedFlags
  #expect(RecordFile.open(resolved + "/real/file", flags: flags, maxBytes: 9) != nil)
  #expect(RecordFile.open(resolved + "/linked/file", flags: flags, maxBytes: 9) == nil)
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImageThatIsNoRegularFileIsRefusedWithoutHanging() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try pngData(), at: "before.png", in: scratch)
  #expect(mkfifo(folder + "/pipe.png", 0o600) == 0)
  try FileManager.default.createDirectory(
    atPath: folder + "/folder.png", withIntermediateDirectories: false)
  for name in ["pipe.png", "folder.png"] {
    let picture = await PictureLoader.recordMedia(path: folder + "/" + name, recordDir: folder)
    #expect(picture == nil, "\(name)")
  }
}

@Test(.timeLimit(.minutes(1)))
func aRecordsImagePastEitherBoundIsRefused() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try blackPNGData(side: 12_000), at: "huge.png", in: scratch)
  #expect(await PictureLoader.recordMedia(path: folder + "/huge.png", recordDir: folder) == nil)
  // Sparse, so it takes no space on disk.
  try pngData().write(to: URL(filePath: folder + "/long.png"))
  #expect(truncate(folder + "/long.png", off_t(CoverSpec.maxBytes + 1)) == 0)
  #expect(await PictureLoader.recordMedia(path: folder + "/long.png", recordDir: folder) == nil)
}

/// The sides *json* records under `media`, read as the window reads them.
private func sides(_ json: String) throws -> MediaPaths? {
  let spec = try JSONDecoder().decode(
    MediaSpec.self,
    from: Data(
      #"{"before": "b", "after": "a", "before_label": "Before", "after_label": "After"}"#.utf8))
  return MediaPaths.extract(from: try TrackRecord.document(Data(json.utf8)).get(), spec: spec)
}

// What stands in a side's place says why there is no image: none recorded as there, one
// that could not be read, or a side the record does not name.
@MainActor
@Test(.timeLimit(.minutes(1)))
func aMissingAnUnreadableAndAnUnrecordedSideReadDifferently() async throws {
  let scratch = try LiveScratch()
  let folder = try recordFolder(try pngData(side: 3), at: "before.png", in: scratch)
  let loader = PictureLoader()
  let read = { (side: MediaSide?) in
    await StripTile.media(
      side, label: "Before", from: loader, recordDir: folder, showSquareness: true)
  }
  let shown = await read(try sides(#"{"b": "before.png"}"#)?.before)
  #expect(shown.image != nil)
  #expect(shown.caption == "3 × 3 · 0 KB · square")
  let none = await read(try sides(#"{"b": null}"#)?.before)
  #expect(none.image == nil && none.caption == nil)
  #expect(none.standIn == "No cover")
  for refused in [#"{"b": "missing.png"}"#, #"{"b": "../x.png"}"#, #"{"b": 3}"#] {
    let tile = await read(try sides(refused)?.before)
    #expect(tile.image == nil)
    #expect(tile.caption == "unreadable")
    #expect(tile.standIn != "No cover")
    #expect(tile.spoken == "Before: unreadable")
  }
  let unrecorded = await read(nil)
  #expect(unrecorded.standIn == "Not recorded")
}
