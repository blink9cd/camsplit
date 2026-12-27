"""dk_settings_values: the tool-settings file, read and written, and each value checked.

Every state folder is a temporary one. `check_value` is driven by the fixture the Swift
app's tests read too, ``app/Tests/DockCoreTests/Fixtures/setting-checks.json``, so both
sides give the same reason for the same value; its folders are invented, and whether one
exists is the case's own `folder_exists`, never the real file system.
"""

from __future__ import annotations

import json
import math
import os
import stat
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _dk_settings_fixtures import FILE, FOLDER, NUMBER, SWITCH, TEXT  # noqa: E402
import dk_settings_spec  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_settings_values  # noqa: E402 - on sys.path once _dk_seams is imported

_CHECKS = (
    Path(__file__).resolve().parent.parent
    / "app"
    / "Tests"
    / "DockCoreTests"
    / "Fixtures"
    / "setting-checks.json"
)


def spec_for(declaration: dict[str, Any]) -> dk_settings_spec.SettingSpec:
    """The SettingSpec one *declaration* parses to."""
    (spec,) = dk_settings_spec.parse_settings([declaration])
    return spec


class StateCase(unittest.TestCase):
    """A temporary state folder."""

    def setUp(self) -> None:
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.state = Path(scratch.name)
        self.path = self.state / dk_settings_values.SETTINGS_FILE

    def write_raw(self, document: object) -> None:
        """Write *document* as the file's JSON, bypassing write_values."""
        self.path.write_bytes(json.dumps(document).encode("utf-8"))

    def assert_unreadable(self, reason: str) -> None:
        """Reading the file raises SettingsFileError with *reason*."""
        with self.assertRaises(dk_settings_values.SettingsFileError) as caught:
            dk_settings_values.read_values(self.state)
        self.assertEqual(str(caught.exception), reason)


