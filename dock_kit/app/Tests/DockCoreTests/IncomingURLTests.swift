import Foundation
import Testing

@testable import DockCore

// What reaches the app through its Apple event handlers: dropped files and folders, or the
// runner's `<scheme>://finished/<job id>` hand-off. Anything else is ignored.

private let goodID = "00000001765180000000-3fa2c91e"

/// A URL from a literal that is known to parse.
private func url(_ text: String) throws -> URL {
  try #require(URL(string: text))
}

// A URL Apple event carries its URL as text; the delegate hands that text here.
@Test func anAppleEventsURLTextBecomesOneURL() throws {
  let text = "example-tool-dock://finished/\(goodID)"
  #expect(IncomingURL.urls(fromEventText: text) == [try url(text)])
  let result = IncomingURL.classify(
    IncomingURL.urls(fromEventText: text), settings: try settingsFixture())
  #expect(result == .finished(jobID: goodID))
}

@Test(arguments: [nil, "", "not a url with spaces"] as [String?])
func anAppleEventWithNoUsableURLTextGivesNothing(text: String?) {
  #expect(IncomingURL.urls(fromEventText: text).isEmpty)
}

// A Dock drop's open-documents event carries file URLs; the delegate hands their text here.
@Test func anOpenDocumentsEventsFileURLsBecomeURLsInOrder() throws {
  let texts: [String?] = ["file:///Music/A/", nil, "https://example.com/", "file:///Music/B/"]
  #expect(
    IncomingURL.urls(fromFileURLTexts: texts) == [
      try url("file:///Music/A/"), try url("file:///Music/B/"),
    ])
  let result = IncomingURL.classify(
    IncomingURL.urls(fromFileURLTexts: texts), settings: try settingsFixture())
  #expect(result == .items([try url("file:///Music/A/"), try url("file:///Music/B/")]))
}

@Test func anOpenDocumentsEventWithNoFileURLGivesNothing() {
  #expect(IncomingURL.urls(fromFileURLTexts: []).isEmpty)
  #expect(IncomingURL.urls(fromFileURLTexts: [nil, "", "not a url"]).isEmpty)
}

@Test func aFinishedURLInTheAppsSchemeNamesItsJob() throws {
  let result = IncomingURL.classify(
    [try url("example-tool-dock://finished/\(goodID)")], settings: try settingsFixture())
  #expect(result == .finished(jobID: goodID))
}

@Test func theSchemeIsComparedWithoutRegardToCase() throws {
  let result = IncomingURL.classify(
    [try url("Example-Tool-Dock://finished/\(goodID)")], settings: try settingsFixture())
  #expect(result == .finished(jobID: goodID))
}

@Test(arguments: [
  "other-dock://finished/\(goodID)",
  "example-tool-dock://started/\(goodID)",
  "example-tool-dock://finished/\(goodID)/more",
  "example-tool-dock://finished/\(goodID)?x=1",
  "example-tool-dock://finished/\(goodID)#top",
  "example-tool-dock://user@finished/\(goodID)",
  "example-tool-dock://finished:80/\(goodID)",
  "example-tool-dock:finished/\(goodID)",
  "example-tool-dock://finished",
  "https://example.com/finished/\(goodID)",
])
func aURLOfAnotherShapeIsIgnored(text: String) throws {
  #expect(IncomingURL.classify([try url(text)], settings: try settingsFixture()) == .ignored)
}

@Test(arguments: [
  "0000000176518000000-3fa2c91e",
  "000000017651800000000-3fa2c91e",
  "00000001765180000000-3FA2C91E",
  "00000001765180000000_3fa2c91e",
  "00000001765180000000-3fa2c91",
  "000000017651800000.0-3fa2c91e",
  "00000001765180000000-3fa2c91g",
  "%30%30000001765180000000-3fa2c91e",
  "",
])
func aJobIDNotMatchingTheRuleIsIgnored(id: String) throws {
  let result = IncomingURL.classify(
    [try url("example-tool-dock://finished/\(id)")], settings: try settingsFixture())
  #expect(result == .ignored)
}

@Test func theJobIDRuleAcceptsOnlyASCIIDigitsAndLowercaseHex() {
  #expect(JobID.isValid(goodID))
  // Arabic-Indic digits are digits to Unicode, never to the rule.
  #expect(!JobID.isValid(String(repeating: "\u{0661}", count: 20) + "-3fa2c91e"))
}

@Test func anIDOfArabicIndicDigitsIsRefusedByTheRuleAndInAURL() throws {
  let id = String(repeating: "\u{0663}", count: 20) + "-0123abcd"
  #expect(!JobID.isValid(id))
  let encoded = try #require(id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed))
  let result = IncomingURL.classify(
    [try url("example-tool-dock://finished/\(encoded)")], settings: try settingsFixture())
  #expect(result == .ignored)
}

@Test func acceptedFilesAndFoldersAreItems() throws {
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let song = URL(filePath: "/music/One.MP3", directoryHint: .notDirectory)
  let archive = URL(filePath: "/music/set.tar.gz", directoryHint: .notDirectory)
  let result = IncomingURL.classify([folder, song, archive], settings: try settingsFixture())
  #expect(result == .items([folder, song, archive]))
}

@Test func anItemTheSettingsDoNotAcceptIsDropped() throws {
  let song = URL(filePath: "/music/one.mp3", directoryHint: .notDirectory)
  let text = URL(filePath: "/music/notes.txt", directoryHint: .notDirectory)
  let gzip = URL(filePath: "/music/plain.gz", directoryHint: .notDirectory)
  let result = IncomingURL.classify([text, song, gzip], settings: try settingsFixture())
  #expect(result == .items([song]))
}

