import Foundation

/// Whether `url` is a file inside `root` (or `root` itself): the scheme handler holds the
/// path of each file it opened, links resolved, to this before serving it.
///
/// Both are compared after `..` and `.` are folded away, and `root` must match whole path
/// components, so a sibling sharing its name's prefix (`web` and `webx`) is outside. The
/// URL's path is percent-decoded before the folding, since that decoded path is the file
/// opened: a `%2F` is a separator there, so `a%2F..%2F..` climbs as `a/../..` does, and a
/// path holding `%00` is refused outright. Any scheme but `file` is outside.
public func isInsideWebRoot(_ url: URL, root: URL) -> Bool {
  let decoded = url.path(percentEncoded: false)
  // A relative path would be read against the working folder, so it is outside too. A NUL
  // (`%00`) names no file: the system would cut the path at it, so the path
  // judged here would not be the one opened.
  guard url.isFileURL, decoded.hasPrefix("/"),
    !url.path(percentEncoded: true).contains("%00")
  else { return false }
  let path = URL(filePath: decoded).standardizedFileURL.path
  let rootPath = root.standardizedFileURL.path
  return path == rootPath || path.hasPrefix(rootPath + "/")
}
