import MenubarKitCore
import Testing

@Suite("PageReloadTracker")
struct PageReloadTrackerTests {
  private let fpA = FileFingerprint(inode: 10, mtimeSeconds: 100, mtimeNanos: 0, size: 512)
  private let fpB = FileFingerprint(inode: 11, mtimeSeconds: 101, mtimeNanos: 0, size: 600)

  @Test("ignores unchanged fingerprint and reloads on change")
  func unchangedAndChanged() {
    var tracker = PageReloadTracker()
    tracker.reset(to: "/tmp/status.html", fingerprint: fpA)
    #expect(tracker.watchedPath == "/tmp/status.html")
    #expect(tracker.observe(fpA) == .none)
    #expect(tracker.observe(fpB) == .reload)
    #expect(tracker.observe(fpB) == .none)
  }

  @Test("detects disappearance and reappearance")
  func missingAndReappeared() {
    var tracker = PageReloadTracker()
    tracker.reset(to: "/tmp/status.html", fingerprint: fpA)
    #expect(tracker.observe(nil) == .becameMissing)
    #expect(tracker.observe(nil) == .none)
    #expect(tracker.observe(fpB) == .reload)
  }

  @Test("resetting to nil fingerprint reloads when file first appears")
  func startsMissingThenAppears() {
    var tracker = PageReloadTracker()
    tracker.reset(to: "/tmp/status.html", fingerprint: nil)
    #expect(tracker.observe(nil) == .none)
    #expect(tracker.observe(fpA) == .reload)
  }
}
