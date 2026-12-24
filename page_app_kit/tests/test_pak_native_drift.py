"""The lists the manifest and the Swift app each hold: one list each, in two languages.

The Python half refuses a manifest action named like a native one
(``pak_manifest.NATIVE_ACTIONS``); the Swift app answers the native ones itself
(``NativeAction`` in ``PageAppCore/PageMessage.swift``). A name in one list and not the
other would let a manifest bake an action the app then answers natively, or refuse one the
app would have run, so this reads the Swift enum's raw values out of its source and holds
the two lists equal, in order.

Likewise the menu key letters the fixed menus use: the Python half refuses a declared item
taking one (``pak_manifest_extra.FIXED_MENU_KEYS``), and the Swift app refuses the same
(``MenuItemSpec.fixedKeys`` in ``PageAppCore/Settings.swift``), so the two lists are held
equal too.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _pak_fixtures  # noqa: E402, F401 - puts the kit's src/ on sys.path
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest_extra  # noqa: E402 - on sys.path once _pak_fixtures is imported

#: The Swift core's sources, from this file's own place in the kit.
_SWIFT_CORE = Path(__file__).resolve().parent.parent / "app" / "Sources" / "PageAppCore"
#: The Swift source declaring the native actions.
_SWIFT_SOURCE = _SWIFT_CORE / "PageMessage.swift"
#: The Swift source declaring the fixed menus' key letters.
_SWIFT_SETTINGS = _SWIFT_CORE / "Settings.swift"
#: The fixed-items constant's array literal, which may span lines.
_FIXED_ITEMS = re.compile(
    r"static let fixedItems(?:: \[String\])? = \[(?P<body>[^\]]*)\]", re.DOTALL
)
#: The fixed-keys constant's array literal, which may span lines.
_FIXED_KEYS = re.compile(
    r"static let fixedKeys(?:: \[String\])? = \[(?P<body>[^\]]*)\]", re.DOTALL
)
#: The denied-extensions constant's array literal, which may span lines.
_DENIED_EXTENSIONS = re.compile(
    r"static let deniedOpenFileExtensions(?:: \[String\])? = \[(?P<body>[^\]]*)\]",
    re.DOTALL,
)
#: One string literal in that array.
_LETTER = re.compile(r'"(?P<letter>[^"]*)"')
#: The enum's body: from its declaration to the first closing brace at the line start.
_ENUM_BODY = re.compile(
    r"^public enum NativeAction: String\b[^{]*\{(?P<body>.*?)^\}",
    re.DOTALL | re.MULTILINE,
)
#: One case line: its Swift name, and its raw value when one is written.
_CASE = re.compile(
    r'^\s*case (?P<name>\w+)(?:\s*=\s*"(?P<raw>[^"]*)")?\s*$', re.MULTILINE
)


def swift_native_actions(source: str) -> tuple[str, ...]:
    """The raw values of the ``NativeAction`` enum in *source*, in declared order.

    A case with no written raw value takes its own name, as Swift's ``String`` raw values
    do. Raises ``AssertionError`` when the enum is not found, so a rename fails loudly
    rather than comparing an empty list.
    """
    found = _ENUM_BODY.search(source)
    if found is None:
        raise AssertionError(
            "no `public enum NativeAction: String` in the Swift source"
        )
    return tuple(
        case["raw"] if case["raw"] is not None else case["name"]
        for case in _CASE.finditer(found["body"])
    )


def swift_fixed_items(source: str) -> tuple[str, ...]:
    """The ids of ``MenuItemSpec.fixedItems`` in *source*, in written order.

    Raises ``AssertionError`` when the constant is not found, so a rename fails loudly.
    """
    found = _FIXED_ITEMS.search(source)
    if found is None:
        raise AssertionError("no `static let fixedItems` array in the Swift source")
    return tuple(letter["letter"] for letter in _LETTER.finditer(found["body"]))


def swift_fixed_keys(source: str) -> tuple[str, ...]:
    """The letters of ``MenuItemSpec.fixedKeys`` in *source*, in written order.

    Raises ``AssertionError`` when the constant is not found, so a rename fails loudly.
    """
    found = _FIXED_KEYS.search(source)
    if found is None:
        raise AssertionError("no `static let fixedKeys` array in the Swift source")
    return tuple(letter["letter"] for letter in _LETTER.finditer(found["body"]))


def swift_denied_open_file_extensions(source: str) -> tuple[str, ...]:
    """The extensions of ``AppSettings.deniedOpenFileExtensions`` in *source*, in order.

    Raises ``AssertionError`` when the constant is not found, so a rename fails loudly.
    """
    found = _DENIED_EXTENSIONS.search(source)
    if found is None:
        raise AssertionError(
            "no `static let deniedOpenFileExtensions` array in the Swift source"
        )
    return tuple(letter["letter"] for letter in _LETTER.finditer(found["body"]))


class NativeActionDriftTest(unittest.TestCase):
    """The Python and Swift native-action lists are one list."""

    def test_python_and_swift_name_the_same_native_actions_in_order(self) -> None:
        """``NATIVE_ACTIONS`` equals the Swift enum's raw values."""
        swift = swift_native_actions(_SWIFT_SOURCE.read_text(encoding="utf-8"))
        self.assertEqual(tuple(pak_manifest.NATIVE_ACTIONS), swift)

    def test_a_case_without_a_raw_value_takes_its_name(self) -> None:
        """``case reveal`` reads as ``reveal``; ``case a = "b"`` reads as ``b``."""
        source = 'public enum NativeAction: String, Sendable {\n  case reveal\n  case a = "b"\n}\n'
        self.assertEqual(swift_native_actions(source), ("reveal", "b"))

    def test_a_missing_enum_fails_loudly(self) -> None:
        """A renamed enum is an error, never an empty list that compares equal to nothing."""
        with self.assertRaises(AssertionError):
            swift_native_actions("public enum Other: String {\n  case x\n}\n")


