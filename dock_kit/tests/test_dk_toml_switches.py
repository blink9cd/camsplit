"""dk_toml_switches: a manifest's declared TOML boolean switches, accepted or refused."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _dk_seams  # noqa: E402, F401 - puts sibling libraries on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402
from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
import dk_app_layout  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_toml_switches  # noqa: E402 - on sys.path once _dk_fixtures is imported

APPLE_SWITCH: dict[str, Any] = {
    "id": "source_apple",
    "label": "Apple / iTunes",
    "group": "Cover sources",
    "help": "Search Apple Music / iTunes for album covers.",
    "target": "~/.config/example-tool/sources.toml",
    "section": "apple",
    "key": "enabled",
    "default": True,
}

DISCOGS_SWITCH: dict[str, Any] = {
    "id": "source_discogs",
    "label": "Discogs",
    "group": "Cover sources",
    "help": "Search Discogs for album covers.",
    "target": "~/.config/example-tool/sources.toml",
    "section": "provider.discogs",
    "key": "enabled",
    "default": False,
}


def _with_switches(*entries: dict[str, Any]) -> dict[str, Any]:
    """The sample manifest with *entries* as its `toml_switches` list."""
    doc = sample_document()
    doc["toml_switches"] = [copy.deepcopy(entry) for entry in entries]
    return doc


class AcceptTomlSwitchesTests(ManifestCase):
    """Valid TOML switch declarations load into frozen TomlSwitchSpecs."""

    def test_omitted_or_null_toml_switches_is_empty(self) -> None:
        self.assertEqual(self.load(sample_document()).toml_switches, ())
        doc = sample_document()
        doc["toml_switches"] = None
        self.assertEqual(self.load(doc).toml_switches, ())

    def test_valid_switches_parse_in_order(self) -> None:
        specs = self.load(_with_switches(APPLE_SWITCH, DISCOGS_SWITCH)).toml_switches
        self.assertEqual(
            specs,
            (
                dk_toml_switches.TomlSwitchSpec(
                    id="source_apple",
                    label="Apple / iTunes",
                    group="Cover sources",
                    help="Search Apple Music / iTunes for album covers.",
                    target="~/.config/example-tool/sources.toml",
                    section="apple",
                    key="enabled",
                    default=True,
                ),
                dk_toml_switches.TomlSwitchSpec(
                    id="source_discogs",
                    label="Discogs",
                    group="Cover sources",
                    help="Search Discogs for album covers.",
                    target="~/.config/example-tool/sources.toml",
                    section="provider.discogs",
                    key="enabled",
                    default=False,
                ),
            ),
        )

    def test_serialize_and_bake_into_dock_app_json(self) -> None:
        write_icons(self.tool_dir)
        doc = phase2_document(
            toml_switches=[
                copy.deepcopy(APPLE_SWITCH),
                copy.deepcopy(DISCOGS_SWITCH),
            ]
        )
        manifest = self.load(doc)
        baked = dk_app_layout.settings_document(
            manifest, "/usr/bin/python3", self.root / "entry.py", None
        )
        self.assertEqual(
            baked["toml_switches"],
            [APPLE_SWITCH, DISCOGS_SWITCH],
        )

    def test_dock_app_json_omits_toml_switches_when_undeclared(self) -> None:
        write_icons(self.tool_dir)
        manifest = self.load(phase2_document())
        baked = dk_app_layout.settings_document(
            manifest, "/usr/bin/python3", self.root / "entry.py", None
        )
        self.assertNotIn("toml_switches", baked)


class RefuseTomlSwitchesTests(ManifestCase):
    """Malformed or unsafe TOML switch declarations are refused with clear messages."""

    def _refuses(self, document: object, snippet: str) -> None:
        self.assertIn(snippet, self.refused(document))

    def test_empty_or_oversized_list_refused(self) -> None:
        self._refuses(_with_switches(), "1 to")
        many = [
            {**APPLE_SWITCH, "id": f"sw_{i}"}
            for i in range(dk_toml_switches.MAX_TOML_SWITCHES + 1)
        ]
        self._refuses(_with_switches(*many), "1 to")

    def test_duplicate_id_refused(self) -> None:
        self._refuses(_with_switches(APPLE_SWITCH, APPLE_SWITCH), "repeats")

    def test_bad_id_refused(self) -> None:
        for bad in ("", "BadKey", "1abc", "a-b", "a" * 41, 123):
            with self.subTest(bad=bad):
                self._refuses(
                    _with_switches({**APPLE_SWITCH, "id": bad}), "toml_switches[0].id"
                )

    def test_bad_label_group_or_help_refused(self) -> None:
        self._refuses(
            _with_switches({**APPLE_SWITCH, "label": "x" * 81}),
            "toml_switches[0].label",
        )
        self._refuses(
            _with_switches({**APPLE_SWITCH, "label": "line1\nline2"}),
            "toml_switches[0].label",
        )
        self._refuses(
            _with_switches({**APPLE_SWITCH, "group": "x" * 81}),
            "toml_switches[0].group",
        )
        self._refuses(
            _with_switches({**APPLE_SWITCH, "group": ""}),
            "toml_switches[0].group",
        )
        self._refuses(
            _with_switches({**APPLE_SWITCH, "help": "line1\nline2"}),
            "toml_switches[0].help",
        )
        self._refuses(
            _with_switches({**APPLE_SWITCH, "help": ""}),
            "toml_switches[0].help",
        )

    def test_target_must_be_under_home_without_traversal(self) -> None:
        bad_targets = (
            "",
            "/etc/passwd",
            "relative/path.toml",
            "~/",
            "~/../.ssh/config",
            "~/.config/../../etc/hosts",
            "~/.config/./sources.toml",
            "~/.config//sources.toml",
            "~/.config/sources.toml/",
            "~/.config/bad space.toml",
            "~/" + "a" * 257,
            42,
        )
        for bad in bad_targets:
            with self.subTest(bad=bad):
                self._refuses(
                    _with_switches({**APPLE_SWITCH, "target": bad}),
                    "toml_switches[0].target",
                )

    def test_bad_section_or_key_refused(self) -> None:
        for bad in ("", None, ".a", "a.", "a..b", "bad section", "a" * 121, 7):
            with self.subTest(section=bad):
                self._refuses(
                    _with_switches({**APPLE_SWITCH, "section": bad}),
                    "toml_switches[0].section",
                )
        for bad in ("", None, "bad key", "a.b", "a" * 65, 7):
            with self.subTest(key=bad):
                self._refuses(
                    _with_switches({**APPLE_SWITCH, "key": bad}),
                    "toml_switches[0].key",
                )

    def test_bad_default_refused(self) -> None:
        bad_values: tuple[object, ...] = ("true", 1, 0, None, [])
        for bad in bad_values:
            with self.subTest(default=bad):
                self._refuses(
                    _with_switches({**APPLE_SWITCH, "default": bad}),
                    "toml_switches[0].default",
                )

    def test_missing_or_unknown_keys_refused(self) -> None:
        self._refuses(_with_switches({**APPLE_SWITCH, "extra": 1}), "unknown key")
        for key in APPLE_SWITCH:
            missing = {k: v for k, v in APPLE_SWITCH.items() if k != key}
            with self.subTest(missing=key):
                self._refuses(_with_switches(missing), "missing key")


_JSON_VALUE = st.recursive(
    st.none() | st.booleans() | st.integers(-10, 10) | st.text(max_size=24),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=12,
)


class FuzzParseTomlSwitchesTests(unittest.TestCase):
    """Property test for the `# fuzz-target` `dk_toml_switches.parse_toml_switches`."""

    @given(document=_JSON_VALUE)
    def test_fuzz_parse_toml_switches(self, document: object) -> None:
        try:
            specs = dk_toml_switches.parse_toml_switches(document)
        except dk_manifest.ManifestError:
            return
        self.assertGreaterEqual(len(specs), 1)
        self.assertLessEqual(len(specs), dk_toml_switches.MAX_TOML_SWITCHES)
        for spec in specs:
            self.assertTrue(spec.target.startswith("~/"))
            self.assertNotIn("..", spec.target.split("/"))
            self.assertIsInstance(spec.default, bool)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
