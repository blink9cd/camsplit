import AppKit
import Foundation
import PageAppCore
import Testing

@testable import PageAppLive

// The real confirm sheet: a warning-style alert on the window whose default button is
// Cancel, so the keys a person presses without reading (Return, Escape) answer "not
// confirmed", and whose confirm button has no key equivalent. The panels' test hook hands
// over the alert once it is shown, and the test presses the keys on the sheet itself.

/// The words every sheet test shows.
private let words = ConfirmRequest(
  title: "Hand over the files?", message: "a.csv: 9 rows\n\nThe upload cannot be undone.",
  confirm: "Hand Over Files")

/// A key-down event for `characters` with `keyCode`, aimed at `window`; the live page's
/// confirm test presses keys with it too.
@MainActor
func keyDown(
  _ characters: String, keyCode: UInt16, in window: NSWindow,
  modifiers: NSEvent.ModifierFlags = []
) throws -> NSEvent {
  try #require(
    NSEvent.keyEvent(
      with: .keyDown, location: .zero, modifierFlags: modifiers, timestamp: 0,
      windowNumber: window.windowNumber, context: nil, characters: characters,
      charactersIgnoringModifiers: characters, isARepeat: false, keyCode: keyCode))
}

/// Records the answer a sheet gave, and the alert the panels showed.
@MainActor
private final class SheetAnswer {
  var confirmed: Bool?
  var alert: NSAlert?
}

/// Show the sheet over a window of the test's own; the alert, once it is up, and the answer.
@MainActor
private func shownSheet() async throws -> (NSWindow, SheetAnswer) {
  let window = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 480, height: 320), styleMask: [.titled],
    backing: .buffered, defer: false)
  window.isReleasedWhenClosed = false
  window.orderFront(nil)
  let answer = SheetAnswer()
  let panels = AppKitPanels { window }
  panels.alertShown = { answer.alert = $0 }
  panels.confirm(words) { answer.confirmed = $0 }
  #expect(await eventually { window.attachedSheet != nil && answer.alert != nil })
  return (window, answer)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func theConfirmSheetIsAWarningWhoseDefaultButtonIsCancel() async throws {
  let (window, answer) = try await shownSheet()
  defer { window.close() }
  let alert = try #require(answer.alert)
  #expect(alert.alertStyle == .warning)
  #expect(alert.messageText == words.title)
  #expect(alert.informativeText == words.message)
  #expect(alert.buttons.map(\.title) == ["Cancel", words.confirm])
  #expect(alert.window.defaultButtonCell === alert.buttons.first?.cell)
  #expect(alert.buttons.last?.keyEquivalent == "")
  #expect(window.attachedSheet === alert.window)
  // A modified Return is not the bare key, and leaves the sheet up.
  let sheet = alert.window
  NSApp.sendEvent(try keyDown("\r", keyCode: 36, in: sheet, modifiers: .command))
  #expect(!(await eventually(within: 0.3) { answer.confirmed != nil }))
  alert.buttons.last?.performClick(nil)
  #expect(await eventually { answer.confirmed != nil })
  #expect(answer.confirmed == true)
}

@MainActor
@Test(.timeLimit(.minutes(1)), arguments: [("\r", UInt16(36)), ("\u{1b}", UInt16(53))])
func returnOrEscapeOnTheConfirmSheetAnswersNotConfirmed(key: String, code: UInt16)
  async throws
{
  let (window, answer) = try await shownSheet()
  defer { window.close() }
  let sheet = try #require(window.attachedSheet)
  NSApp.sendEvent(try keyDown(key, keyCode: code, in: sheet))
  #expect(await eventually { answer.confirmed != nil })
  #expect(answer.confirmed == false)
  #expect(await eventually { window.attachedSheet == nil })
}
