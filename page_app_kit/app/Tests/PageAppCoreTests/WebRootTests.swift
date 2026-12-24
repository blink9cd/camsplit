import Foundation
import Testing

@testable import PageAppCore

// Where the page may navigate: a file inside its web folder, or the folder itself, never a
// sibling sharing its name's prefix, a path climbing out with `..`, or any other scheme.

private let root = URL(
  filePath: "/path/App.app/Contents/Resources/web", directoryHint: .isDirectory)

@Test(arguments: [
  "/path/App.app/Contents/Resources/web/a.html",
  "/path/App.app/Contents/Resources/web/",
  "/path/App.app/Contents/Resources/web/js/../b.html",
])
func aFileInsideTheWebFolderIsAllowed(_ path: String) {
  #expect(isInsideWebRoot(URL(filePath: path), root: root))
}

@Test(arguments: [
  "/path/App.app/Contents/Resources/webx/a.html",
  "/path/App.app/Contents/Resources/web/../page-app.json",
  "/etc/hosts",
])
func aFileOutsideTheWebFolderIsRefused(_ path: String) {
  #expect(!isInsideWebRoot(URL(filePath: path), root: root))
}

@Test(arguments: ["https://example.com/", "about:blank", "data:text/html,x"])
func anyOtherSchemeIsRefused(_ text: String) throws {
  #expect(!isInsideWebRoot(try #require(URL(string: text)), root: root))
}

// A `..` that arrives percent-encoded is still a climb: the path is judged as decoded.
@Test(arguments: [
  "file:///path/App.app/Contents/Resources/web/%2E%2E/page-app.json",
  "file:///path/App.app/Contents/Resources/web/%2e%2e/x",
  "file:///path/App.app/Contents/Resources/web/a%2F..%2F..%2Fpage-app.json",
  "file:///path/App.app/Contents/Resources/web/js/%2E%2E/%2E%2E/x",
  "file:///path/App.app/Contents/Resources/web/..%00/x",
  "file:///path/App.app/Contents/Resources/web/a%00b.html",
])
func aPercentEncodedClimbIsRefused(_ text: String) throws {
  #expect(!isInsideWebRoot(try #require(URL(string: text)), root: root))
}

@Test func aPercentEncodedNameInsideTheWebFolderIsAllowed() throws {
  let url = try #require(URL(string: "file:///path/App.app/Contents/Resources/web/a%20b.html"))
  #expect(isInsideWebRoot(url, root: root))
}

@Test func aFileURLWithNoPathIsRefused() throws {
  #expect(!isInsideWebRoot(try #require(URL(string: "file:")), root: root))
}
