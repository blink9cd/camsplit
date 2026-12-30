"""Round 4 manifest, settings, secrets, switches, argv, and stdout regressions."""

from __future__ import annotations

import os
import plistlib
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import SAMPLE, sample_document  # noqa: E402
from _dk_phase2_fixtures import APP, write_icons  # noqa: E402
from _dk_seams import FAKE_PYTHON  # noqa: E402
from _dk_settings_fixtures import NUMBER, SWITCH, changed, settings_document  # noqa: E402

import dk_app_open  # noqa: E402
import dk_argv  # noqa: E402
import dk_manifest  # noqa: E402
import dk_manifest_fields  # noqa: E402
import dk_quick_action  # noqa: E402
import dk_quick_action_icon  # noqa: E402
import dk_secrets_spec  # noqa: E402
import dk_stream  # noqa: E402
import dk_toml_switches  # noqa: E402
import dk_view_spec  # noqa: E402


class SettingsNullOptionalKeysTests(unittest.TestCase):
    """Null means omitted for optional setting keys."""

    def test_null_optional_keys_are_accepted(self) -> None:
        doc = settings_document(
            changed(
                SWITCH, required=None, min=None, max=None, integer=None, pattern=None
            ),
            changed(NUMBER, integer=None, required=None),
        )
        manifest = dk_manifest.parse_manifest(doc, Path("/tmp/tool"))
        self.assertFalse(manifest.settings[0].required)
        self.assertFalse(manifest.settings[1].integer)
        self.assertFalse(manifest.settings[1].required)


class SecretAndSwitchCollisionTests(unittest.TestCase):
    """Reject conflicting target formats and duplicate target keys."""

    def test_conflicting_secret_formats_and_duplicates_refused(self) -> None:
        raw_a = {"id": "a", "label": "A", "target": "~/.cfg/x", "format": "raw"}
        env_a = {
            "id": "ea",
            "label": "EA",
            "target": "~/.cfg/x",
            "format": "env",
            "env_key": "TOKEN",
        }
        toml_a = {
            "id": "ta",
            "label": "TA",
            "target": "~/.cfg/t.toml",
            "format": "toml_key",
            "section": "api",
            "key": "tok",
        }
        pairs = [
            [raw_a, {**raw_a, "id": "b", "label": "B"}],
            [raw_a, env_a],
            [env_a, {**env_a, "id": "eb", "label": "EB"}],
            [toml_a, {**toml_a, "id": "tb", "label": "TB"}],
        ]
        for pair in pairs:
            with self.subTest(pair=pair), self.assertRaises(dk_manifest.ManifestError):
                dk_secrets_spec.parse_secrets(pair)

    def test_duplicate_toml_switches_and_cross_conflicts_refused(self) -> None:
        sw = {
            "id": "a",
            "label": "A",
            "group": "G",
            "help": "H",
            "target": "~/.cfg/shared.toml",
            "section": "sec",
            "key": "flag",
            "default": True,
        }
        with self.assertRaises(dk_manifest.ManifestError):
            dk_toml_switches.parse_toml_switches([sw, {**sw, "id": "b", "label": "B"}])
        env_sec = {
            "id": "e",
            "label": "E",
            "target": "~/.cfg/shared.toml",
            "format": "env",
            "env_key": "K",
        }
        toml_sec = {
            "id": "t",
            "label": "T",
            "target": "~/.cfg/shared.toml",
            "format": "toml_key",
            "section": "sec",
            "key": "flag",
        }
        for sec in (env_sec, toml_sec):
            doc = sample_document(secrets=[sec], toml_switches=[sw])
            with (
                self.subTest(sec=sec["id"]),
                self.assertRaises(dk_manifest.ManifestError),
            ):
                dk_manifest.parse_manifest(doc, Path("/tmp/tool"))


class IconArgvAndBundleContentsTests(unittest.TestCase):
    """Insert '--' before paths in set_icon_argv; lstat Contents before Info.plist."""

    def test_set_icon_argv_inserts_double_dash(self) -> None:
        argv = dk_quick_action_icon.set_icon_argv(
            Path("-img.icns"), Path("-app.workflow")
        )
        self.assertEqual(argv[5], "--")
        self.assertEqual(argv[6:], ["-img.icns", "-app.workflow"])

    def test_bundle_id_and_is_kit_bundle_refuse_symlinked_contents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_contents = root / "real_contents"
            real_contents.mkdir()
            plist = {
                "CFBundleIdentifier": "local.dockkit.example",
                dk_quick_action.MARKER_KEY: True,
            }
            (real_contents / "Info.plist").write_bytes(plistlib.dumps(plist))
            bundle = root / "Fake.app"
            bundle.mkdir()
            os.symlink(real_contents, bundle / "Contents", target_is_directory=True)
            self.assertIsNone(dk_app_open.bundle_id(bundle))
            self.assertFalse(dk_quick_action.is_kit_bundle(bundle))


class OneLineAndArgvAndStdoutTests(unittest.TestCase):
    """One-line validation, None-item argv rejection, and stdout-handling regressions."""

    def test_one_line_and_labels_reject_control_and_separator_chars(self) -> None:
        for bad in ("a\x00b", "a\u202eb", "a\u2028b", "a\u2029b", "a\ud800b"):
            with (
                self.subTest(bad=repr(bad)),
                self.assertRaises(dk_manifest.ManifestError),
            ):
                dk_manifest_fields.one_line(bad, "field")
        doc = sample_document(
            actions={
                "run": {
                    "label": "Run\nNow",
                    "command": ["{python}", "./tool.py", "{item}"],
                    "timeout_seconds": 60,
                    "summary": SAMPLE["summary"],
                }
            }
        )
        for key in ("command", "timeout_seconds", "summary", "undo"):
            doc.pop(key, None)
        with self.assertRaises(dk_manifest.ManifestError):
            dk_manifest.parse_manifest(doc, Path("/tmp/tool"))
        with tempfile.TemporaryDirectory() as tmp:
            tool = Path(tmp)
            write_icons(tool)
            with self.assertRaises(dk_manifest.ManifestError):
                dk_manifest.parse_manifest(
                    sample_document(app={**APP, "help_line": "Help\x07line"}), tool
                )

    def test_item_placeholder_with_none_item_raises_manifest_error(self) -> None:
        manifest = dk_manifest.parse_manifest(SAMPLE, Path("/tmp/tool"))
        with self.assertRaises(dk_manifest.ManifestError):
            dk_argv.action_argv(
                manifest.actions["run"], manifest.tool_dir, None, {"": FAKE_PYTHON}
            )

    def test_unicode_line_separator_does_not_split_stdout_lines(self) -> None:
        doc = sample_document(
            summary={
                "pattern": r"^done: (?P<n>\d+)$",
                "template": "{n} done",
                "sums": {},
            }
        )
        manifest = dk_manifest.parse_manifest(doc, Path("/tmp/tool"))
        self.assertEqual(
            dk_manifest.render_summary(manifest, "prefix\u2028done: 9\r\n", 0),
            "finished (exit 0)",
        )
        spec = dk_view_spec.RecordSpec(
            pattern=re.compile(r"^rec: (?P<dir>\S+)$"), file="m.json"
        )
        self.assertIsNone(dk_stream.record_path(spec, "prefix\u2028rec: sub\r\n"))
        self.assertEqual(dk_stream.record_path(spec, "rec: sub\r\n"), "sub/m.json")


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
