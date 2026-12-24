import Foundation
import Testing

@testable import DockCore

// The pictures an action shows on its finished rows, each over another action's button:
// which actions leave the fixed row for them, which pictures a row shows, which file each
// shows, and the size line under it.

private let undoneJob = "00000001765180000012-00000012"
private let erroredJob = "00000001765180000011-00000011"
private let runJob = "00000001765180000009-00000009"

/// The front picture the pictures fixture's undo declares.
private let front = PictureInfo(
  label: "Front", files: ["art/front.jpg", "cover.jpg"], action: "sync")

/// The pictures fixture's detail of *jobID*; a missing one fails the test.
private func detail(_ jobID: String, in status: StatusDocument? = nil) throws -> RunDetail {
  let status = try status ?? statusFixture("status-pictures.json")
  return try #require(RunDetails.detail(jobID: jobID, in: status))
}

@Test func thePicturedActionsAreEveryPicturesAction() throws {
  #expect(Pictures.pictured(try statusFixture("status-pictures.json").actions) == ["sync"])
  #expect(Pictures.pictured(try statusFixture("status-history.json").actions).isEmpty)
}

@Test func aFinishedRowOfTheDeclaringActionShowsThePicturesWhoseActionIsOffered() throws {
  #expect(Pictures.shown(for: try detail(undoneJob)) == [front])
}

@Test func aPictureWhoseActionIsNotOfferedIsNotShown() throws {
  // Job 11 is an undo whose sync rule fails: errors.
  #expect(Pictures.shown(for: try detail(erroredJob)).isEmpty)
}

@Test func aRowOfAnotherActionShowsNoPictures() throws {
  // Job 9 is a run: run declares none, though undo, which does, is offered on it.
  let run = try detail(runJob)
  #expect(run.offered.map(\.name) == ["undo"])
  #expect(Pictures.shown(for: run).isEmpty)
}

