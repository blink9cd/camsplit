import Foundation
import Testing

@testable import DockCore

// The strip above the Done list: the running job and the waiting line, whatever the queue
// holds, so the Done list under it never shifts as jobs start, finish, or are removed.

/// The running fixture's one action, then a second, `sync`, labeled `Sync timing`.
private let twoActions =
  #"{"name": "run", "label": "Process", "confirm": null, "offer_when": null}, "#
  + #"{"name": "sync", "label": "Sync timing", "confirm": null, "offer_when": null}"#

/// The running fixture, its running job turned into *action* with *progress* and
/// *values*, each a JSON literal (`null` for none), and its manifest listing `sync` too.
private func runningStatus(
  action: String, progress: String, values: String = "null"
) throws -> StatusDocument {
  var text = try fixtureText("status-running.json")
  text = text.replacingOccurrences(
    of: #""progress_values": {"done": "4", "total": "11"}"#,
    with: "\"progress_values\": \(values)")
  text = text.replacingOccurrences(
    of: "\"action\": \"run\",\n    \"started\"",
    with: "\"action\": \"\(action)\",\n    \"started\"")
  text = text.replacingOccurrences(of: #""track 4 of 11""#, with: progress)
  text = text.replacingOccurrences(
    of: #"{"name": "run", "label": "Process", "confirm": null, "offer_when": null}"#,
    with: twoActions)
  return try StatusDecode.decode(json(text)).get()
}

@Test func theDefaultRunShowsItsProgressAlone() throws {
  let strip = Strip.make(try statusFixture("status-running.json"))
  let running = try #require(strip.running)
  #expect(running.id == "00000001765180000001-0b1c2d3e")
  #expect(running.title == "Quiet Harbor")
  #expect(running.line == "track 4 of 11")
  #expect(strip.runningText == "track 4 of 11")
}

@Test func anotherActionShowsItsLabelBeforeItsProgress() throws {
  let strip = Strip.make(try runningStatus(action: "sync", progress: #""track 2 of 6""#))
  #expect(strip.running?.line == "Sync timing: track 2 of 6")
}

@Test func beforeItsFirstProgressLineTheRunSaysRunning() throws {
  let run = Strip.make(try runningStatus(action: "run", progress: "null"))
  #expect(run.running?.line == "running")
  let sync = Strip.make(try runningStatus(action: "sync", progress: "null"))
  #expect(sync.running?.line == "Sync timing: running")
}

@Test func anActionTheManifestNoLongerListsIsNamedByItsName() throws {
  let strip = Strip.make(try runningStatus(action: "gone", progress: #""track 1 of 2""#))
  #expect(strip.running?.line == "gone: track 1 of 2")
}

@Test func oneWaitingJobReadsOneWaiting() throws {
  let strip = Strip.make(try statusFixture("status-running.json"))
  #expect(strip.waitingText == "1 waiting: Paper Lanterns")
  let paperLanterns = Strip.Waiting(
    id: "00000001765180000002-aaaa0001", title: "Paper Lanterns", label: "Process")
  #expect(strip.waiting == [paperLanterns])
}

@Test func twoWaitingJobsReadTwoWaitingInQueueOrder() throws {
  let strip = Strip.make(try statusFixture("status-waiting.json"))
  #expect(strip.waitingText == "2 waiting: Paper Lanterns and 1 more")
  #expect(strip.waiting.map(\.title) == ["Paper Lanterns", "Quiet Harbor"])
  // The waiting fixture's manifest lists no `sync`, so that job is named by its action.
  #expect(strip.waiting.map(\.label) == ["Process", "sync"])
  #expect(strip.running == nil)
  #expect(strip.runningText == Strip.idleText)
}

@Test func anIdleQueueSaysNothingRunningAndHasNoWaitingLine() throws {
  for strip in [Strip.make(try statusFixture("status-history.json")), Strip.make(nil)] {
    #expect(strip.running == nil)
    #expect(strip.runningText == "Nothing running")
    #expect(strip.waiting.isEmpty)
    #expect(strip.waitingText == nil)
  }
}

@Test func threeWaitingJobsNameTheFirstAndCountTheRest() throws {
  var text = try fixtureText("status-waiting.json")
  text = text.replacingOccurrences(
    of: #""action": "sync"}"#,
    with: #""action": "sync"},"#
      + #" {"job_id": "00000001765180000002-00000002", "item": "/music/Sample Album D","#
      + #" "action": "run"}"#)
  let strip = Strip.make(try StatusDecode.decode(json(text)).get())
  #expect(strip.waitingText == "3 waiting: Paper Lanterns and 2 more")
}

@Test func theStripIsHeadedNow() {
  #expect(Strip.heading == "Now")
}

@Test func theRunningJobsProgressGivesItsBar() throws {
  let running = try #require(Strip.make(try statusFixture("status-running.json")).running)
  #expect(running.progress == Strip.Progress(done: 4, total: 11))
  #expect(running.progress?.fraction == 4.0 / 11.0)
  let sync = Strip.make(
    try runningStatus(
      action: "sync", progress: #""track 2 of 6""#,
      values: #"{"done": "2", "total": "6"}"#))
  #expect(sync.running?.progress == Strip.Progress(done: 2, total: 6))
}

@Test func aProgressTextWithoutValuesDrawsNoBar() throws {
  // The bar reads the progress pattern's groups, never the text it was rendered to.
  let strip = Strip.make(try runningStatus(action: "run", progress: #""track 2 of 6""#))
  #expect(strip.running?.line == "track 2 of 6")
  #expect(strip.running?.progress == nil)
}

@Test func noBarBeforeTheFirstProgressLine() throws {
  let strip = Strip.make(try runningStatus(action: "run", progress: "null"))
  #expect(strip.running?.progress == nil)
}

@Test(
  arguments: [
    (["done": "2", "total": "6"], Strip.Progress(done: 2, total: 6)),
    (["done": "0", "total": "3", "file": "a.wav"], Strip.Progress(done: 0, total: 3)),
    (["done": "3", "total": "3"], Strip.Progress(done: 3, total: 3)),
    (
      ["done": "999999999", "total": "999999999"],
      Strip.Progress(done: 999_999_999, total: 999_999_999)
    ),
    (["total": "6"], nil),
    (["done": "2"], nil),
    (["done": "two", "total": "6"], nil),
    (["done": "2", "total": "six"], nil),
    (["done": "7", "total": "6"], nil),
    (["done": "0", "total": "0"], nil),
    (["done": "\u{0662}", "total": "6"], nil),
    (["done": "+2", "total": "6"], nil),
    (["done": "2 ", "total": "6"], nil),
    (["done": "", "total": "6"], nil),
    (["done": "2", "total": "1000000000"], nil),
    ([:], nil),
  ] as [([String: String], Strip.Progress?)])
func theProgressGroupsReadAsDoneOfTotalOrNot(
  values: [String: String], progress: Strip.Progress?
) {
  // `\u{0662}`, an Arabic-Indic two, is a digit to Unicode but not a count here.
  #expect(Strip.Progress.read(values) == progress)
}

@Test func noProgressGroupsReadAsNoBar() {
  #expect(Strip.Progress.read(nil) == nil)
}
