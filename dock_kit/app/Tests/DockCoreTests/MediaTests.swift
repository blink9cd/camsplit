import Foundation
import Testing

@testable import DockCore

// A run's before and after pictures: where the manifest says its record names them, what
// each side of the record holds, and which cover panel a finished row shows.

private let undoneJob = "00000001765180000012-00000012"
private let runJob = "00000001765180000009-00000009"

/// The media object a status carries, its labels the kit's own defaults.
private let mediaText =
  #"{"before": "media.before", "after": "media.after", "#
  + #""before_label": "Before", "after_label": "After"}"#

/// The media above, decoded.
private func mediaFixture() throws -> MediaSpec {
  try JSONDecoder().decode(MediaSpec.self, from: json(mediaText))
}

/// A run record's JSON *text*, read whole.
private func record(_ text: String) throws -> JSONValue {
  try TrackRecord.document(json(text)).get()
}

/// The sides *text*, a record's `media` value, gives under the media above.
private func sides(_ text: String) throws -> MediaPaths? {
  MediaPaths.extract(from: try record(#"{"media": \#(text)}"#), spec: try mediaFixture())
}

/// A cover section whose `show_on_finished` is *shown*.
private func cover(showOnFinished shown: Bool) throws -> CoverSpec {
  try JSONDecoder().decode(
    CoverSpec.self,
    from: json(#"{"files": [], "embedded": true, "show_on_finished": \#(shown)}"#))
}

/// The pictures fixture, with *top* as its top-level media and *run* as its run action's.
private func mediaStatus(top: String?, run: String?) throws -> StatusDocument {
  var text = try fixtureText("status-pictures.json")
  if let top {
    text = text.replacingOccurrences(of: #""format": 1,"#, with: #""format": 1, "media": \#(top),"#)
  }
  if let run {
    text = text.replacingOccurrences(
      of: #"{"name": "run","#, with: #"{"name": "run", "media": \#(run),"#)
  }
  return try StatusDecode.decode(json(text)).get()
}

@Test func mediaDecodesItsPathsAndLabels() throws {
  let media = try JSONDecoder().decode(
    MediaSpec.self,
    from: json(
      #"{"before": "undo.old", "after": "undo.new", "before_label": "Was", "after_label": "Now"}"#))
  #expect(media.before == "undo.old")
  #expect(media.after == "undo.new")
  #expect(media.beforeLabel == "Was")
  #expect(media.afterLabel == "Now")
}

@Test func aRowsMediaIsItsActionsOwnElseTheManifests() throws {
  let own = mediaText.replacingOccurrences(of: "media.", with: "undo_media.")
  let status = try mediaStatus(top: mediaText, run: own)
  let run = try #require(RunDetails.detail(jobID: runJob, in: status))
  #expect(run.media?.before == "undo_media.before")
  let undone = try #require(RunDetails.detail(jobID: undoneJob, in: status))
  #expect(undone.media == (try mediaFixture()))
}

@Test func aManifestWithoutMediaGivesNone() throws {
  let status = try statusFixture("status-pictures.json")
  #expect(status.media == nil)
  #expect(try #require(RunDetails.detail(jobID: runJob, in: status)).media == nil)
}

@Test func aRecordNamingBothSidesGivesBothFiles() throws {
  let paths = try sides(#"{"before": "before.jpg", "after": "sidecar/after.png"}"#)
  #expect(paths == MediaPaths(before: .file("before.jpg"), after: .file("sidecar/after.png")))
}

@Test func aNullSideIsNoCoverAndAMissingSideIsNotRecorded() throws {
  #expect(
    try sides(#"{"before": null, "after": "after.jpg"}"#)
      == MediaPaths(before: .noCover, after: .file("after.jpg")))
  #expect(try sides(#"{"after": null}"#) == MediaPaths(before: nil, after: .noCover))
  #expect(try sides(#"{"before": null}"#) == MediaPaths(before: .noCover, after: nil))
}

@Test func aRecordWithoutMediaRecordsNeitherSide() throws {
  let spec = try mediaFixture()
  // An older run's record has no media; null, an empty object or another type says no more.
  #expect(MediaPaths.extract(from: try record("{}"), spec: spec) == nil)
  for text in ["null", "{}", "[]", #""before.jpg""#, "7"] {
    #expect(try sides(text) == nil, "\(text)")
  }
  #expect(MediaPaths.extract(from: nil, spec: spec) == nil)
  #expect(MediaPaths.extract(from: try record(#"{"media": {"before": null}}"#), spec: nil) == nil)
}

// A side the record names but the window cannot read is said to be so: it is neither a file
// nor a claim that there was no cover.
@Test(
  arguments: [
    "7", "1e300", "true", "[]", "{}", #""""#, #""../out.jpg""#, #""/etc/hosts""#, #""a//b.jpg""#,
    #""a/../../b.jpg""#, #""a\u0000b.jpg""#,
  ])
func aSideThatIsNoPathInsideTheRecordsFolderIsUnreadable(text: String) throws {
  #expect(
    try sides(#"{"before": \#(text), "after": null}"#)
      == MediaPaths(before: .unreadable, after: .noCover))
}

@Test func aSidesFileIsReadUnderTheRecordsOwnFolder() throws {
  #expect(MediaSide.file("a/b.jpg").path(in: "/music/A/.run") == "/music/A/.run/a/b.jpg")
  #expect(MediaSide.noCover.path(in: "/music/A/.run") == nil)
  #expect(MediaSide.unreadable.path(in: "/music/A/.run") == nil)
}

// Which cover panel a finished row shows, first match first: its pending pictures, its
// recorded pair, its current cover when the manifest asks for one, or none.

private let picture = ShownFile(
  info: PictureInfo(label: "Found", files: ["found.jpg"], action: "use"),
  path: "/music/A/found.jpg")

@Test func pendingPicturesWinAndTakeTheRunsOwnBefore() throws {
  let media = MediaPaths(before: .file("before.jpg"), after: .file("after.jpg"))
  let asks = try cover(showOnFinished: true)
  #expect(
    CoverPanelMode.finished(pictures: [picture], media: media, cover: asks)
      == .strip(before: .file("before.jpg"), pictures: [picture]))
  // The run gave an item with no cover its first one: the record says so, and so does this.
  #expect(
    CoverPanelMode.finished(
      pictures: [picture], media: MediaPaths(before: .noCover, after: nil), cover: asks)
      == .strip(before: .noCover, pictures: [picture]))
  #expect(
    CoverPanelMode.finished(pictures: [picture], media: nil, cover: nil)
      == .strip(before: nil, pictures: [picture]))
}

@Test func aRecordedPairShowsWhenNoPictureIsPending() throws {
  let media = MediaPaths(before: .noCover, after: .file("after.jpg"))
  let asks = try cover(showOnFinished: true)
  #expect(CoverPanelMode.finished(pictures: nil, media: media, cover: asks) == .pair(media))
  #expect(CoverPanelMode.finished(pictures: [], media: media, cover: nil) == .pair(media))
}

@Test func theCurrentCoverShowsOnlyWhereTheManifestAsks() throws {
  let asks = try cover(showOnFinished: true)
  let silent = try cover(showOnFinished: false)
  #expect(CoverPanelMode.finished(pictures: nil, media: nil, cover: asks) == .current)
  #expect(CoverPanelMode.finished(pictures: nil, media: nil, cover: silent) == .none)
  #expect(CoverPanelMode.finished(pictures: nil, media: nil, cover: nil) == .none)
}

// A run that rewrote the file and left the picture alone names one file on both sides.
@Test func oneFileOnBothSidesIsAnUnchangedPictureOnlyWhereTheManifestLabelsIt() throws {
  let text = #"{"media": {"before": "after.jpg", "after": "after.jpg"}}"#
  let labels = #""before_label": "Before", "after_label": "After""#
  let plain = try JSONDecoder().decode(
    MediaSpec.self,
    from: json(#"{"before": "media.before", "after": "media.after", \#(labels)}"#))
  let labeled = try JSONDecoder().decode(
    MediaSpec.self,
    from: json(
      #"{"before": "media.before", "after": "media.after", \#(labels), "unchanged_label": "Same"}"#)
  )
  let same = try #require(MediaPaths.extract(from: try record(text), spec: labeled))
  let side = MediaSide.file("after.jpg")
  let pending = try cover(showOnFinished: true)
  #expect(
    CoverPanelMode.finished(pictures: nil, media: same, cover: pending)
      == .unchanged(side, label: "Same"))
  // Beside a pending picture the current cover already is that picture.
  #expect(
    CoverPanelMode.finished(pictures: [picture], media: same, cover: pending)
      == .strip(before: nil, pictures: [picture]))
  let pair = try #require(MediaPaths.extract(from: try record(text), spec: plain))
  #expect(CoverPanelMode.finished(pictures: nil, media: pair, cover: pending) == .pair(pair))
  for other in [
    #"{"media": {"before": "a.jpg", "after": "after.jpg"}}"#,
    #"{"media": {"before": null, "after": null}}"#,
  ] {
    let media = try #require(MediaPaths.extract(from: try record(other), spec: labeled))
    #expect(CoverPanelMode.finished(pictures: nil, media: media, cover: pending) == .pair(media))
  }
}
