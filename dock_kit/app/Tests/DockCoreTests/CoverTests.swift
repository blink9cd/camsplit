import Foundation
import Testing

@testable import DockCore

// Which file in an item's folder is its cover: the manifest's names, in its order, matched
// without regard to case.

/// The cover object a status carries: `cover.jpg`, then `folder.jpg`, then the embedded
/// picture.
private let coverText = #"{"files": ["cover.jpg", "folder.jpg"], "embedded": true}"#

/// The cover above, decoded.
private func coverFixture() throws -> CoverSpec {
  try JSONDecoder().decode(CoverSpec.self, from: json(coverText))
}

@Test func coverDecodesFromTheStatus() throws {
  // The running fixture carries the cover the kit prints, the same object as coverText.
  let cover = try #require(try statusFixture("status-running.json").cover)
  #expect(cover == (try coverFixture()))
  #expect(cover.files == ["cover.jpg", "folder.jpg"])
  #expect(cover.embedded)
  #expect(CoverSpec.maxBytes == 20 * 1024 * 1024)
}

@Test func theCoversFlagsAreOffUnlessTheStatusSaysSo() throws {
  let plain = try coverFixture()
  #expect(!plain.rowThumbnail)
  #expect(!plain.showOnFinished)
  #expect(!plain.showSquareness)
  let flags: [(String, KeyPath<CoverSpec, Bool>)] = [
    ("row_thumbnail", \.rowThumbnail), ("show_on_finished", \.showOnFinished),
    ("show_squareness", \.showSquareness),
  ]
  for (key, _) in flags {
    let spec = try JSONDecoder().decode(
      CoverSpec.self, from: json(#"{"files": [], "embedded": false, "\#(key)": true}"#))
    #expect(flags.filter { spec[keyPath: $0.1] }.map(\.0) == [key])
  }
}

@Test func coverPicksTheFirstListedName() throws {
  let names = ["Folder.JPG", "cover.jpg"]
  #expect(CoverChoice.file(in: names, spec: try coverFixture()) == "cover.jpg")
}

@Test func coverIgnoresCase() throws {
  // The name comes back as the folder spells it, so it opens on a case-sensitive volume.
  let names = ["notes.txt", "FOLDER.jpg"]
  #expect(CoverChoice.file(in: names, spec: try coverFixture()) == "FOLDER.jpg")
}

@Test func coverWithNoMatchIsNil() throws {
  #expect(CoverChoice.file(in: ["front.png", "cover.jpeg"], spec: try coverFixture()) == nil)
  #expect(CoverChoice.file(in: [], spec: try coverFixture()) == nil)
}

@Test func aCoverNameWithASlashNeverMatches() throws {
  let spec = try JSONDecoder().decode(
    CoverSpec.self, from: json(#"{"files": ["art/cover.jpg", "cover.jpg"], "embedded": false}"#))
  #expect(!spec.embedded)
  #expect(CoverChoice.file(in: ["art/cover.jpg"], spec: spec) == nil)
  #expect(CoverChoice.file(in: ["art/cover.jpg", "Cover.jpg"], spec: spec) == "Cover.jpg")
}

// A cover read is shown only within the cap; the reader reads one byte past it, so an
// oversized file is known without reading it whole. An empty read is no picture at all.
@Test func aCoverWithinTheCapIsAdmitted() {
  #expect(CoverSpec.admits(byteCount: 1))
  #expect(CoverSpec.admits(byteCount: CoverSpec.maxBytes))
}

@Test func aCoverPastTheCapOrEmptyIsRefused() {
  #expect(!CoverSpec.admits(byteCount: CoverSpec.maxBytes + 1))
  #expect(!CoverSpec.admits(byteCount: 0))
}

/// A row naming *name*, as the record's track list gives it.
private func trackRow(_ name: String) -> TrackRow {
  TrackRow(id: 0, name: name, outcome: "written", tone: .done, details: [], reasons: [])
}

@Test func theEmbeddedTracksAreEveryRowJoinedToItsItemInOrder() {
  let rows = [trackRow("02 Tide Table.mp3"), trackRow("disc 2/01 Harbor Bell.mp3")]
  #expect(
    CoverChoice.embeddedTracks(item: "/music/Paper Lanterns", rows: rows) == [
      "/music/Paper Lanterns/02 Tide Table.mp3",
      "/music/Paper Lanterns/disc 2/01 Harbor Bell.mp3",
    ])
  #expect(CoverChoice.embeddedTracks(item: "/music/A", rows: []).isEmpty)
}

@Test func aTrackThatCouldLeaveTheItemOrHasNoNameIsPassedOver() {
  let rows = [
    trackRow("../B/01.mp3"), trackRow("/etc/hosts"), trackRow(TrackRecord.unavailable),
    trackRow(""), trackRow("04.mp3"),
  ]
  #expect(CoverChoice.embeddedTracks(item: "/music/A", rows: rows) == ["/music/A/04.mp3"])
}

// Which cover lookup the window asks for, and whether an answer still belongs to what the
// window shows: a lookup started for another run, or before the run's rows were read, is
// dropped when it ends.

@Test func aCoverIsAskedForOnlyForTheSelectedRunningRun() throws {
  let spec = try coverFixture()
  let rows = [trackRow("01 Harbor Bell.mp3")]
  let asked = CoverRequest.make(
    selection: "job-2", runningJobID: "job-2", item: "/music/A", spec: spec, rows: rows)
  #expect(
    asked
      == CoverRequest(
        jobID: "job-2", item: "/music/A", spec: spec,
        embeddedTracks: ["/music/A/01 Harbor Bell.mp3"]))
  #expect(
    CoverRequest.make(
      selection: "job-1", runningJobID: "job-2", item: "/music/A", spec: spec, rows: rows) == nil)
  #expect(
    CoverRequest.make(
      selection: nil, runningJobID: nil, item: "/music/A", spec: spec, rows: rows) == nil)
  #expect(
    CoverRequest.make(
      selection: "job-2", runningJobID: "job-2", item: nil, spec: spec, rows: rows) == nil)
  #expect(
    CoverRequest.make(
      selection: "job-2", runningJobID: "job-2", item: "/music/A", spec: nil, rows: rows) == nil)
}

