import Foundation
import Testing

@testable import PageAppCore

// The page's own URL scheme: which request names which file of the web folder, and every way
// a request is refused before any file is opened.

private func resource(_ text: String, method: String? = "GET") throws -> PageResource? {
  let url = try #require(URL(string: text))
  return try? pageResource(for: url, method: method).get()
}

private func refusal(_ text: String?, method: String? = "GET") -> PageRefusal? {
  let url = text.flatMap { URL(string: $0) }
  if case .failure(let refused) = pageResource(for: url, method: method) { return refused }
  return nil
}

@Test func theIndexURLIsTheSchemeHostAndIndexFile() {
  #expect(PageScheme.indexURL.absoluteString == "page-app://app/index.html")
}

@Test func theSettingsURLUsesTheSettingsFragmentAndIsNavigable() {
  #expect(PageScheme.settingsURL.absoluteString == "page-app://app/index.html#settings")
  #expect(pageNavigationAllowed(URLRequest(url: PageScheme.settingsURL), isMainFrame: true))
}

@Test(arguments: [
  ("page-app://app/index.html", "index.html"),
  ("page-app://app/js/main.js", "js/main.js"),
  ("PAGE-APP://app/css/app.css", "css/app.css"),
  ("page-app://app/a%20b.html", "a b.html"),
  ("page-app://app/js/main.js?v=1#top", "js/main.js"),
])
func aFileOfTheWebFolderIsServed(_ text: String, _ path: String) throws {
  #expect(try resource(text)?.relativePath == path)
}

@Test func aMissingMethodIsAGet() throws {
  #expect(try resource("page-app://app/index.html", method: nil)?.relativePath == "index.html")
}

@Test(arguments: ["POST", "PUT", "HEAD", "get"])
func anyMethodButGetIsRefused(_ method: String) {
  #expect(refusal("page-app://app/index.html", method: method) == .method(method))
  #expect(refusal("page-app://app/index.html", method: method)?.status == 405)
}

@Test(arguments: [
  "file:///etc/hosts",
  "https://app/index.html",
  "page-app://other/index.html",
  "page-app://APP/index.html",
  "page-app://App/index.html",
  "page-app:index.html",
  "page-app://user@app/index.html",
  "page-app://user:pw@app/index.html",
  "page-app://app:8080/index.html",
])
func anotherSchemeHostOrAuthorityIsRefused(_ text: String) {
  #expect(refusal(text) == .outside(text))
  #expect(refusal(text)?.status == 403)
}

@Test func noURLIsRefused() {
  #expect(refusal(nil) == .outside("no URL"))
}

// A climb in any spelling, an encoded separator or NUL, an empty or hidden component, and
// the folder itself: none names a file of the web folder.
@Test(arguments: [
  "page-app://app/",
  "page-app://app",
  "page-app://app/js/",
  "page-app://app//index.html",
  "page-app://app/../page-app.json",
  "page-app://app/js/../index.html",
  "page-app://app/./index.html",
  "page-app://app/%2E%2E/page-app.json",
  "page-app://app/%2e%2e/x",
  "page-app://app/a%2F..%2F..%2Fpage-app.json",
  "page-app://app/a%2fb",
  "page-app://app/a%5Cb",
  "page-app://app/a%00b.html",
  "page-app://app/..%00/x",
  "page-app://app/.DS_Store",
  "page-app://app/js/.hidden.js",
])
func aPathThatNamesNoFileInsideIsRefused(_ text: String) {
  #expect(refusal(text) == .outside(text))
}

@Test(arguments: [
  ("index.html", "text/html"),
  ("js/main.js", "text/javascript"),
  ("js/x.MJS", "text/javascript"),
  ("css/app.css", "text/css"),
  ("a.json", "application/json"),
  ("a.txt", "text/plain"),
  ("a.svg", "image/svg+xml"),
])
func aTextFileIsTypedByItsExtensionAsUTF8(_ path: String, _ mime: String) {
  let type = pageMIMEType(forPath: path)
  #expect(type.mimeType == mime)
  #expect(type.textEncoding == "utf-8")
}

@Test(arguments: [
  ("a.png", "image/png"),
  ("a.jpg", "image/jpeg"),
  ("a.jpeg", "image/jpeg"),
  ("a.gif", "image/gif"),
  ("a.webp", "image/webp"),
  ("a.ico", "image/x-icon"),
  ("a.woff2", "font/woff2"),
  ("a.bin", "application/octet-stream"),
  ("noextension", "application/octet-stream"),
  ("", "application/octet-stream"),
])
func aBinaryFileIsTypedByItsExtension(_ path: String, _ mime: String) {
  let type = pageMIMEType(forPath: path)
  #expect(type.mimeType == mime)
  #expect(type.textEncoding == nil)
}

@Test func aServedResourceCarriesItsType() throws {
  let served = try #require(try resource("page-app://app/css/app.css"))
  #expect(served.mimeType == "text/css")
  #expect(served.textEncoding == "utf-8")
}

@Test func theFileCapIsSixteenMebibytes() {
  #expect(PageScheme.maxFileBytes == 16 * 1024 * 1024)
}

@Test(arguments: [
  (PageRefusal.method("POST"), 405),
  (PageRefusal.outside("x"), 403),
  (PageRefusal.notFound("x"), 404),
  (PageRefusal.tooLarge("x"), 413),
  (PageRefusal.unreadable("x"), 500),
])
func eachRefusalHasItsStatus(_ refusal: PageRefusal, _ status: Int) {
  #expect(refusal.status == status)
  #expect(!refusal.detail.isEmpty)
}

// The main frame may show the page's entry point alone, whatever its query or fragment; a
// frame inside it may show any file the scheme serves. Nothing else is navigable.
@Test(arguments: [
  ("page-app://app/index.html", true, true),
  ("page-app://app/index.html?x=1#top", true, true),
  ("page-app://app/frame.html", true, false),
  ("page-app://app/js/index.html", true, false),
  ("page-app://app/frame.html", false, true),
  ("page-app://app/../secret.txt", false, false),
  ("file:///etc/hosts", false, false),
  ("https://192.0.2.1/", true, false),
])
func aNavigationIsAllowedOnlyWithinThePage(_ text: String, _ mainFrame: Bool, _ allowed: Bool) {
  let request = URLRequest(url: URL(string: text) ?? PageScheme.indexURL)
  #expect(pageNavigationAllowed(request, isMainFrame: mainFrame) == allowed, "\(text)")
}

@Test func aNavigationOtherThanGetIsRefused() throws {
  var request = URLRequest(url: PageScheme.indexURL)
  request.httpMethod = "POST"
  #expect(!pageNavigationAllowed(request, isMainFrame: true))
}

// Only the page's own origin, by exact scheme and host, speaks for the app.
@Test(arguments: [
  ("page-app", "app", true),
  ("page-app", "APP", false),
  ("PAGE-APP", "app", false),
  ("page-app", "other", false),
  ("https", "app", false),
  ("file", "", false),
  ("", "", false),
])
func onlyThePagesOriginIsTrusted(_ scheme: String, _ host: String, _ trusted: Bool) {
  #expect(PageScheme.isPageOrigin(protocol: scheme, host: host) == trusted)
}

// The policy sent as a header is no wider than the client's own meta policy: everything from
// the page's origin, images from `data:` too, no base and no form target, and no plugin.
@Test func theHeaderPolicyIsTheNarrowOne() {
  #expect(
    PageScheme.contentSecurityPolicy
      == "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
      + "form-action 'none'")
}
