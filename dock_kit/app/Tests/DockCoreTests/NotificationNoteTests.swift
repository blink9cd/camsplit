import Foundation
import Testing
import UserNotifications

@testable import DockCore

// What the app asks notification permission for, and the note under the window while it
// may not post.

@Test func testTheBadgeIsRequested() {
  // macOS ties a notifying app's Dock badge to its Badges notification setting.
  #expect(NotificationNote.requested.contains(.badge))
  #expect(NotificationNote.requested.contains(.alert))
  #expect(NotificationNote.requested.contains(.sound))
}

@Test func testNoNoteWhileAllowed() {
  #expect(NotificationNote.text(allowed: true, displayName: "Example") == nil)
}

@Test func testNoNoteBeforeTheAnswer() {
  #expect(NotificationNote.text(allowed: nil, displayName: "Example") == nil)
}

@Test func testTheNoteNamesTheApp() {
  #expect(
    NotificationNote.text(allowed: false, displayName: "Example")
      == "Notifications are off for Example in System Settings, so results arrive without buttons."
  )
}
