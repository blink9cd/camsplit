"""dk_app_layout: the Dock app's names, Info.plist keys and baked settings, from a manifest.

Pure: nothing here builds, signs or installs. The settings document is held to the Swift
app's own decoding fixture, ``app/Tests/DockCoreTests/Fixtures/settings.json``: the same
keys at every level, and the same JSON kind for every value.
"""

from __future__ import annotations

import json
import plistlib
import shutil
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _dk_fixtures import ManifestCase, sample_document  # noqa: E402
from _dk_settings_fixtures import ALL, CHOICE, NUMBER, SWITCH, TEXT  # noqa: E402
import dk_app_layout  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported

_KIT = Path(__file__).resolve().parent.parent
_SAMPLES = _KIT / "samples"
_SWIFT_SETTINGS = (
    _KIT / "app" / "Tests" / "DockCoreTests" / "Fixtures" / "settings.json"
)
_INTERPRETER = "/opt/invented/bin/python3"
#: An installing shell's PATH, invented.
_INSTALL_PATH = "/usr/bin:/bin"


def _shape(value: object) -> object:
    """*value*'s JSON shape: each object's keys with their shapes, else the value's kind."""
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(item) for item in value[:1]]
    return type(value).__name__


def _document_types(extra: dict[str, object]) -> list[dict[str, Any]]:
    """The document types *extra* declares, checked to be a list."""
    types = extra["CFBundleDocumentTypes"]
    assert isinstance(types, list)
    return types


class SampleCase(ManifestCase):
    """The sample manifest and its icons, copied into a temporary tool folder."""

    def setUp(self) -> None:
        super().setUp()
        shutil.copytree(_SAMPLES / "icon", self.tool_dir / "icon")
        shutil.copy2(_SAMPLES / "manifest.json", self.tool_dir / "manifest.json")
        self.manifest = dk_manifest.load_manifest(self.tool_dir / "manifest.json")
        self.entry = self.tool_dir / "example_entry.py"


class LayoutTest(SampleCase):
    """layout_for: the bundle's names, derived from the manifest."""

    def test_names(self) -> None:
        layout = dk_app_layout.layout_for(self.manifest)
        self.assertEqual(layout.bundle_id, "local.dockkit.example-tool")
        self.assertEqual(layout.display_name, "Example Tool")
        self.assertEqual(layout.executable, "dock-kit-app")
        self.assertEqual(layout.version, dk_app_layout.KIT_VERSION)
        self.assertEqual(layout.app_name, "Example Tool.app")

    def test_scheme(self) -> None:
        self.assertEqual(dk_app_layout.scheme_for(self.manifest), "example-tool-dock")

    def test_a_manifest_without_an_app_has_no_layout(self) -> None:
        bare = self.load(sample_document())
        with self.assertRaises(dk_app_layout.NoAppSection) as caught:
            dk_app_layout.layout_for(bare)
        self.assertIn("no app section", str(caught.exception))