class FileTests(StateCase):
    """The values file round-trips, private, and every other shape is refused."""

    def test_the_names(self) -> None:
        self.assertEqual(dk_settings_values.SETTINGS_FILE, "tool-settings.json")
        self.assertEqual(dk_settings_values.MAX_SETTINGS_BYTES, 64 * 1024)

    def test_a_round_trip(self) -> None:
        values: dict[str, dk_settings_values.SettingValue | None] = {
            "link": True,
            "crf": 23,
            "gap": 1.5,
            "work": "/w",
            "blank": None,
        }
        dk_settings_values.write_values(self.state, values)
        del values["blank"]
        # A null value is blank, so it reads back as left out.
        self.assertEqual(dk_settings_values.read_values(self.state), values)

    def test_the_written_bytes(self) -> None:
        dk_settings_values.write_values(self.state, {"b": "é", "a": 1})
        self.assertEqual(
            self.path.read_bytes(),
            b'{\n  "schema": 1,\n  "values": {\n    "a": 1,\n    "b": "\\u00e9"\n'
            b"  }\n}\n",
        )

    @unittest.skipIf(
        sys.platform == "win32", "POSIX mode bits are not meaningful on NTFS"
    )
    def test_the_file_is_private(self) -> None:
        dk_settings_values.write_values(self.state, {"a": 1})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_a_missing_file_reads_empty(self) -> None:
        self.assertEqual(dk_settings_values.read_values(self.state), {})

    def test_unknown_keys_are_dropped_on_writing(self) -> None:
        dk_settings_values.write_values(
            self.state, {"link": True, "gone": 1}, known={"link", "crf"}
        )
        self.assertEqual(dk_settings_values.read_values(self.state), {"link": True})

    def test_unknown_keys_are_ignored_on_reading(self) -> None:
        self.write_raw({"schema": 1, "values": {"link": True, "gone": "x"}})
        values = dk_settings_values.read_values(self.state)
        specs = [spec_for(SWITCH)]
        self.assertIsNone(dk_settings_values.check_values(specs, values))
        self.assertEqual(dk_settings_values.settings_argv(specs, values), ["--link"])

    def test_a_link_is_refused(self) -> None:
        target = self.state / "elsewhere.json"
        target.write_bytes(b'{"schema": 1, "values": {}}')
        self.path.symlink_to(target)
        self.assert_unreadable("it cannot be read (ReadRefused)")

    def test_an_oversized_file_is_refused(self) -> None:
        self.path.write_bytes(b" " * (dk_settings_values.MAX_SETTINGS_BYTES + 1))
        with self.assertRaises(dk_settings_values.SettingsFileError) as caught:
            dk_settings_values.read_values(self.state)
        self.assertIn("cannot be read", str(caught.exception))

    def test_not_json(self) -> None:
        self.path.write_bytes(b"{")
        self.assert_unreadable("it is not JSON")
        self.path.write_bytes(b"\xff")
        self.assert_unreadable("it is not JSON")

    def test_malformed_shapes(self) -> None:
        cases: tuple[tuple[object, str], ...] = (
            ([], "it is not a JSON object"),
            ({"values": {}}, "it must hold only schema and values"),
            (
                {"schema": 1, "values": {}, "x": 1},
                "it must hold only schema and values",
            ),
            ({"schema": 2, "values": {}}, "its schema is not 1"),
            ({"schema": True, "values": {}}, "its schema is not 1"),
            ({"schema": 1, "values": []}, "its values are not a JSON object"),
            (
                {"schema": 1, "values": {"a": [1]}},
                "the value of 'a' is not on or off, a number, or text",
            ),
            (
                {"schema": 1, "values": {"a": {}}},
                "the value of 'a' is not on or off, a number, or text",
            ),
        )
        for document, reason in cases:
            with self.subTest(document=document):
                self.write_raw(document)
                self.assert_unreadable(reason)

    def test_a_bad_value_is_not_written(self) -> None:
        for values in ({"a": [1]}, {"a": math.nan}):
            with self.subTest(values=values):
                with self.assertRaises(dk_settings_values.SettingsFileError):
                    # A list is no setting value, which is the point: the write refuses it.
                    dk_settings_values.write_values(self.state, values)  # type: ignore[arg-type] # a malformed value on purpose
                self.assertFalse(self.path.exists())

    def test_an_oversized_write_is_refused(self) -> None:
        huge = {f"k{i}": "x" * 2000 for i in range(40)}
        with self.assertRaises(dk_settings_values.SettingsFileError) as caught:
            dk_settings_values.write_values(self.state, huge)
        self.assertIn(str(dk_settings_values.MAX_SETTINGS_BYTES), str(caught.exception))
        self.assertFalse(self.path.exists())

    def test_non_standard_json_constants_are_refused(self) -> None:
        for token in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(token=token):
                self.path.write_bytes(
                    f'{{"schema": 1, "values": {{"gap": {token}}}}}'.encode("ascii")
                )
                self.assert_unreadable("it is not JSON")


