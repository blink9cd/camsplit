// The menu's window and its folds, laid out by AppKit in windows that are never shown.
import AppKit
import MenubarKitCore
import SwiftUI
import Testing

@testable import MenubarKitViews

/// A view with `count` rows 30 points tall in a section, as a tray draws them.
private struct Rows: View {
  let count: Int

  var body: some View {
    CappedRows(Array(0..<count), id: \.self) { _ in Color.red.frame(height: 30) }
  }
}

/// Let SwiftUI measure and lay out again until `condition` holds, for at most 5 s.
@MainActor private func eventually(_ condition: () -> Bool) async -> Bool {
  for _ in 0..<100 where !condition() { try? await Task.sleep(for: .milliseconds(50)) }
  return condition()
}

/// A window never put on screen, holding `view`.
@MainActor private func hidden(_ view: some View) -> NSWindow {
  let window = NSWindow(
    contentRect: CGRect(x: 0, y: 0, width: MenuLayout.width, height: 300),
    styleMask: .borderless, backing: .buffered, defer: false)
  window.isReleasedWhenClosed = false
  window.contentView = NSHostingView(rootView: view)
  window.layoutIfNeeded()
  return window
}

@Test @MainActor func aSectionScrollsAtACompactHeightThatGrowsOnATallerScreen() async {
  func section(_ rows: Int, screen: Double) -> NSWindow {
    hidden(
      VStack(spacing: 0) { Rows(count: rows) }.environment(\.menuFit, MenuFit(screenHeight: screen))
        .fixedSize(horizontal: false, vertical: true).menuBarWindow())
  }
  let few = section(3, screen: 670)
  let small = section(20, screen: 670)
  let medium = section(20, screen: 900)
  let large = section(20, screen: 1300)
  #expect(await eventually { few.frame.height == 98 })
  #expect(await eventually { abs(small.frame.height - 130) <= 1 })
  #expect(await eventually { abs(medium.frame.height - 150) <= 1 })
  #expect(await eventually { abs(large.frame.height - 180) <= 1 })
}

@Test @MainActor func aMenuShorterThanItsScreenIsItsOwnHeight() async {
  let window = hidden(Color.red.frame(height: 220).menuBarWindow())
  #expect(await eventually { window.frame.height == 220 })
}

@Test @MainActor func aMenuTallerThanItsScreenStopsAtItsHeightAndScrolls() async throws {
  let screen = try #require(NSScreen.main).visibleFrame.height
  let top: CGFloat = 300
  let window = hidden(Color.red.frame(height: screen + 900).menuBarWindow())
  #expect(await eventually { window.frame.height < screen && window.frame.height > screen - 20 })
  #expect(window.frame.maxY == top)
  let scroller = try #require(scrollView(in: window.contentView))
  #expect(scroller.documentView?.frame.height == screen + 900)
}

/// Records the fit its menu hands down.
@MainActor private final class Seen { var fit: MenuFit? }

private struct Probe: View {
  let seen: Seen
  @Environment(\.menuFit) private var fit

  var body: some View {
    Color.red.frame(height: 50).onChange(of: fit, initial: true) { seen.fit = fit }
  }
}

@Test @MainActor func aMenuHandsItsScreensFitToItsSections() async throws {
  let seen = Seen()
  let window = hidden(Probe(seen: seen).menuBarWindow())
  let screen = try #require(window.screen ?? NSScreen.main)
  let height = MenuWindowReader.usableHeight(
    visible: screen.visibleFrame, frame: screen.frame, menuBar: MenuWindowReader.menuBar(of: screen)
  )
  #expect(await eventually { seen.fit == MenuFit(screenHeight: height) })
  #expect(seen.fit != .unknown)
}

@Test @MainActor func aHiddenMenuBarStillTakesItsRoomSinceTheMenuHangsBelowIt() {
  let frame = CGRect(x: 0, y: 0, width: 1000, height: 800)
  let shown = CGRect(x: 0, y: 70, width: 1000, height: 700)
  #expect(MenuWindowReader.usableHeight(visible: shown, frame: frame, menuBar: 24) == 700)
  let hiding = CGRect(x: 0, y: 70, width: 1000, height: 730)
  #expect(MenuWindowReader.usableHeight(visible: hiding, frame: frame, menuBar: 24) == 706)
}

@Test @MainActor func anOpenFoldGrowsWithItsRowsUntilItScrolls() async {
  func fold(_ rows: Int) -> NSWindow {
    let content = FoldScroll { ForEach(0..<rows, id: \.self) { _ in Color.red.frame(height: 30) } }
    return hidden(
      VStack(spacing: 0) { content }.environment(\.menuFit, MenuFit(screenHeight: 670))
        .fixedSize(horizontal: false, vertical: true).menuBarWindow())
  }
  let (few, many) = (fold(3), fold(40))
  let limit = MenuFit(screenHeight: 670).foldHeight
  #expect(await eventually { few.frame.height == 98 })
  #expect(await eventually { abs(many.frame.height - limit) <= 1 })
}

@Test @MainActor func scrollableRowsGrowWithContentUntilTheyHitTheirLimit() async {
  func section(_ rows: Int, maxHeight: Double? = nil) -> NSWindow {
    let content = ScrollableRows(Array(0..<rows), id: \.self, maxHeight: maxHeight) { _ in
      Color.red.frame(height: 30)
    }
    return hidden(
      VStack(spacing: 0) { content }.environment(\.menuFit, MenuFit(screenHeight: 670))
        .fixedSize(horizontal: false, vertical: true).menuBarWindow())
  }
  let (few, many, custom) = (section(3), section(40), section(40, maxHeight: 100))
  let limit = MenuFit(screenHeight: 670).sectionScrollHeight
  #expect(await eventually { few.frame.height == 98 })
  #expect(await eventually { abs(many.frame.height - limit) <= 1 })
  #expect(await eventually { abs(custom.frame.height - 100) <= 1 })
}

/// The first scroll view under `view`.
@MainActor private func scrollView(in view: NSView?) -> NSScrollView? {
  guard let view else { return nil }
  if let found = view as? NSScrollView { return found }
  return view.subviews.lazy.compactMap { scrollView(in: $0) }.first
}
