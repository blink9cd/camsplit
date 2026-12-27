"""Settings become argv: `settings_argv` per kind and order, `{settings}` expanded in place.

Every value stays whole: one argv part per value, never joined to its option or into a
shell string. The paths are invented and nothing is run.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _dk_fixtures import ManifestCase  # noqa: E402
from _dk_settings_fixtures import (  # noqa: E402
    ALL,
    CHOICE,
    FILE,
    FOLDER,
    NUMBER,
    SWITCH,
    TEXT,
    changed,
    settings_document,
)
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_argv  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_spec  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_seams is imported


def specs_for(
    *declarations: dict[str, Any],
) -> tuple[dk_settings_spec.SettingSpec, ...]:
    """The SettingSpecs *declarations* parse to."""
    return dk_settings_spec.parse_settings(list(declarations))


class SettingsArgvTests(unittest.TestCase):
    """Each kind's value becomes its parts; blank adds nothing."""

    def argv(self, declaration: dict[str, Any], value: object) -> list[str]:
        """The parts *declaration* gives *value*."""
        key = declaration["key"]
        # The blank test hands an explicit None, which settings_argv must skip as blank
        # though its Mapping type admits only real values.
        return dk_settings_values.settings_argv(specs_for(declaration), {key: value})  # type: ignore[dict-item] # None on purpose, see above

    def test_a_switch(self) -> None:
        self.assertEqual(self.argv(SWITCH, True), ["--link"])
        self.assertEqual(self.argv(SWITCH, False), [])

    def test_a_choice(self) -> None:
        self.assertEqual(self.argv(CHOICE, "on"), ["--scene"])
        self.assertEqual(self.argv(CHOICE, "off"), ["--no-scene", "x.y"])
        self.assertEqual(self.argv(CHOICE, "auto"), [])

    def test_a_number(self) -> None:
        self.assertEqual(self.argv(NUMBER, 23), ["--crf", "23"])
        self.assertEqual(self.argv(NUMBER, 23.0), ["--crf", "23"])
        self.assertEqual(self.argv(NUMBER, 2.5), ["--crf", "2.5"])

    def test_a_folder(self) -> None:
        self.assertEqual(
            self.argv(FOLDER, "/invented/my work"), ["--work", "/invented/my work"]
        )

    def test_a_file(self) -> None:
        self.assertEqual(
            self.argv(FILE, "/invented/cookies.txt"),
            ["--cookies", "/invented/cookies.txt"],
        )
        self.assertEqual(
            self.argv(FILE, "~/cookies.txt"),
            ["--cookies", os.path.expanduser("~/cookies.txt")],
        )

    def test_a_text(self) -> None:
        self.assertEqual(self.argv(TEXT, "abc"), ["--prefix", "abc"])

    def test_a_value_led_by_a_dash_stays_one_part(self) -> None:
        loose = changed(TEXT, pattern=".*")
        self.assertEqual(self.argv(loose, "-rf x"), ["--prefix", "-rf x"])

    def test_blank_adds_nothing(self) -> None:
        for declaration in ALL:
            for blank in (None, ""):
                with self.subTest(key=declaration["key"], blank=blank):
                    self.assertEqual(self.argv(declaration, blank), [])
        self.assertEqual(dk_settings_values.settings_argv(specs_for(*ALL), {}), [])

    def test_declaration_order(self) -> None:
        values: dict[str, dk_settings_values.SettingValue] = {
            "prefix": "abc",
            "work": "/w",
            "crf": 18,
            "scene": "on",
            "link": True,
        }
        self.assertEqual(
            dk_settings_values.settings_argv(specs_for(*ALL), values),
            ["--link", "--scene", "--crf", "18", "--work", "/w", "--prefix", "abc"],
        )


class ActionArgvTests(ManifestCase):
    """`{settings}` expands in place to the parts given, zero or more."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(settings_document(SWITCH))
        self.run_action = self.manifest.actions[dk_actions.RUN]
        self.item = Path("/invented/Tape One")

    def argv(self, settings: list[str]) -> list[str]:
        """The run action's argv with *settings* as its settings parts."""
        return dk_argv.action_argv(
            self.run_action, self.manifest.tool_dir, self.item, {"": "/py"}, settings
        )

    def test_zero_parts(self) -> None:
        argv = self.argv([])
        self.assertNotIn("{settings}", argv)
        self.assertEqual(argv[-1], "run")

    def test_one_part(self) -> None:
        self.assertEqual(self.argv(["--link"])[-2:], ["run", "--link"])

    def test_several_parts_stay_whole(self) -> None:
        parts = ["--work", "/invented/a folder", "--prefix", "-x y"]
        argv = self.argv(parts)
        self.assertEqual(argv[-4:], parts)
        self.assertEqual(argv[:2], ["/py", str(self.tool_dir.parent / "lyricstool.py")])
        self.assertEqual(argv[4], str(self.item))

    def test_the_default_is_no_parts(self) -> None:
        argv = dk_argv.action_argv(
            self.run_action, self.manifest.tool_dir, self.item, {"": "/py"}
        )
        self.assertEqual(argv, self.argv([]))

    def test_item_argv_passes_settings_through(self) -> None:
        argv = dk_manifest.item_argv(
            self.manifest, self.item, "/py", settings=["--link"]
        )
        self.assertEqual(argv, self.argv(["--link"]))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