class PlistExtraTest(SampleCase):
    """plist_extra: the icon, the one URL scheme, and document types that claim nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.extra = dk_app_layout.plist_extra(self.manifest)

    def test_the_icon_file(self) -> None:
        self.assertEqual(self.extra["CFBundleIconFile"], "AppIcon")

    def test_one_url_scheme(self) -> None:
        self.assertEqual(
            self.extra["CFBundleURLTypes"],
            [
                {
                    "CFBundleURLName": "local.dockkit.example-tool",
                    "CFBundleURLSchemes": ["example-tool-dock"],
                }
            ],
        )

    def test_document_types_take_a_drop_and_claim_nothing(self) -> None:
        (entry,) = _document_types(self.extra)
        self.assertEqual(entry["CFBundleTypeRole"], "Viewer")
        self.assertEqual(entry["LSHandlerRank"], "None")
        self.assertEqual(entry["LSItemContentTypes"], ["public.folder"])

    def test_extensions_map_through_the_quick_action_table(self) -> None:
        document = json.loads((self.tool_dir / "manifest.json").read_text("utf-8"))
        document["accepts"] = {"folders": False, "extensions": [".mp3", ".xyz"]}
        manifest = self.load(document)
        (entry,) = _document_types(dk_app_layout.plist_extra(manifest))
        self.assertEqual(entry["LSItemContentTypes"], ["public.mp3", "public.data"])

    def test_every_value_is_a_plist_value(self) -> None:
        # plistlib refuses a mapping proxy or a tuple nested as a value.
        self.assertIsInstance(plistlib.dumps(dict(self.extra)), bytes)


class SettingsTest(SampleCase):
    """settings_document: what the app reads from ``dock-app.json``."""

    def setUp(self) -> None:
        super().setUp()
        self.document = dk_app_layout.settings_document(
            self.manifest, _INTERPRETER, self.entry, None
        )

    def test_values(self) -> None:
        self.assertEqual(
            self.document,
            {
                "name": "example-tool",
                "display_name": "Example Tool",
                "scheme": "example-tool-dock",
                "interpreter": _INTERPRETER,
                "entry": str(self.entry.resolve()),
                "accepts": {"folders": True, "extensions": []},
            },
        )

    def test_the_entry_is_resolved(self) -> None:
        relative = Path("tool") / "dock" / "example_entry.py"
        document = dk_app_layout.settings_document(
            self.manifest, _INTERPRETER, relative, None
        )
        self.assertTrue(Path(str(document["entry"])).is_absolute())

    def test_settings_document_records_the_install_path(self) -> None:
        document = dk_app_layout.settings_document(
            self.manifest, _INTERPRETER, self.entry, _INSTALL_PATH
        )
        self.assertEqual(document["path"], _INSTALL_PATH)

    def test_settings_document_leaves_out_an_absent_path(self) -> None:
        self.assertNotIn("path", self.document)

    def test_the_bytes_carry_the_install_path(self) -> None:
        data = dk_app_layout.settings_bytes(
            self.manifest, _INTERPRETER, self.entry, _INSTALL_PATH
        )
        self.assertEqual(json.loads(data)["path"], _INSTALL_PATH)

    def test_the_bytes_match_the_swift_fixture_shape(self) -> None:
        written: dict[str, Any] = json.loads(
            dk_app_layout.settings_bytes(self.manifest, _INTERPRETER, self.entry, None)
        )
        written["accepts"]["extensions"] = [".mp3"]
        fixture = json.loads(_SWIFT_SETTINGS.read_text(encoding="utf-8"))
        self.assertEqual(_shape(written), _shape(fixture))

    def test_the_bytes_are_ascii(self) -> None:
        document = json.loads((self.tool_dir / "manifest.json").read_text("utf-8"))
        document["app"]["display_name"] = "Exämple"
        manifest = self.load(document)
        data = dk_app_layout.settings_bytes(manifest, _INTERPRETER, self.entry, None)
        self.assertTrue(data.isascii())
        self.assertEqual(json.loads(data)["display_name"], "Exämple")


class DeclaredSettingsTest(SampleCase):
    """A manifest that declares settings bakes them; one without bakes as before."""

    def bake(self, **changes: object) -> dict[str, Any]:
        """The settings document for the sample manifest with *changes* applied."""
        document = json.loads((self.tool_dir / "manifest.json").read_text("utf-8"))
        document.update(changes)
        manifest = self.load(document)
        return dk_app_layout.settings_document(manifest, _INTERPRETER, self.entry, None)

    def test_without_settings_no_key_is_written(self) -> None:
        document = self.bake()
        self.assertNotIn("settings", document)
        self.assertNotIn("collapsed_groups", document)

    def test_declared_settings_are_baked(self) -> None:
        document = self.bake(**self.declaring(list(ALL), ["Encode"]))
        self.assertEqual(document["collapsed_groups"], ["Encode"])
        baked = document["settings"]
        assert isinstance(baked, list)
        self.assertEqual([entry["key"] for entry in baked], [d["key"] for d in ALL])
        self.assertEqual(baked[0], SWITCH)
        self.assertEqual(baked[1], CHOICE)
        self.assertEqual(baked[4], TEXT)
        number = dict(NUMBER, min=0.0, max=51.0)
        self.assertEqual(baked[2], number)

    def test_expand_is_baked_by_name_and_only_when_set(self) -> None:
        accepts: dict[str, object] = {"folders": True, "extensions": [".mov"]}
        for written, baked in ((True, "files"), ("files-recursive", "files-recursive")):
            with self.subTest(written=written):
                self.assertEqual(
                    self.bake(accepts=accepts | {"expand": written})["accepts"],
                    accepts | {"expand": baked},
                )
        plain = self.bake(accepts=accepts | {"expand": False})["accepts"]
        self.assertEqual(plain, accepts)

    def test_no_collapsed_groups_bakes_an_empty_list(self) -> None:
        document = self.bake(**self.declaring([SWITCH], None))
        self.assertEqual(document["collapsed_groups"], [])

    def test_baked_settings_are_json(self) -> None:
        manifest_changes = self.declaring(list(ALL), ["Split"])
        document = self.bake(**manifest_changes)
        self.assertEqual(json.loads(json.dumps(document)), document)

    def declaring(
        self, settings: list[dict[str, Any]], collapsed: list[str] | None
    ) -> dict[str, object]:
        """Top-level changes declaring *settings*, `{settings}` in the run command."""
        document = json.loads((self.tool_dir / "manifest.json").read_text("utf-8"))
        run = document["actions"]["run"]
        run["command"] = [*run["command"], "{settings}"]
        changes: dict[str, object] = {
            "actions": document["actions"],
            "settings": settings,
        }
        if collapsed is not None:
            changes["collapsed_groups"] = collapsed
        return changes


class PortableSettingsTest(SampleCase):
    """Portable Homebrew settings: formula + relpaths only, zero machine paths."""

    _HOMEBREW = {
        "formula": "example-tool",
        "python_rel": "libexec/venv/bin/python",
        "entry_rel": "libexec/dock/example_entry.py",
    }

    def test_portable_document_writes_homebrew_and_omits_local_paths(self) -> None:
        document = dk_app_layout.settings_document(
            self.manifest,
            None,
            None,
            _INSTALL_PATH,
            homebrew=self._HOMEBREW,
        )
        self.assertEqual(document["homebrew"], self._HOMEBREW)
        self.assertNotIn("interpreter", document)
        self.assertNotIn("entry", document)
        self.assertNotIn("path", document)
        self.assertEqual(document["name"], "example-tool")

    def test_portable_bytes_are_ascii_json_with_zero_machine_paths(self) -> None:
        raw = dk_app_layout.settings_bytes(
            self.manifest, None, None, None, homebrew=self._HOMEBREW
        )
        text = raw.decode("ascii")
        self.assertNotIn(str(self.tool_dir), text)
        parsed = json.loads(text)
        self.assertEqual(parsed["homebrew"], self._HOMEBREW)

    def test_non_portable_requires_interpreter_and_entry(self) -> None:
        with self.assertRaises(ValueError):
            dk_app_layout.settings_document(self.manifest, None, self.entry, None)
        with self.assertRaises(ValueError):
            dk_app_layout.settings_document(self.manifest, "", self.entry, None)
        with self.assertRaises(ValueError):
            dk_app_layout.settings_document(self.manifest, _INTERPRETER, None, None)

    def test_homebrew_rejects_missing_or_extra_keys(self) -> None:
        with self.assertRaises(ValueError):
            dk_app_layout.settings_document(
                self.manifest, None, None, None, homebrew={"formula": "example-tool"}
            )
        extra = {**self._HOMEBREW, "extra": "nope"}
        with self.assertRaises(ValueError):
            dk_app_layout.settings_document(
                self.manifest, None, None, None, homebrew=extra
            )

    def test_homebrew_rejects_invalid_formula_tokens(self) -> None:
        bad_formulas = [
            "",
            "Example",
            "1tool",
            "tool_name",
            "tool--name",
            "-tool",
            "tool-",
            "tool name",
            "tool/sub",
        ]
        for formula in bad_formulas:
            with self.subTest(formula=formula), self.assertRaises(ValueError):
                dk_app_layout.settings_document(
                    self.manifest,
                    None,
                    None,
                    None,
                    homebrew={**self._HOMEBREW, "formula": formula},
                )

    def test_homebrew_rejects_unsafe_relative_paths(self) -> None:
        bad_paths = [
            "",
            "/opt/homebrew/bin/python",
            "~/libexec/dock.py",
            "../libexec/dock.py",
            "libexec/../dock.py",
            "libexec/./dock.py",
            "libexec//dock.py",
            "libexec/dock.py/",
            "libexec\\dock.py",
            "libexec/dock\n.py",
            "libexec/dock\x7f.py",
        ]
        for key in ("python_rel", "entry_rel"):
            for bad in bad_paths:
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    dk_app_layout.settings_document(
                        self.manifest,
                        None,
                        None,
                        None,
                        homebrew={**self._HOMEBREW, key: bad},
                    )
        for outside in ("libexec", "bin/dock.py", "share/dock/dock.py"):
            with self.subTest(entry_rel=outside), self.assertRaises(ValueError):
                dk_app_layout.settings_document(
                    self.manifest,
                    None,
                    None,
                    None,
                    homebrew={**self._HOMEBREW, "entry_rel": outside},
                )


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
