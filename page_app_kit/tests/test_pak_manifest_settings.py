"""Manifest keys for the Settings menu, open-file allowlist, and reserved names.

Tests ``settings_menu``, ``open_file_extensions``, the reserved ``"settings"`` menu item
id, and the ``"open-file"`` native action name in ``pak_manifest``.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pak_fixtures import (  # noqa: E402
    client_document,
    write_client,
    write_document,
)
import pak_manifest  # noqa: E402 - on sys.path once _pak_fixtures is imported
import pak_manifest_extra  # noqa: E402 - on sys.path once _pak_fixtures is imported
from pak_manifest import ManifestError  # noqa: E402


class SettingsKeysCase(unittest.TestCase):
    """An invented client in a temporary folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        write_client(self.folder)

    def document(self, **extra: object) -> dict[str, Any]:
        """The client's document with *extra* keys set."""
        return {**client_document(), **extra}

    def load(self, document: object) -> pak_manifest.Manifest:
        """Write *document* as the manifest and load it."""
        return pak_manifest.load_manifest(write_document(self.folder, document))

    def refused(self, document: object) -> str:
        """The ManifestError message loading *document* raises."""
        with self.assertRaises(ManifestError) as caught:
            self.load(document)
        return str(caught.exception)

    def bake(self, document: object) -> dict[str, Any]:
        """The baked settings for *document*, through JSON."""
        manifest = self.load(document)
        baked = pak_manifest.baked_settings(manifest, Path("/invented/bin/python3"))
        return dict(json.loads(json.dumps(baked)))


class SettingsMenuTest(SettingsKeysCase):
    """``settings_menu``: optional bool, false when absent."""

    def test_defaults_to_false(self) -> None:
        manifest = self.load(client_document())
        self.assertIs(manifest.settings_menu, False)
        self.assertIs(self.bake(client_document())["settings_menu"], False)

    def test_true_and_false_load_and_bake(self) -> None:
        for flag in (True, False):
            with self.subTest(flag=flag):
                doc = self.document(settings_menu=flag)
                self.assertIs(self.load(doc).settings_menu, flag)
                self.assertIs(self.bake(doc)["settings_menu"], flag)

    def test_non_bool_values_are_refused(self) -> None:
        bad_values: tuple[object, ...] = (1, 0, "true", "false", None, [], {})
        for bad in bad_values:
            with self.subTest(bad=bad):
                message = self.refused(self.document(settings_menu=bad))
                self.assertIn("settings_menu", message)


class OpenFileExtensionsTest(SettingsKeysCase):
    """``open_file_extensions``: optional list of up to 16 unique lowercase extensions."""

    def test_defaults_to_empty(self) -> None:
        manifest = self.load(client_document())
        self.assertEqual(manifest.open_file_extensions, ())
        self.assertEqual(self.bake(client_document())["open_file_extensions"], [])

    def test_valid_extensions_load_and_bake_in_order(self) -> None:
        exts = [".toml", ".json", ".txt2", ".a", "." + "z" * 16]
        doc = self.document(open_file_extensions=exts)
        self.assertEqual(self.load(doc).open_file_extensions, tuple(exts))
        self.assertEqual(self.bake(doc)["open_file_extensions"], exts)

    def test_sixteen_extensions_load_and_seventeen_are_refused(self) -> None:
        sixteen = [f".e{n}" for n in range(16)]
        self.assertEqual(
            len(
                self.load(
                    self.document(open_file_extensions=sixteen)
                ).open_file_extensions
            ),
            16,
        )
        seventeen = [f".e{n}" for n in range(17)]
        self.assertIn(
            "16",
            self.refused(self.document(open_file_extensions=seventeen)),
        )

    def test_non_list_values_are_refused(self) -> None:
        bad_values: tuple[object, ...] = (".toml", {}, True, 1, None)
        for bad in bad_values:
            with self.subTest(bad=bad):
                message = self.refused(self.document(open_file_extensions=bad))
                self.assertIn("open_file_extensions", message)

    def test_malformed_extension_entries_are_refused(self) -> None:
        for bad in (
            1,
            None,
            True,
            "",
            ".",
            "toml",
            ".TOML",
            ".Toml",
            "..toml",
            ".tar.gz",
            ".to-ml",
            ".to_ml",
            ".to/ml",
            ".to\x00ml",
            ".é",
            "." + "a" * 17,
        ):
            with self.subTest(bad=bad):
                message = self.refused(self.document(open_file_extensions=[bad]))
                self.assertIn("open_file_extensions", message)

    def test_duplicate_extensions_are_refused(self) -> None:
        message = self.refused(self.document(open_file_extensions=[".toml", ".toml"]))
        self.assertIn("twice", message)

    def test_denied_launcher_extensions_are_refused(self) -> None:
        for denied in pak_manifest_extra.DENIED_OPEN_FILE_EXTENSIONS:
            with self.subTest(denied=denied):
                message = self.refused(self.document(open_file_extensions=[denied]))
                self.assertIn(denied, message)


class ReservedNamesTest(SettingsKeysCase):
    """``settings`` is a reserved menu item id; ``open-file`` is a native action."""

    def test_settings_menu_item_id_is_refused(self) -> None:
        item = {"item": "settings", "title": "Settings…", "key": ""}
        message = self.refused(self.document(menu_items=[item]))
        self.assertIn("settings", message)

    def test_open_file_action_name_is_refused(self) -> None:
        doc = self.document()
        doc["actions"]["open-file"] = {
            "command": ["{python}", "./backend/run.py", "{request}"],
            "timeout_seconds": 30,
            "cancelable": False,
        }
        message = self.refused(doc)
        self.assertIn("open-file", message)

    def test_malformed_document_new_title_is_refused(self) -> None:
        for bad in ("", "x" * 41, "bad\ntitle", "bad\u202etitle"):
            with self.subTest(bad=bad):
                doc = self.document(document={"kind": "folder", "new_title": bad})
                self.assertIn("document.new_title", self.refused(doc))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
