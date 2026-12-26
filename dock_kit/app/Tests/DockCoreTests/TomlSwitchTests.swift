import Foundation
import Testing

@testable import DockCore

// Manifest-declared TOML boolean switches (`TomlSwitchSpec`, `AppSettings.tomlSwitches`,
// and `SecretCodec` TOML boolean reading/updating).

@Test func appSettingsDecodesTomlSwitchesAndDefaultsToEmptyWhenAbsent() throws {
  let plain = try settingsFixture()
  #expect(plain.tomlSwitches.isEmpty)

  let withSwitches = """
    {
      "name": "example-tool", "display_name": "Example Tool", "scheme": "example-tool-dock",
      "interpreter": "/opt/example/bin/python3", "entry": "/opt/example/tool/example_entry.py",
      "accepts": {"folders": true, "extensions": []},
      "toml_switches": [
        {"id": "source_apple", "label": "Apple / iTunes", "group": "Cover sources",
         "help": "Search Apple Music / iTunes for album covers.",
         "target": "~/.config/example-tool/sources.toml",
         "section": "apple", "key": "enabled", "default": true},
        {"id": "source_discogs", "label": "Discogs", "group": "Cover sources",
         "help": "Search Discogs for album covers.",
         "target": "~/.config/example-tool/sources.toml",
         "section": "discogs", "key": "enabled", "default": false}
      ]
    }
    """
  let decoded = try JSONDecoder().decode(AppSettings.self, from: Data(withSwitches.utf8))
  #expect(
    decoded.tomlSwitches == [
      TomlSwitchSpec(
        id: "source_apple", label: "Apple / iTunes", group: "Cover sources",
        help: "Search Apple Music / iTunes for album covers.",
        target: "~/.config/example-tool/sources.toml",
        section: "apple", key: "enabled", defaultValue: true),
      TomlSwitchSpec(
        id: "source_discogs", label: "Discogs", group: "Cover sources",
        help: "Search Discogs for album covers.",
        target: "~/.config/example-tool/sources.toml",
        section: "discogs", key: "enabled", defaultValue: false),
    ])
}

@Test func tomlBoolValueReadsBareBooleansIgnoresCommentsAndFallsBackToDefault() {
  let toml = """
    # top comment
    enabled = false

    [apple] # Apple Music
    # enabled = false
    enabled_extra = false
    enabled = true   # inline comment

    [discogs]
    token = "keep-me"
    enabled = false

    [quoted]
    enabled = "true"

    [bad]
    enabled = 1

    [[items]]
    enabled = false
    """

  #expect(SecretCodec.tomlBoolValue("", section: "apple", key: "enabled", defaultValue: true))
  #expect(!SecretCodec.tomlBoolValue("", section: "apple", key: "enabled", defaultValue: false))
  #expect(SecretCodec.tomlBoolValue(toml, section: "apple", key: "enabled", defaultValue: false))
  #expect(!SecretCodec.tomlBoolValue(toml, section: "discogs", key: "enabled", defaultValue: true))
  #expect(SecretCodec.tomlBoolValue(toml, section: "missing", key: "enabled", defaultValue: true))
  #expect(!SecretCodec.tomlBoolValue(toml, section: "discogs", key: "other", defaultValue: false))
  #expect(!SecretCodec.tomlBoolValue(toml, section: "quoted", key: "enabled", defaultValue: false))
  #expect(SecretCodec.tomlBoolValue(toml, section: "bad", key: "enabled", defaultValue: true))
  #expect(SecretCodec.tomlBoolValue(toml, section: "items", key: "enabled", defaultValue: true))
}

@Test func updateTomlBoolUpdatesInsertsAndAppendsWhilePreservingCommentsAndSiblingKeys() {
  let initial = """
    # Cover source settings
    [discogs]
    token = "sample-token-value"
    enabled = true

    [apple]
    timeout = 10
    """

  let toggledOff = SecretCodec.updateTomlBool(
    initial, section: "discogs", key: "enabled", value: false)
  #expect(
    toggledOff == """
      # Cover source settings
      [discogs]
      token = "sample-token-value"
      enabled = false

      [apple]
      timeout = 10

      """)

  let toggledOn = SecretCodec.updateTomlBool(
    toggledOff, section: "discogs", key: "enabled", value: true)
  #expect(toggledOn.contains("token = \"sample-token-value\""))
  #expect(toggledOn.contains("enabled = true"))

  // Inserts into an existing section at EOF.
  let insertedEOF = SecretCodec.updateTomlBool(
    initial, section: "apple", key: "enabled", value: false)
  #expect(
    insertedEOF == """
      # Cover source settings
      [discogs]
      token = "sample-token-value"
      enabled = true

      [apple]
      timeout = 10
      enabled = false

      """)
}

@Test func updateTomlBoolHandlesSectionBoundariesEmptyFileAndArrayTables() {
  // Inserts into an existing section before a following section.
  let beforeNext = "[apple]\ntimeout = 10\n[deezer]\nenabled = true\n"
  let insertedMid = SecretCodec.updateTomlBool(
    beforeNext, section: "apple", key: "enabled", value: true)
  #expect(insertedMid == "[apple]\ntimeout = 10\nenabled = true\n[deezer]\nenabled = true\n")

  // Appends a new section to a non-empty file.
  let newSection = SecretCodec.updateTomlBool(
    "[apple]\nenabled = true\n", section: "deezer", key: "enabled", value: false)
  #expect(newSection == "[apple]\nenabled = true\n\n[deezer]\nenabled = false\n")

  // Creates a section in an empty file.
  let fresh = SecretCodec.updateTomlBool("", section: "deezer", key: "enabled", value: true)
  #expect(fresh == "[deezer]\nenabled = true\n")

  // Does not misattribute keys inside [[array_of_tables]].
  let withArray = "[discogs]\ntoken = \"keep\"\n[[items]]\nenabled = false\n"
  let updatedArray = SecretCodec.updateTomlBool(
    withArray, section: "discogs", key: "enabled", value: true)
  #expect(
    updatedArray == "[discogs]\ntoken = \"keep\"\nenabled = true\n[[items]]\nenabled = false\n")
}