class FixedMenuKeyDriftTest(unittest.TestCase):
    """The Python and Swift lists of the fixed menus' key letters are one list."""

    def test_python_and_swift_name_the_same_fixed_keys_in_order(self) -> None:
        """``FIXED_MENU_KEYS`` equals Swift's ``fixedKeys``."""
        swift = swift_fixed_keys(_SWIFT_SETTINGS.read_text(encoding="utf-8"))
        self.assertEqual(tuple(pak_manifest_extra.FIXED_MENU_KEYS), swift)

    def test_a_list_spanning_lines_reads_whole(self) -> None:
        """Every letter is read, however the formatter wraps the array."""
        source = 'static let fixedKeys: [String] = [\n  "a", "c",\n  "q",\n]\n'
        self.assertEqual(swift_fixed_keys(source), ("a", "c", "q"))

    def test_a_missing_constant_fails_loudly(self) -> None:
        """A renamed constant is an error, never an empty list."""
        with self.assertRaises(AssertionError):
            swift_fixed_keys('static let otherKeys = ["a"]\n')


class FixedMenuItemDriftTest(unittest.TestCase):
    """The Python and Swift lists of the fixed menus' item ids are one list."""

    def test_python_and_swift_name_the_same_fixed_items_in_order(self) -> None:
        """``FIXED_MENU_ITEMS`` equals Swift's ``fixedItems``."""
        swift = swift_fixed_items(_SWIFT_SETTINGS.read_text(encoding="utf-8"))
        self.assertEqual(tuple(pak_manifest_extra.FIXED_MENU_ITEMS), swift)

    def test_a_list_spanning_lines_reads_whole(self) -> None:
        """Every id is read, however the formatter wraps the array."""
        source = (
            'static let fixedItems: [String] = [\n  "close", "new",\n  "settings",\n]\n'
        )
        self.assertEqual(swift_fixed_items(source), ("close", "new", "settings"))

    def test_a_missing_constant_fails_loudly(self) -> None:
        """A renamed constant is an error, never an empty list."""
        with self.assertRaises(AssertionError):
            swift_fixed_items('static let otherItems = ["new"]\n')


class DeniedOpenFileExtensionsDriftTest(unittest.TestCase):
    """The Python and Swift lists of denied open-file extensions are one list."""

    def test_python_and_swift_name_the_same_denied_extensions_in_order(self) -> None:
        """``DENIED_OPEN_FILE_EXTENSIONS`` equals Swift's ``deniedOpenFileExtensions``."""
        swift = swift_denied_open_file_extensions(
            _SWIFT_SETTINGS.read_text(encoding="utf-8")
        )
        self.assertEqual(tuple(pak_manifest_extra.DENIED_OPEN_FILE_EXTENSIONS), swift)

    def test_a_list_spanning_lines_reads_whole(self) -> None:
        """Every extension is read, however the formatter wraps the array."""
        source = (
            'static let deniedOpenFileExtensions: [String] = [\n  ".app", ".sh",\n]\n'
        )
        self.assertEqual(swift_denied_open_file_extensions(source), (".app", ".sh"))

    def test_a_missing_constant_fails_loudly(self) -> None:
        """A renamed constant is an error, never an empty list."""
        with self.assertRaises(AssertionError):
            swift_denied_open_file_extensions('static let otherExts = [".app"]\n')


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