@Test func aFolderIsDroppedWhenTheSettingsTakeNoFolders() throws {
  let settings = try JSONDecoder().decode(
    AppSettings.self,
    from: json(
      """
      {"name": "n", "display_name": "N", "scheme": "n-dock", "interpreter": "/p",
       "entry": "/e", "accepts": {"folders": false, "extensions": [".mp3"]}}
      """))
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  #expect(IncomingURL.classify([folder], settings: settings) == .ignored)
}

@Test func filesNoneOfWhichIsAcceptedAreIgnored() throws {
  let text = URL(filePath: "/music/notes.txt", directoryHint: .notDirectory)
  #expect(IncomingURL.classify([text], settings: try settingsFixture()) == .ignored)
}

@Test func nothingAtAllIsIgnored() throws {
  #expect(IncomingURL.classify([], settings: try settingsFixture()) == .ignored)
}

@Test func acceptedItemsWinOverAFinishedURLInTheSameBatch() throws {
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let finished = try url("example-tool-dock://finished/\(goodID)")
  let result = IncomingURL.classify([finished, folder], settings: try settingsFixture())
  #expect(result == .items([folder]))
}

// The Quick Action's `<scheme>://show/<job id>`, read by the same rules as a hand-off.
@Test func aShowURLNamesItsJob() throws {
  let shown = IncomingURL.shownJob(
    try url("example-tool-dock://show/\(goodID)"), scheme: try settingsFixture().scheme)
  #expect(shown == goodID)
}

@Test(arguments: [
  "example-tool-dock://show/\(goodID)?x=1",
  "example-tool-dock://show/\(goodID)#top",
  "example-tool-dock://user@show/\(goodID)",
  "example-tool-dock://show:80/\(goodID)",
  "example-tool-dock://finished/\(goodID)",
  "other-dock://show/\(goodID)",
])
func aShowURLWithAQueryIsIgnored(text: String) throws {
  #expect(IncomingURL.shownJob(try url(text), scheme: try settingsFixture().scheme) == nil)
}

@Test(arguments: ["", "00000001765180000000-3FA2C91E", "%30%30000001765180000000-3fa2c91e"])
func aShowURLWithABadIdIsIgnored(id: String) throws {
  let shown = IncomingURL.shownJob(
    try url("example-tool-dock://show/\(id)"), scheme: try settingsFixture().scheme)
  #expect(shown == nil)
}

// `classify` reads a show URL into its own case, so the window can select the run the
// Quick Action queued.
@Test func aShowURLIsClassifiedAsShow() throws {
  let result = IncomingURL.classify(
    [try url("example-tool-dock://show/\(goodID)")], settings: try settingsFixture())
  #expect(result == .show(jobID: goodID))
}

@Test(arguments: [
  "example-tool-dock://show/\(goodID)?x=1",
  "example-tool-dock://show/\(goodID)#top",
  "example-tool-dock://show/00000001765180000000-3FA2C91E",
  "other-dock://show/\(goodID)",
])
func aMalformedShowURLIsClassifiedAsIgnored(text: String) throws {
  #expect(IncomingURL.classify([try url(text)], settings: try settingsFixture()) == .ignored)
}

@Test func acceptedItemsWinOverAShowURLInTheSameBatch() throws {
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let shown = try url("example-tool-dock://show/\(goodID)")
  let result = IncomingURL.classify([shown, folder], settings: try settingsFixture())
  #expect(result == .items([folder]))
}

@Test func theFirstWellFormedHandOffInABatchWins() throws {
  let other = "00000001765180000001-0000000a"
  let shown = try url("example-tool-dock://show/\(goodID)")
  let finished = try url("example-tool-dock://finished/\(other)")
  let settings = try settingsFixture()
  #expect(IncomingURL.classify([shown, finished], settings: settings) == .show(jobID: goodID))
  #expect(IncomingURL.classify([finished, shown], settings: settings) == .finished(jobID: other))
}

// A URL Apple event is how the runner and the Quick Action reach the app, never how items
// are dropped: a `file:` URL arriving that way is ignored, so it can never queue a run.
// Dropped items arrive through the open-documents event, read by `classify`.
@Test func aFileURLInAURLEventIsIgnored() throws {
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let song = URL(filePath: "/music/One.mp3", directoryHint: .notDirectory)
  let settings = try settingsFixture()
  #expect(IncomingURL.classifyURLEvent([folder], settings: settings) == .ignored)
  #expect(IncomingURL.classifyURLEvent([song, folder], settings: settings) == .ignored)
  #expect(IncomingURL.classify([folder], settings: settings) == .items([folder]))
}

@Test func aURLEventStillCarriesAHandOffOrAShowRequest() throws {
  let folder = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
  let finished = try url("example-tool-dock://finished/\(goodID)")
  let shown = try url("example-tool-dock://show/\(goodID)")
  let settings = try settingsFixture()
  #expect(IncomingURL.classifyURLEvent([finished], settings: settings) == .finished(jobID: goodID))
  #expect(IncomingURL.classifyURLEvent([shown], settings: settings) == .show(jobID: goodID))
  #expect(
    IncomingURL.classifyURLEvent([folder, finished], settings: settings)
      == .finished(jobID: goodID))
  #expect(IncomingURL.classifyURLEvent([], settings: settings) == .ignored)
}
