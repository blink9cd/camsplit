import Foundation
import Testing

@testable import PageAppCore

// Shared test helpers: the copied message fixtures, a settings document of the shape the
// kit's install bakes, and a reader for the reply text the core shapes. Every path is a
// placeholder, never a real machine path.

/// A fixture's bytes, by file name, from the copied `Fixtures` folder.
func fixture(_ name: String) throws -> Data {
  let base = (name as NSString).deletingPathExtension
  let ext = (name as NSString).pathExtension
  let url = try #require(
    Bundle.module.url(forResource: base, withExtension: ext, subdirectory: "Fixtures"))
  return try Data(contentsOf: url)
}

/// A fixture message as WebKit hands it over: a Foundation object graph, not text.
func fixtureBody(_ name: String) throws -> Any {
  try JSONSerialization.jsonObject(with: fixture(name))
}

/// A fixture message as a mutable dictionary, for a test that edits one field.
func fixtureDictionary(_ name: String) throws -> [String: Any] {
  try #require(try fixtureBody(name) as? [String: Any])
}

/// The baked settings text: one backend action, `fill`, in the manifest's command shape.
let settingsText = """
  {"name": "example-tool", "display_name": "Example Tool",
   "python": "/opt/example/bin/python3",
   "actions": {"fill": {"command": ["{python}", "/opt/example/app.py", "--action", "fill",
                                    "--request", "{request}"],
                        "timeout_seconds": 900, "cancelable": true}},
   "web_root": "web"}
  """

/// The baked settings, decoded; a failure to decode fails the test.
func exampleSettings() throws -> AppSettings {
  try JSONDecoder().decode(AppSettings.self, from: Data(settingsText.utf8))
}

/// Decode settings from a literal JSON text.
func decodeSettings(_ text: String) throws -> AppSettings {
  try JSONDecoder().decode(AppSettings.self, from: Data(text.utf8))
}

/// A reply the core shaped, parsed back into a dictionary for field checks.
func parsed(_ reply: String) throws -> [String: Any] {
  try #require(
    try JSONSerialization.jsonObject(with: Data(reply.utf8)) as? [String: Any])
}

/// The `error` object of a shaped failure reply.
func errorObject(_ reply: String) throws -> [String: Any] {
  try #require(try parsed(reply)["error"] as? [String: Any])
}
