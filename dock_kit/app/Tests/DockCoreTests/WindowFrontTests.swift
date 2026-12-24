import Foundation
import Testing

@testable import DockCore

// How the window comes forward (N3): an open window is ordered front as it is, and the
// scene's open is asked for only when no window is open, since opening an open window
// blanks and redraws it.

private let scene = "main"

@Test func anOpenWindowIsOrderedFront() {
  let windows = [
    WindowFront.Window(identifier: "other", isVisible: true, isMiniaturized: false),
    WindowFront.Window(identifier: scene, isVisible: true, isMiniaturized: false),
  ]
  #expect(WindowFront.decide(windows, sceneID: scene) == .front(index: 1, deminiaturize: false))
}

@Test func aSceneWindowNumberedBySwiftUIIsTheScenes() {
  let windows = [
    WindowFront.Window(identifier: "main-AppWindow-1", isVisible: true, isMiniaturized: false)
  ]
  #expect(WindowFront.decide(windows, sceneID: scene) == .front(index: 0, deminiaturize: false))
}

@Test func aMinimizedWindowIsRestored() {
  let windows = [
    WindowFront.Window(identifier: scene, isVisible: false, isMiniaturized: true)
  ]
  #expect(WindowFront.decide(windows, sceneID: scene) == .front(index: 0, deminiaturize: true))
}

@Test func withNoWindowOfTheSceneTheSceneIsOpened() {
  #expect(WindowFront.decide([], sceneID: scene) == .open)
  let others = [
    WindowFront.Window(identifier: nil, isVisible: true, isMiniaturized: false),
    WindowFront.Window(identifier: "mainly", isVisible: true, isMiniaturized: false),
    WindowFront.Window(identifier: "other-main", isVisible: true, isMiniaturized: false),
  ]
  #expect(WindowFront.decide(others, sceneID: scene) == .open)
}

@Test func aClosedWindowTheSceneKeptIsOpenedAgain() {
  // A closed window SwiftUI still holds is neither shown nor in the Dock: the scene opens it.
  let windows = [
    WindowFront.Window(identifier: scene, isVisible: false, isMiniaturized: false)
  ]
  #expect(WindowFront.decide(windows, sceneID: scene) == .open)
}

// Whether the window is showing, so a run is marked seen only when the owner can see it:
// the app active, and the scene window key, on screen, not covered, and not minimized.

/// A scene window in the state that counts as showing, unless an argument says otherwise.
private func shown(
  _ identifier: String = scene, isVisible: Bool = true, isMiniaturized: Bool = false,
  isKey: Bool = true, isUnoccluded: Bool = true
) -> WindowFront.Window {
  WindowFront.Window(
    identifier: identifier, isVisible: isVisible, isMiniaturized: isMiniaturized,
    isKey: isKey, isUnoccluded: isUnoccluded)
}

@Test func theKeyUncoveredSceneWindowOfTheActiveAppIsShowing() {
  let windows = [shown("other", isKey: false), shown("main-AppWindow-1")]
  #expect(WindowFront.isShowing(windows, sceneID: scene, appIsActive: true))
}

@Test func anOpenVisibleWindowOfAnInactiveAppIsNotShowing() {
  // The owner dropped, then switched to another app: the window is still visible behind it.
  #expect(!WindowFront.isShowing([shown()], sceneID: scene, appIsActive: false))
}

@Test func aSceneWindowThatIsNotKeyIsNotShowing() {
  #expect(!WindowFront.isShowing([shown(isKey: false)], sceneID: scene, appIsActive: true))
}

@Test func aCoveredSceneWindowIsNotShowing() {
  // Key in the active app, yet on another Space or wholly covered: occlusion says so.
  #expect(!WindowFront.isShowing([shown(isUnoccluded: false)], sceneID: scene, appIsActive: true))
}

@Test func aClosedMinimizedOrForeignWindowIsNotShowing() {
  #expect(!WindowFront.isShowing([], sceneID: scene, appIsActive: true))
  let windows = [
    shown(isVisible: false),
    shown(isVisible: false, isMiniaturized: true),
    shown(isMiniaturized: true),
    shown("other"),
  ]
  #expect(!WindowFront.isShowing(windows, sceneID: scene, appIsActive: true))
}

// N3's diagnosis: the one log line each bring-forward writes.

@Test func theLogLineNamesHiddenEachWindowAndTheDecision() {
  let windows = [
    WindowFront.Window(identifier: "main-AppWindow-1", isVisible: true, isMiniaturized: false),
    WindowFront.Window(identifier: nil, isVisible: false, isMiniaturized: true),
  ]
  let line = WindowFront.logLine(
    windows, appWasHidden: true, decision: .front(index: 0, deminiaturize: false))
  #expect(
    line
      == "bring forward: app hidden yes; windows: 0 main-AppWindow-1 visible yes minimized no,"
      + " 1 none visible no minimized yes; decision front 0")
}

@Test func theLogLineForNoWindowSaysNoneAndOpen() {
  let line = WindowFront.logLine([], appWasHidden: false, decision: .open)
  #expect(line == "bring forward: app hidden no; windows: none; decision open")
}

@Test func theLogLineNamesARestore() {
  let windows = [WindowFront.Window(identifier: scene, isVisible: false, isMiniaturized: true)]
  let line = WindowFront.logLine(
    windows, appWasHidden: false, decision: .front(index: 0, deminiaturize: true))
  #expect(line.hasSuffix("decision front 0, restored"))
}