class CheckValueTests(unittest.TestCase):
    """`check_value` gives the shared fixture's reason for every case."""

    def test_every_fixture_case(self) -> None:
        cases = json.loads(_CHECKS.read_text(encoding="utf-8"))
        kinds = {case["setting"]["kind"] for case in cases if case["reason"] is None}
        self.assertEqual(
            kinds, {"switch", "choice", "number", "folder", "file", "text"}
        )
        for case in cases:
            with self.subTest(setting=case["setting"]["key"], value=case["value"]):
                exists = bool(case["folder_exists"])
                file_exists = bool(case.get("file_exists", False))
                value = case["value"]
                if (
                    sys.platform == "win32"
                    and case["setting"]["kind"] in ("folder", "file")
                    and isinstance(value, str)
                    and value.startswith("/")
                ):
                    value = str(Path(value).resolve())
                reason = dk_settings_values.check_value(
                    spec_for(case["setting"]),
                    value,
                    lambda _path: exists,
                    lambda _path: file_exists,
                )
                self.assertEqual(reason, case["reason"])

    def test_numbers_that_are_not_finite(self) -> None:
        spec = spec_for(NUMBER)
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                self.assertEqual(
                    dk_settings_values.check_value(spec, value),
                    "must be a finite number",
                )

    def test_a_huge_whole_number_is_judged_by_its_bounds(self) -> None:
        spec = spec_for(NUMBER)
        self.assertEqual(
            dk_settings_values.check_value(spec, 10**400), "must be at most 51"
        )

    def test_a_whole_float_passes_an_integer_setting(self) -> None:
        self.assertIsNone(dk_settings_values.check_value(spec_for(NUMBER), 23.0))

    def test_the_real_folder_check_by_default(self) -> None:
        spec = spec_for(FOLDER)
        with TemporaryDirectory() as folder:
            self.assertIsNone(dk_settings_values.check_value(spec, folder))
            missing = os.path.join(folder, "missing")
            self.assertEqual(
                dk_settings_values.check_value(spec, missing),
                "is not a folder that exists",
            )
            # NUL must be refused before os.path.isdir, which would raise ValueError.
            self.assertEqual(
                dk_settings_values.check_value(spec, folder + "\x00bad"),
                "must be one line",
            )

    def test_the_real_file_check_by_default(self) -> None:
        spec = spec_for(FILE)
        with TemporaryDirectory() as folder:
            real_file = Path(folder) / "cookies.txt"
            real_file.write_text("x", encoding="utf-8", newline="\n")
            self.assertIsNone(dk_settings_values.check_value(spec, str(real_file)))
            # A directory is not a regular file.
            self.assertEqual(
                dk_settings_values.check_value(spec, folder),
                "is not a file that exists",
            )
            missing = os.path.join(folder, "missing.txt")
            self.assertEqual(
                dk_settings_values.check_value(spec, missing),
                "is not a file that exists",
            )
            # NUL must be refused before os.path.isfile, which would raise ValueError.
            self.assertEqual(
                dk_settings_values.check_value(spec, str(real_file) + "\x00bad"),
                "must be one line",
            )
            # Tilde expands before checking existence.
            seen: list[str] = []

            def record(path: str) -> bool:
                seen.append(path)
                return True

            self.assertIsNone(
                dk_settings_values.check_value(spec, "~/cookies.txt", is_file=record)
            )
            self.assertEqual(seen, [os.path.expanduser("~/cookies.txt")])

    def test_value_length_cap_and_surrogates(self) -> None:
        note = spec_for(
            {
                "key": "note",
                "label": "Note",
                "group": "Output",
                "kind": "text",
                "args": {"option": "--note"},
            }
        )
        folder = spec_for(FOLDER)
        limit = dk_settings_values.MAX_VALUE_CHARS
        self.assertIsNone(dk_settings_values.check_value(note, "a" * limit))
        self.assertEqual(
            dk_settings_values.check_value(note, "a" * (limit + 1)),
            f"must be at most {limit} characters",
        )
        root = str(Path("/").resolve())
        self.assertIsNone(
            dk_settings_values.check_value(
                folder, root + "a" * (limit - len(root)), lambda _: True
            )
        )
        self.assertEqual(
            dk_settings_values.check_value(
                folder, root + "a" * (limit - len(root) + 1), lambda _: True
            ),
            f"must be at most {limit} characters",
        )
        self.assertEqual(
            dk_settings_values.check_value(note, "bad\ud800surrogate"),
            "must not contain control characters",
        )


class CheckValuesTests(unittest.TestCase):
    """`check_values` names the first failing setting by its label."""

    def test_every_value_passes(self) -> None:
        specs = [spec_for(SWITCH), spec_for(TEXT)]
        self.assertIsNone(
            dk_settings_values.check_values(specs, {"link": True, "prefix": "a"})
        )

    def test_the_first_failure_is_named(self) -> None:
        specs = [spec_for(SWITCH), spec_for(FOLDER), spec_for(TEXT)]
        reason = dk_settings_values.check_values(
            specs, {"link": "on", "prefix": "A"}, lambda _path: True
        )
        self.assertEqual(reason, 'setting "Link the clips": must be on or off')

    def test_a_missing_required_value(self) -> None:
        reason = dk_settings_values.check_values([spec_for(FOLDER)], {})
        self.assertEqual(reason, 'setting "Work folder": is required')


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
