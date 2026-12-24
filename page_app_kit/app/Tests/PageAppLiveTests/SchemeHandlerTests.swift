import Foundation
import PageAppCore
import Testing
import WebKit

@testable import PageAppLive

// The scheme handler at its file boundary, driven directly with a recording task: what it
// serves, every refusal it answers, the links and the size it will not follow, and a stop
// from WebKit after it answered. Each web folder is a temporary folder of the test's own.

/// A scheme task that records what the handler told it.
@MainActor
private final class RecordingTask: NSObject, @preconcurrency WKURLSchemeTask {
  let request: URLRequest
  var response: HTTPURLResponse?
  var body = Data()
  var finishes = 0
  var failures = 0

  init(_ url: String, method: String = "GET") {
    var request = URLRequest(url: URL(string: url) ?? PageScheme.indexURL)
    request.httpMethod = method
    self.request = request
  }

  func didReceive(_ response: URLResponse) { self.response = response as? HTTPURLResponse }
  func didReceive(_ data: Data) { body.append(data) }
  func didFinish() { finishes += 1 }
  func didFailWithError(_ error: any Error) { failures += 1 }

  var status: Int? { response?.statusCode }
  var text: String { String(bytes: body, encoding: .utf8) ?? "" }
}

/// A web folder in `scratch` holding `index.html` and `js/main.js`, with `secret.txt`
/// beside it.
private func webFolder(_ scratch: borrowing LiveScratch) throws -> URL {
  let web = scratch.folder.appendingPathComponent("web", isDirectory: true)
  let scripts = web.appendingPathComponent("js", isDirectory: true)
  try FileManager.default.createDirectory(at: scripts, withIntermediateDirectories: true)
  try Data("<p>hi</p>".utf8).write(to: web.appendingPathComponent("index.html"))
  try Data("export {};".utf8).write(to: scripts.appendingPathComponent("main.js"))
  try Data("outside-secret".utf8).write(to: URL(filePath: scratch.path("secret.txt")))
  return web
}

/// `task` run through a handler over `web`, capped at `cap` bytes.
@MainActor
private func served(_ task: RecordingTask, _ web: URL, cap: Int = PageScheme.maxFileBytes)
  -> RecordingTask
{
  let handler = PageSchemeHandler(webRoot: web, maxFileBytes: cap)
  handler.webView(WKWebView(), start: task)
  return task
}

@MainActor
@Test func aFileIsServedWithItsTypeOnce() throws {
  let scratch = try LiveScratch()
  let task = served(RecordingTask("page-app://app/js/main.js"), try webFolder(scratch))
  #expect(task.status == 200)
  let type = task.response?.value(forHTTPHeaderField: "Content-Type")
  #expect(type == "text/javascript; charset=utf-8")
  #expect(task.text == "export {};")
  #expect(task.finishes == 1)
  #expect(task.failures == 0)
}

@MainActor
@Test(arguments: [
  ("page-app://app/missing.html", "GET", 404),
  ("page-app://app/js", "GET", 404),
  ("page-app://app/../secret.txt", "GET", 403),
  ("page-app://other/index.html", "GET", 403),
  ("file:///etc/hosts", "GET", 403),
  ("page-app://app/index.html", "POST", 405),
])
func aRefusalIsAnsweredWithItsStatusAndNoFile(_ url: String, _ method: String, _ status: Int)
  throws
{
  let scratch = try LiveScratch()
  let task = served(RecordingTask(url, method: method), try webFolder(scratch))
  #expect(task.status == status)
  #expect(!task.text.contains("outside-secret"))
  #expect(task.finishes == 1)
}

@MainActor
@Test func aLinkLeavingTheWebFolderIsRefused() throws {
  let scratch = try LiveScratch()
  let web = try webFolder(scratch)
  let manager = FileManager.default
  try manager.createSymbolicLink(
    atPath: web.appendingPathComponent("link.txt").path, withDestinationPath: "../secret.txt")
  try manager.createSymbolicLink(
    atPath: web.appendingPathComponent("up").path, withDestinationPath: "..")
  // The last component a link: never opened. A folder on the way a link out: the file
  // opened is outside, and refused.
  for (url, status) in [("page-app://app/link.txt", 404), ("page-app://app/up/secret.txt", 403)] {
    let task = served(RecordingTask(url), web)
    #expect(task.status == status, "\(url)")
    #expect(!task.text.contains("outside-secret"))
  }
}

@MainActor
@Test func aLinkInsideTheWebFolderIsRefusedToo() throws {
  // The file opened must be the one named: O_NOFOLLOW refuses even a link that stays inside.
  let scratch = try LiveScratch()
  let web = try webFolder(scratch)
  try FileManager.default.createSymbolicLink(
    atPath: web.appendingPathComponent("alias.html").path, withDestinationPath: "index.html")
  #expect(served(RecordingTask("page-app://app/alias.html"), web).status == 404)
}

@MainActor
@Test func aFilePastTheCapIsRefused() throws {
  let scratch = try LiveScratch()
  let web = try webFolder(scratch)
  #expect(served(RecordingTask("page-app://app/index.html"), web, cap: 8).status == 413)
  #expect(served(RecordingTask("page-app://app/index.html"), web, cap: 9).status == 200)
}

@MainActor
@Test func aStopAfterTheAnswerOrBeforeAnyIsHarmless() throws {
  let scratch = try LiveScratch()
  let handler = PageSchemeHandler(webRoot: try webFolder(scratch))
  let webView = WKWebView()
  let answered = RecordingTask("page-app://app/index.html")
  handler.webView(webView, start: answered)
  handler.webView(webView, stop: answered)
  #expect(answered.finishes == 1)
  let never = RecordingTask("page-app://app/index.html")
  handler.webView(webView, stop: never)
  #expect(never.finishes == 0)
  #expect(never.response == nil)
}

@MainActor
@Test func everyAnswerForbidsSniffingAndCarriesThePolicy() throws {
  let scratch = try LiveScratch()
  let web = try webFolder(scratch)
  for url in ["page-app://app/index.html", "page-app://app/missing.html"] {
    let headers = served(RecordingTask(url), web).response
    #expect(headers?.value(forHTTPHeaderField: "X-Content-Type-Options") == "nosniff")
    let policy = headers?.value(forHTTPHeaderField: "Content-Security-Policy")
    #expect(policy == PageScheme.contentSecurityPolicy)
  }
}

// A FIFO is opened without waiting for a writer, then refused as no regular file. Should
// the open wait, a writer arriving after `writerDelay` frees it, and the time shows it.
@MainActor
@Test func aFIFOIsRefusedAtOnce() throws {
  let scratch = try LiveScratch()
  let web = try webFolder(scratch)
  let fifo = web.appendingPathComponent("pipe.txt").path
  #expect(mkfifo(fifo, 0o600) == 0)
  let writerDelay = 3.0
  DispatchQueue.global().asyncAfter(deadline: .now() + writerDelay) {
    let writer = open(fifo, O_WRONLY | O_NONBLOCK)
    if writer >= 0 { close(writer) }
  }
  let start = Date()
  let task = served(RecordingTask("page-app://app/pipe.txt"), web)
  #expect(task.status == 404)
  #expect(Date().timeIntervalSince(start) < writerDelay / 2)
}
