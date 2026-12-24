import Foundation
import Testing

@testable import DockCore

// The hand-built fixtures, read from the test bundle's own resources. Every path in them is
// invented, and every track name too.

/// A fixture's bytes, by file name, from the copied `Fixtures` folder.
func fixture(_ name: String) throws -> Data {
  let base = (name as NSString).deletingPathExtension
  let ext = (name as NSString).pathExtension
  let url = try #require(
    Bundle.module.url(forResource: base, withExtension: ext, subdirectory: "Fixtures"))
  return try Data(contentsOf: url)
}

/// A fixture status document, decoded; a failure to decode fails the test.
func statusFixture(_ name: String) throws -> StatusDocument {
  try StatusDecode.decode(fixture(name)).get()
}

/// The fixture app settings: folders and two extensions, one of them with two dots.
func settingsFixture() throws -> AppSettings {
  try JSONDecoder().decode(AppSettings.self, from: fixture("settings.json"))
}

/// The tracks section of the history fixture, the record fixture's reading guide.
func tracksFixture() throws -> TracksSpec {
  try #require(try statusFixture("status-history.json").tracks)
}

/// The tracks section of the running fixture: the history fixture's, plus an override for a
/// stopped track, two reason sources, and a note.
func richTracksFixture() throws -> TracksSpec {
  try #require(try statusFixture("status-running.json").tracks)
}

/// A fixture's text, for a test that edits one field before decoding it.
func fixtureText(_ name: String) throws -> String {
  try #require(String(bytes: try fixture(name), encoding: .utf8))
}

/// Bytes of a literal JSON text.
func json(_ text: String) -> Data {
  Data(text.utf8)
}
