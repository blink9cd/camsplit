import Foundation

// A temporary folder of each test's own. Nothing in these tests reads or writes outside it,
// starts the tool's real entry, or posts a notification.

/// A temporary folder, removed when the test ends.
struct LiveScratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("dock-live-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// A path inside the folder.
  func path(_ name: String) -> String {
    folder.appendingPathComponent(name).path
  }

  /// Write *text* to *name* inside the folder, replacing it.
  func write(_ text: String, to name: String) throws {
    try Data(text.utf8).write(to: URL(filePath: path(name)))
  }
}

/// Whether *condition* holds within *seconds*, polled every 50 ms on the main actor, which
/// lets main-queue events run in between.
@MainActor
func eventually(within seconds: Double = 5, _ condition: () -> Bool) async -> Bool {
  let polls = Int(seconds / 0.05)
  for _ in 0..<polls {
    if condition() { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return condition()
}

/// Counts how often a watch fired.
@MainActor
final class Fires {
  var count = 0
}