@Test func aRowWhoseActionTheManifestNoLongerListsShowsNoPictures() throws {
  let text = try fixtureText("status-pictures.json").replacingOccurrences(
    of: #""action": "undo",\#n     "exit_code": 0, "summary": "3 undone""#,
    with: #""action": "gone",\#n     "exit_code": 0, "summary": "3 undone""#)
  let status = try StatusDecode.decode(json(text)).get()
  #expect(status.history[0].action == "gone")
  #expect(Pictures.shown(for: try detail(undoneJob, in: status)).isEmpty)
}

@Test func thePictureIsTheFirstListedFileThatExists() {
  let both: Set = ["/music/A/art/front.jpg", "/music/A/cover.jpg"]
  #expect(Pictures.file(front, item: "/music/A", exists: both.contains) == "/music/A/art/front.jpg")
  let second: Set = ["/music/A/cover.jpg"]
  #expect(Pictures.file(front, item: "/music/A/", exists: second.contains) == "/music/A/cover.jpg")
  #expect(Pictures.file(front, item: "/music/A", exists: { _ in false }) == nil)
}

@Test func aFileThatCouldLeaveTheItemIsNeverAsked() {
  var asked: [String] = []
  let escaping = PictureInfo(label: "Out", files: ["../x.jpg", "/x.jpg", "a//b.jpg"], action: "s")
  let found = Pictures.file(escaping, item: "/music/A") { path in
    asked.append(path)
    return true
  }
  #expect(found == nil)
  #expect(asked.isEmpty)
}

@Test func theCaptionGivesPixelsAndKilobytesBelowAMegabyte() {
  #expect(Pictures.caption(width: 1400, height: 1400, bytes: 412_000) == "1400 × 1400 · 412 KB")
  #expect(Pictures.caption(width: 1, height: 2, bytes: 1023) == "1 × 2 · 1 KB")
  #expect(Pictures.caption(width: 1, height: 2, bytes: 1499) == "1 × 2 · 1 KB")
  #expect(Pictures.caption(width: 1, height: 2, bytes: 1500) == "1 × 2 · 2 KB")
  #expect(Pictures.caption(width: 1, height: 2, bytes: 999_999) == "1 × 2 · 1000 KB")
}

@Test func theCaptionGivesMegabytesWithOneDecimalFromOneMegabyte() {
  #expect(Pictures.caption(width: 3000, height: 3000, bytes: 1_000_000) == "3000 × 3000 · 1.0 MB")
  #expect(Pictures.caption(width: 3000, height: 3000, bytes: 4_440_000) == "3000 × 3000 · 4.4 MB")
}

@Test func theCaptionIsUnreadableWhenAnythingIsUnknown() {
  #expect(Pictures.caption(width: nil, height: 10, bytes: 10) == "unreadable")
  #expect(Pictures.caption(width: 10, height: nil, bytes: 10) == "unreadable")
  #expect(Pictures.caption(width: 10, height: 10, bytes: nil) == "unreadable")
}

// How far from square a picture is, as a whole percent of its shorter side.

@Test(
  arguments: [
    ([1000, 1000], "square"), ([7200, 7278], "1% off square"), ([7278, 7200], "1% off square"),
    ([1000, 1002], "<1% off square"), ([100_000, 100_499], "<1% off square"),
    // Halves round away from zero, never to even: 0.5, 1.5 and 2.5 percent.
    ([1000, 1005], "1% off square"), ([1000, 1015], "2% off square"),
    ([1000, 1025], "3% off square"),
    ([1000, 1024], "2% off square"), ([1, 3], "200% off square"),
  ] as [([Int], String)])
func squarenessIsAWholePercentOfTheShorterSide(sides: [Int], expected: String) {
  #expect(Pictures.squareness(width: sides[0], height: sides[1]) == expected)
}

@Test func squarenessOfAnySizeNeverTraps() {
  for (width, height) in [(0, 0), (0, 10), (10, 0), (-5, -5), (Int.min, Int.max)] {
    #expect(Pictures.squareness(width: width, height: height) == "unreadable")
  }
  #expect(Pictures.squareness(width: 1, height: Int.max).hasSuffix("% off square"))
  #expect(Pictures.squareness(width: Int.max, height: Int.max) == "square")
}

@Test func theCaptionEndsWithTheSquarenessOnlyWhenAsked() {
  #expect(
    Pictures.caption(width: 7200, height: 7278, bytes: 1_300_000, showSquareness: true)
      == "7200 × 7278 · 1.3 MB · 1% off square")
  #expect(
    Pictures.caption(width: 600, height: 600, bytes: 412_000, showSquareness: true)
      == "600 × 600 · 412 KB · square")
  #expect(
    Pictures.caption(width: 7200, height: 7278, bytes: 1_300_000, showSquareness: false)
      == "7200 × 7278 · 1.3 MB")
  #expect(
    Pictures.caption(width: nil, height: 7278, bytes: 1, showSquareness: true) == "unreadable")
}

// What the live strip reads from the core: each item's newest finished job, the items a
// status read finished a job of, the button under a picture, and the `Current` lookup.

@Test func theNewestFinishedJobOfAnItemIsItsFirstInTheHistory() throws {
  let status = try statusFixture("status-pictures.json")
  #expect(Pictures.newestFinished(item: "/music/Album A", in: status) == undoneJob)
  #expect(Pictures.newestFinished(item: "/music/Nowhere", in: status) == nil)
}

@Test func theItemsFinishedSinceTheLastReadAreThoseWhoseNewestJobChanged() throws {
  let previous = try statusFixture("status-pictures.json")
  #expect(Pictures.finishedItems(previous: nil, current: previous).isEmpty)
  #expect(Pictures.finishedItems(previous: previous, current: previous).isEmpty)
  // Album A's newest job is now job 13, and Album E's job 8 has left the rows asked for.
  let text = try fixtureText("status-pictures.json")
    .replacingOccurrences(of: undoneJob, with: "00000001765180000013-00000013")
    .replacingOccurrences(of: "/music/Album E", with: "/music/Album F")
  let current = try StatusDecode.decode(json(text)).get()
  #expect(
    Pictures.finishedItems(previous: previous, current: current)
      == ["/music/Album A", "/music/Album E", "/music/Album F"])
}