@Test func aCoverAskedForBeforeTheRowsHasNoTracks() throws {
  let spec = try coverFixture()
  let asked = CoverRequest.make(
    selection: "job-2", runningJobID: "job-2", item: "/music/A", spec: spec, rows: [])
  #expect(asked == CoverRequest(jobID: "job-2", item: "/music/A", spec: spec, embeddedTracks: []))
}

@Test func aCoverIsShownOnlyForTheLookupAskedForLast() throws {
  let spec = try coverFixture()
  let current = CoverRequest(
    jobID: "job-2", item: "/music/B", spec: spec, embeddedTracks: ["/music/B/01.mp3"])
  #expect(current.isAnswered(current: current))
  // The previous run's lookup, one started before the rows were read, and one for a
  // selection that now shows no cover are all dropped.
  let otherRun = CoverRequest(
    jobID: "job-1", item: "/music/A", spec: spec, embeddedTracks: ["/music/A/01.mp3"])
  let beforeRows = CoverRequest(jobID: "job-2", item: "/music/B", spec: spec, embeddedTracks: [])
  #expect(!otherRun.isAnswered(current: current))
  #expect(!beforeRows.isAnswered(current: current))
  #expect(!current.isAnswered(current: nil))
  // A track later than the first counts too: its picture may be the cover.
  let renamedLater = CoverRequest(
    jobID: "job-2", item: "/music/B", spec: spec,
    embeddedTracks: ["/music/B/01.mp3", "/music/B/02.mp3"])
  #expect(!renamedLater.isAnswered(current: current))
}

@Test func aRequestHoldsEveryTrackOfItsRowsInOrder() throws {
  let spec = try coverFixture()
  let rows = [trackRow("01.mp3"), trackRow("02.mp3")]
  let asked = CoverRequest.make(
    selection: "job-2", runningJobID: "job-2", item: "/music/A", spec: spec, rows: rows)
  #expect(asked?.embeddedTracks == ["/music/A/01.mp3", "/music/A/02.mp3"])
}

// A cover is decoded no larger than ``CoverSpec/maxPixelSize`` on its longer side, so a
// small file declaring an enormous picture cannot make the app decode it whole; and a
// track is handed to AVFoundation only within ``CoverSpec/maxTrackBytes``.
@Test func theCoverDecodeCapCoversTheShownSideAndNoMore() {
  // The pane shows the cover at 64 points; a Retina screen draws that at twice the side.
  #expect(CoverSpec.maxPixelSize >= 64 * 2)
  #expect(CoverSpec.maxPixelSize <= 1024)
}

@Test func aTrackWithinTheBoundIsAdmitted() {
  #expect(CoverSpec.admitsTrack(byteCount: 1))
  #expect(CoverSpec.admitsTrack(byteCount: CoverSpec.maxTrackBytes))
}

@Test func aTrackPastTheBoundOrEmptyIsRefused() {
  #expect(!CoverSpec.admitsTrack(byteCount: CoverSpec.maxTrackBytes + 1))
  #expect(!CoverSpec.admitsTrack(byteCount: 0))
}

// A cover's declared raster is bounded before any decode, since a thumbnail can still
// expand the whole source. Real covers pass with room to spare.
@Test func aCoverWithinTheDeclaredRasterBoundIsAdmitted() {
  #expect(CoverSpec.admitsSource(width: 3_000, height: 3_000))
  #expect(CoverSpec.admitsSource(width: 7_500, height: 7_500))
  #expect(CoverSpec.admitsSource(width: 10_000, height: 10_000))
  #expect(CoverSpec.admitsSource(width: 1, height: CoverSpec.maxSourcePixels))
}

@Test func aCoverPastTheDeclaredRasterBoundOrWithoutASizeIsRefused() {
  #expect(!CoverSpec.admitsSource(width: 10_000, height: 10_001))
  #expect(!CoverSpec.admitsSource(width: 60_000, height: 60_000))
  #expect(!CoverSpec.admitsSource(width: Int.max, height: 2))
  #expect(!CoverSpec.admitsSource(width: nil, height: 100))
  #expect(!CoverSpec.admitsSource(width: 100, height: nil))
  #expect(!CoverSpec.admitsSource(width: 0, height: 100))
  #expect(!CoverSpec.admitsSource(width: 100, height: -1))
}
