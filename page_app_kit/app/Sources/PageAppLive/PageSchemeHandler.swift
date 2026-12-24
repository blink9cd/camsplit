// The page's own URL scheme, served from the web folder: the WebKit glue around PageAppCore's
// `pageResource`, which decides what a request may name.
//
// Excluded from coverage as a real-host seam: it opens files and answers WebKit's tasks.
// PageAppLiveTests drives it directly with a recording task, and through a real web view.
import Darwin
import Foundation
import PageAppCore
import WebKit

/// Serves `page-app://app/<path>` from the web folder, and nothing else.
///
/// Each task is answered in full inside `start`, before it returns: WebKit raises if a task is
/// answered after it was stopped, and a task answered synchronously can never be. `stop`
/// therefore has nothing to cancel. A refusal is an HTTP response with the refusal's status
/// and reason, never a crash. Every response forbids type sniffing and carries
/// ``PageScheme/contentSecurityPolicy`` as a header.
///
/// The file opened is the one named: its last component is opened with `O_NOFOLLOW`, so a
/// link there is never followed, and with `O_NONBLOCK`, so a FIFO cannot hold the open. The
/// descriptor's own path (`F_GETPATH`) must lie inside the web folder, so a linked folder on
/// the way cannot lead out of it. A file that opens but cannot be read is answered 500.
@MainActor
public final class PageSchemeHandler: NSObject, WKURLSchemeHandler {
  private let root: URL
  private let maxFileBytes: Int

  /// A handler over `webRoot`, serving files of at most `maxFileBytes`.
  public init(webRoot: URL, maxFileBytes: Int = PageScheme.maxFileBytes) {
    root = Self.resolved(webRoot)
    self.maxFileBytes = maxFileBytes
  }

  public func webView(_ webView: WKWebView, start urlSchemeTask: any WKURLSchemeTask) {
    let request = urlSchemeTask.request
    let answer = pageResource(for: request.url, method: request.httpMethod).flatMap(read)
    let url = request.url ?? PageScheme.indexURL
    switch answer {
    case .success(let (resource, data)):
      var type = resource.mimeType
      if let encoding = resource.textEncoding { type += "; charset=\(encoding)" }
      respond(urlSchemeTask, url: url, status: 200, type: type, body: data)
    case .failure(let refusal):
      let body = Data(refusal.detail.utf8)
      respond(
        urlSchemeTask, url: url, status: refusal.status, type: "text/plain; charset=utf-8",
        body: body)
    }
  }

  public func webView(_ webView: WKWebView, stop urlSchemeTask: any WKURLSchemeTask) {
    // Nothing is in flight: every task was answered before `start` returned.
  }

  /// Answer `task` once, whole.
  private func respond(
    _ task: any WKURLSchemeTask, url: URL, status: Int, type: String, body: Data
  ) {
    // `nosniff` holds each file to the type declared here, and the policy holds the page to
    // its own origin even where its own meta policy is missing or wider.
    let headers = [
      "Content-Type": type, "Content-Length": String(body.count), "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy": PageScheme.contentSecurityPolicy,
    ]
    // Fail closed: a body is never sent without the headers above, so a response that cannot
    // be made fails the task instead.
    guard
      let response = HTTPURLResponse(
        url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)
    else {
      task.didFailWithError(URLError(.cannotParseResponse))
      return
    }
    task.didReceive(response)
    task.didReceive(body)
    task.didFinish()
  }

  /// The bytes of `resource`'s file, or why it is not served.
  private func read(_ resource: PageResource) -> Result<(PageResource, Data), PageRefusal> {
    let path = root.appendingPathComponent(resource.relativePath).path
    // O_NONBLOCK: a FIFO opens at once rather than waiting for a writer, and is then
    // refused below as no regular file. It changes nothing for a regular file's reads.
    let descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return .failure(.notFound(resource.relativePath)) }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    guard let opened = Self.path(of: descriptor), isInsideWebRoot(URL(filePath: opened), root: root)
    else { return .failure(.outside(resource.relativePath)) }
    var status = stat()
    guard fstat(descriptor, &status) == 0, status.st_mode & S_IFMT == S_IFREG else {
      return .failure(.notFound(resource.relativePath))
    }
    guard status.st_size <= maxFileBytes else { return .failure(.tooLarge(resource.relativePath)) }
    guard let data = try? handle.read(upToCount: maxFileBytes + 1) ?? Data() else {
      return .failure(.unreadable(resource.relativePath))
    }
    // A file grown since `fstat` is held to the cap too.
    guard data.count <= maxFileBytes else { return .failure(.tooLarge(resource.relativePath)) }
    return .success((resource, data))
  }

  /// The path the open `descriptor` names, links resolved, or nil.
  private static func path(of descriptor: Int32) -> String? {
    var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN))
    guard fcntl(descriptor, F_GETPATH, &buffer) == 0 else { return nil }
    let bytes = buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }
    return String(bytes: bytes, encoding: .utf8)
  }

  /// `url` with every link resolved, as `F_GETPATH` reports paths, or as given when it
  /// cannot be resolved (a folder that does not exist yet serves nothing anyway).
  private static func resolved(_ url: URL) -> URL {
    guard let real = realpath(url.path, nil) else { return url.standardizedFileURL }
    defer { free(real) }
    return URL(filePath: String(cString: real), directoryHint: .isDirectory)
  }
}
