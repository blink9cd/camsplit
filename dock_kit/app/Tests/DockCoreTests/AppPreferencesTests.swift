import Foundation
import Testing

@testable import DockCore

// The Settings window's file, `app-settings.json`: whether checked runs
// age out by themselves, and after how many days.

@Test func preferencesDefaultToOnAndThirtyDays() {
  #expect(AppPreferences.read(nil) == AppPreferences(autoRemove: true, days: 30))
  #expect(AppPreferences.read(json("not json")) == AppPreferences(autoRemove: true, days: 30))
  #expect(AppPreferences() == AppPreferences(autoRemove: true, days: 30))
}

@Test func preferencesRoundTripAndClampTheDays() {
  let prefs = AppPreferences(autoRemove: false, days: 7)
  #expect(AppPreferences.read(prefs.data) == prefs)
  #expect(AppPreferences.read(json(#"{"auto_remove": true, "days": 0}"#)).days == 1)
  #expect(AppPreferences.read(json(#"{"auto_remove": true, "days": 99999}"#)).days == 3650)
}

@Test func aKeyMissingFromTheFileKeepsItsDefault() {
  #expect(AppPreferences.read(json(#"{"days": 9}"#)) == AppPreferences(autoRemove: true, days: 9))
  #expect(
    AppPreferences.read(json(#"{"auto_remove": false}"#))
      == AppPreferences(autoRemove: false, days: 30))
}

@Test func anOversizedOrMistypedFileGivesTheDefaults() {
  let pad = String(repeating: "x", count: 8192)
  let padded = #"{"auto_remove": false, "days": 7, "pad": ""# + pad + #""}"#
  #expect(AppPreferences.read(json(padded)) == AppPreferences())
  #expect(AppPreferences.read(json(#"{"auto_remove": "no", "days": 7}"#)) == AppPreferences())
}

@Test func theDaysAreClampedWhenMadeToo() {
  #expect(AppPreferences(autoRemove: true, days: -4).days == 1)
}

@Test func thePreferencesFileIsCompactSortedJSONEndingInANewline() throws {
  let data = AppPreferences(autoRemove: true, days: 30).data
  let text = try #require(String(bytes: data, encoding: .utf8))
  #expect(text == "{\"auto_remove\":true,\"days\":30}\n")
  #expect(AppPreferences.path(stateDir: "/state/x") == "/state/x/app-settings.json")
}

// The days field commits its text on Return or when it loses focus, never per keystroke:
// typing 30 must not pass through 3 and age out every run older than three days.
@Test func theDaysFieldsTextIsReadOnlyWhenWhole() {
  #expect(AppPreferences.days(fromText: "30") == 30)
  #expect(AppPreferences.days(fromText: " 7 ") == 7)
  #expect(AppPreferences.days(fromText: "0") == 1)
  #expect(AppPreferences.days(fromText: "99999") == 3650)
  #expect(AppPreferences.days(fromText: "99999999999999999999999") == 3650)
  #expect(AppPreferences.days(fromText: "") == nil)
  #expect(AppPreferences.days(fromText: "3.5") == nil)
  #expect(AppPreferences.days(fromText: "-2") == nil)
  #expect(AppPreferences.days(fromText: "thirty") == nil)
}