@Test func thePicturesButtonIsBuiltAsTheFixedRowBuildsAnActionsSlot() throws {
  let undone = try detail(undoneJob)
  let button = try #require(undone.button(for: front))
  #expect(button.title == "Sync timing")
  #expect(button.symbol == PaneButton.actionSymbol)
  #expect(button.isEnabled)
  #expect(button.intent == .perform(.action(undone.actions[2], item: "/music/Album A")))
  // On an undo row whose sync rule fails, the button grays with the rule's cause.
  #expect(try detail(erroredJob).button(for: front)?.disabledReason == "Fix the errors first")
  let gone = PictureInfo(label: "Gone", files: ["a.jpg"], action: "gone")
  #expect(undone.button(for: gone) == nil)
}

@Test func theFixedRowsActionSlotsAreTheSameButtonsAPictureGets() throws {
  let run = try detail(runJob)
  let undo = try #require(run.actions.first { $0.name == "undo" })
  #expect(run.buttons[1] == run.button(for: undo))
}

@Test func theCurrentCoverIsLookedUpForTheRowsItemWithItsFirstTrack() throws {
  let undone = try detail(undoneJob)
  let spec = try JSONDecoder().decode(
    CoverSpec.self, from: Data(#"{"files": ["cover.jpg"], "embedded": true}"#.utf8))
  #expect(CoverRequest.current(detail: undone, spec: nil, rows: []) == nil)
  let row = TrackRow(
    id: 0, name: "01 A.flac", outcome: "done", tone: .done, details: [], reasons: [])
  #expect(
    CoverRequest.current(detail: undone, spec: spec, rows: [row])
      == CoverRequest(
        jobID: undoneJob, item: "/music/Album A", spec: spec,
        embeddedTracks: ["/music/Album A/01 A.flac"]))
}

@Test func anItemWithAnOlderFinishedJobKeepsItsNewestAsItsNewest() throws {
  let previous = try statusFixture("status-pictures.json")
  // Job 8, the history's last, now names Album A too: job 12 stays Album A's newest.
  let text = try fixtureText("status-pictures.json")
    .replacingOccurrences(of: "/music/Album E", with: "/music/Album A")
  let current = try StatusDecode.decode(json(text)).get()
  #expect(Pictures.newestFinishedJobs(current)["/music/Album A"] == undoneJob)
  #expect(Pictures.finishedItems(previous: previous, current: current) == ["/music/Album E"])
}

// A manifest whose actions declare no pictures never shows a strip.
@Test func noRowOfAManifestWithoutPicturesShowsAny() throws {
  for name in ["status-history.json", "status-sync.json", "status-running.json"] {
    let status = try statusFixture(name)
    #expect(Pictures.pictured(status.actions).isEmpty, "\(name)")
    for row in Rows.rows(status) {
      #expect(Pictures.shown(for: try detail(row.id, in: status)).isEmpty, "\(name) \(row.id)")
    }
  }
}

// The strip's files: each shown picture whose file exists, in order, or none at all.

@Test func theStripKeepsEachPictureWhoseFileExistsInOrder() {
  let back = PictureInfo(label: "Back", files: ["back.jpg"], action: "sync")
  let gone = PictureInfo(label: "Gone", files: ["gone.jpg"], action: "sync")
  let there: Set = ["/music/A/back.jpg", "/music/A/cover.jpg"]
  let strip = Pictures.strip(shown: [back, gone, front], item: "/music/A", exists: there.contains)
  #expect(
    strip == [
      ShownFile(info: back, path: "/music/A/back.jpg"),
      ShownFile(info: front, path: "/music/A/cover.jpg"),
    ])
}

@Test func theStripIsHiddenWhenNoShownPicturesFileExists() {
  #expect(Pictures.strip(shown: [front], item: "/music/A", exists: { _ in false }) == nil)
  #expect(Pictures.strip(shown: [], item: "/music/A", exists: { _ in true }) == nil)
}
