import Foundation

/// The page's own URL scheme, served from the bundle's `web/` folder by the live layer.
///
/// WebKit refuses a module script from a `file://` page (its origin is opaque, and modules are
/// fetched in CORS mode), so the page loads from `page-app://app/` instead. The name is fixed
/// for every client rather than derived from the app's name: a scheme handler is registered on
/// one web view's configuration, never with the system, so two apps cannot collide on it, and a
/// fixed name keeps the page's origin, and so what its CSP `'self'` means, the same for every
/// client, with no name to validate as a scheme.
public enum PageScheme {
  /// The scheme the web view serves the page under.
  public static let scheme = "page-app"
  /// The one host it answers; any other is refused.
  public static let host = "app"
  /// The largest file served, so a huge file in the web folder cannot exhaust memory.
  public static let maxFileBytes = 16 * 1024 * 1024
  /// The policy every response carries as a header, no wider than the client's own meta
  /// policy: everything from the page's origin, images from `data:` too, no plugin, no base
  /// and no form target. A page's meta policy can only narrow it further.
  public static let contentSecurityPolicy =
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    + "form-action 'none'"

  /// Whether a frame's security origin, its `protocol` and `host` as WebKit reports them, is
  /// the page's own, compared exactly.
  public static func isPageOrigin(protocol scheme: String, host: String) -> Bool {
    scheme == Self.scheme && host == Self.host
  }

  /// The page's entry point.
  public static var indexURL: URL {
    // A fixed, valid literal: it always parses.
    URL(string: "\(scheme)://\(host)/index.html")!
  }

  /// The Settings window's entry point.
  public static var settingsURL: URL {
    // A fixed, valid literal: it always parses.
    URL(string: "\(scheme)://\(host)/index.html#settings")!
  }
}

/// One file of the web folder that a request names, and how to type its body.
public struct PageResource: Equatable, Sendable {
  /// The file's path below the web folder, components joined by `/`.
  public let relativePath: String
  /// The response's MIME type.
  public let mimeType: String
  /// The text encoding to declare, or nil for a binary type.
  public let textEncoding: String?
}

/// Why a request to the page's scheme is answered with no file.
public enum PageRefusal: Error, Equatable, Sendable {
  /// A method other than GET.
  case method(String)
  /// A URL that names no file inside the web folder: another scheme or host, an authority
  /// part, a climb, an encoded separator or NUL, an empty or hidden component.
  case outside(String)
  /// No such regular file, once links are resolved inside the folder.
  case notFound(String)
  /// A file past ``PageScheme/maxFileBytes``.
  case tooLarge(String)
  /// A file that was opened but could not be read.
  case unreadable(String)

  /// The HTTP status the refusal is answered with.
  public var status: Int {
    switch self {
    case .method: 405
    case .outside: 403
    case .notFound: 404
    case .tooLarge: 413
    case .unreadable: 500
    }
  }

  /// What was refused, for the response's reason.
  public var detail: String {
    switch self {
    case .method(let method): "method \(method) is not GET"
    case .outside(let url): "\(url) names no file of the page"
    case .notFound(let path): "\(path) is not a file of the page"
    case .tooLarge(let path): "\(path) is larger than the page may load"
    case .unreadable(let path): "\(path) could not be read"
    }
  }
}

/// The file of the web folder that `url` names for `method`, or why it names none.
///
/// Only `GET` (or no method) on `page-app://app/<path>` is served, with no user, password, or
/// port. The path is judged component by component as decoded, and refused outright, never
/// folded, when any component is empty, `.`, `..`, or begins with a dot, or when its encoded
/// form holds `%00`, `%2F`, or `%5C`: the decoded path is the one opened, so an encoded
/// separator or NUL there would not be the path judged here. A query and a fragment are
/// ignored. The live layer still resolves links and holds the result to the folder.
public func pageResource(for url: URL?, method: String?) -> Result<PageResource, PageRefusal> {
  guard let url else { return .failure(.outside("no URL")) }
  let method = method ?? "GET"
  guard method == "GET" else { return .failure(.method(method)) }
  guard let path = pagePath(url) else { return .failure(.outside(url.absoluteString)) }
  let type = pageMIMEType(forPath: path)
  return .success(
    PageResource(relativePath: path, mimeType: type.mimeType, textEncoding: type.textEncoding))
}

/// The relative path `url` names under the page's scheme and host, or nil.
private func pagePath(_ url: URL) -> String? {
  guard url.scheme?.lowercased() == PageScheme.scheme,
    // The host exactly: the origin WebKit reports for the page is compared exactly too.
    url.host(percentEncoded: false) == PageScheme.host,
    url.user == nil, url.password == nil, url.port == nil
  else { return nil }
  let encoded = url.path(percentEncoded: true).lowercased()
  guard !["%00", "%2f", "%5c"].contains(where: encoded.contains) else { return nil }
  let decoded = url.path(percentEncoded: false)
  guard decoded.hasPrefix("/") else { return nil }
  let components = decoded.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
  guard components.allSatisfy({ !$0.isEmpty && !$0.hasPrefix(".") }) else { return nil }
  return components.joined(separator: "/")
}

/// The MIME type a file of the page is served as, from its extension, and the text encoding
/// to declare for a text type.
public func pageMIMEType(forPath path: String) -> (mimeType: String, textEncoding: String?) {
  let name = path.split(separator: "/").last.map(String.init) ?? path
  let dot = name.lastIndex(of: ".")
  let ext = dot.map { name[name.index(after: $0)...].lowercased() } ?? ""
  if let text = textTypes[ext] { return (text, "utf-8") }
  return (binaryTypes[ext] ?? "application/octet-stream", nil)
}

/// Text types by extension, served as UTF-8.
private let textTypes: [String: String] = [
  "html": "text/html", "js": "text/javascript", "mjs": "text/javascript", "css": "text/css",
  "json": "application/json", "txt": "text/plain", "svg": "image/svg+xml",
]

/// Binary types by extension.
private let binaryTypes: [String: String] = [
  "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
  "webp": "image/webp", "ico": "image/x-icon", "woff2": "font/woff2",
]

/// Whether the web view may navigate a frame to `request`.
///
/// A frame inside the page may show any file ``pageResource(for:method:)`` serves; the main
/// frame only the page's entry point, whatever its query or fragment, so the page cannot be
/// replaced by another file of its folder. Every other URL, `file:` and the network
/// included, is refused.
public func pageNavigationAllowed(_ request: URLRequest, isMainFrame: Bool) -> Bool {
  guard case .success(let resource) = pageResource(for: request.url, method: request.httpMethod)
  else { return false }
  return !isMainFrame || resource.relativePath == PageScheme.indexURL.path().dropFirst()
}
