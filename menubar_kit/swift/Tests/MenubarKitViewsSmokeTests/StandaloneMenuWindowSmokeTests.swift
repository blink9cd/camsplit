import AppKit
import SwiftUI
import Testing

@testable import MenubarKitViews

@Suite("StandaloneMenuWindowSmoke")
@MainActor
struct StandaloneMenuWindowSmokeTests {
  @Test func inStandaloneWindowDefaultsToFalse() {
    let env = EnvironmentValues()
    #expect(env.inStandaloneWindow == false)
  }

  @Test func showCreatesAndReusesTitledResizableWindow() {
    _ = NSApplication.shared
    let controller = StandaloneMenuWindowController(title: "Sample Tray")
    #expect(controller.window == nil)

    controller.show { Text("First") }
    let first = controller.window
    #expect(first != nil)
    #expect(first?.title == "Sample Tray")
    #expect(first?.isReleasedWhenClosed == false)
    #expect(first?.styleMask.contains(.titled) == true)
    #expect(first?.styleMask.contains(.closable) == true)
    #expect(first?.styleMask.contains(.resizable) == true)
    #expect(first?.styleMask.contains(.miniaturizable) == true)

    controller.show { Text("Second") }
    #expect(controller.window === first)

    first?.close()
  }

  @Test func defaultTitleFallsBackToProcessName() {
    _ = NSApplication.shared
    let controller = StandaloneMenuWindowController()
    controller.show { Text("Default") }
    #expect(controller.window?.title.isEmpty == false)
    controller.window?.close()
  }

  @Test func showIfInteractiveLaunchOpensWindowOutsideLaunchd() {
    _ = NSApplication.shared
    let controller = StandaloneMenuWindowController(title: "Interactive Tray")
    controller.showIfInteractiveLaunch { Text("Interactive") }
    #expect(controller.window != nil)
    controller.window?.close()
  }
}
