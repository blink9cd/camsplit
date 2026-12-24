import Foundation
import Testing

@testable import DockCore

// Stop blocks for the running action's whole grace before its kill, so the app bounds the
// stop command at that grace plus the usual 30 s. A status without a grace gets the kit's
// default grace, 30 s. Status and remove keep the plain 30 s bound.

private let runningJob = "00000001765180000001-0b1c2d3e"
private let waitingJob = "00000001765180000002-aaaa0001"
private let finishedJob = "00000001765180000000-3fa2c91e"

/// The running fixture with `grace_seconds` set to *grace* on its running job, or left out.
private func runningStatus(grace: String?) throws -> StatusDocument {
  var text = try fixtureText("status-running.json")
  if let grace {
    text = text.replacingOccurrences(
      of: "\"progress\": \"track 4 of 11\"",
      with: "\"progress\": \"track 4 of 11\", \"grace_seconds\": \(grace)")
  }
  return try StatusDecode.decode(json(text)).get()
}

@Test(arguments: [("360", 390.0), ("30", 60.0), (nil, 60.0)] as [(String?, Double)])
func stopIsBoundByTheRunningActionsGrace(grace: String?, bound: Double) throws {
  let status = try runningStatus(grace: grace)
  let expected = grace.flatMap(Double.init)
  #expect(status.running?.graceSeconds == expected)
  let detail = try #require(RunDetails.detail(jobID: runningJob, in: status))
  let stop = try #require(detail.intents.first)
  #expect(stop == .stop(jobID: runningJob, graceSeconds: expected))
  #expect(stop.timeoutSeconds == bound)
}

@Test(arguments: [0, -5, Double.infinity, Double.nan])
func aGraceThatIsNotPositiveAndFiniteGetsTheDefault(grace: Double) {
  #expect(Commands.stopBound(graceSeconds: grace) == 60)
}

@Test func removeKeepsItsThirtySecondBound() throws {
  let status = try runningStatus(grace: "360")
  let waiting = try #require(RunDetails.detail(jobID: waitingJob, in: status))
  #expect(waiting.intents.map(\.timeoutSeconds) == [30])
  #expect(Commands.boundSeconds == 30)
  #expect(Commands.defaultGraceSeconds == 30)
}

@Test func onlyTheRunningJobsDetailCarriesTheGrace() throws {
  let status = try runningStatus(grace: "360")
  #expect(try #require(RunDetails.detail(jobID: runningJob, in: status)).graceSeconds == 360)
  #expect(try #require(RunDetails.detail(jobID: waitingJob, in: status)).graceSeconds == nil)
  #expect(try #require(RunDetails.detail(jobID: finishedJob, in: status)).graceSeconds == nil)
}

// The live layer resolves every link in the record's path and in its item's, then asks
// here whether the one still sits inside the other, part by part.
@Test(
  arguments: [
    ("/music/A/.tool/run/manifest.json", "/music/A"),
    ("/music/A/.tool/run/manifest.json", "/music/A/"),
    ("/r.json", "/"),
  ] as [(String, String)])
func aResolvedRecordInsideItsResolvedItemIsKept(path: String, folder: String) {
  #expect(RecordPath.isInside(path, folder: folder))
}

@Test(
  arguments: [
    ("/music/AB/.tool/manifest.json", "/music/A"),
    ("/outside/manifest.json", "/music/A"),
    ("/music/A", "/music/A"),
    ("/music/manifest.json", "/music/A"),
  ] as [(String, String)])
func aResolvedRecordOutsideItsResolvedItemIsRefused(path: String, folder: String) {
  #expect(!RecordPath.isInside(path, folder: folder))
}
