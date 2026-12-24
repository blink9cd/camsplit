"""Manifest keys for ``secrets``, ``doctor_action``, and their reserved names.

Tests ``secrets`` validation (unique ids, safe ``~/`` relative targets, ``env_key`` format,
owner-only ``mode``, labels and help text), ``doctor_action`` validation against declared
actions, baking, ``describe`` output, and reserved native/menu names.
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
from pak_manifest import ManifestError  # noqa: E402


def _secret(**overrides: object) -> dict[str, object]:
    """One valid secret entry with optional overrides."""
    entry: dict[str, object] = {
        "id": "tmdb-token",
        "label": "TMDB Read Access Token",
        "target": "~/.config/example/tmdb.env",
    }
    entry.update(overrides)
    return entry


class SecretsCase(unittest.TestCase):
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


class SecretsManifestTest(SecretsCase):
    """``secrets``: optional list of up to 16 declared secret targets under ``~/``."""

    def test_defaults_to_empty(self) -> None:
        manifest = self.load(client_document())
        self.assertEqual(manifest.secrets, ())
        self.assertEqual(self.bake(client_document())["secrets"], [])
        self.assertNotIn("secrets:", pak_manifest.describe(manifest))

    def test_valid_secrets_load_bake_and_describe(self) -> None:
        doc = self.document(
            secrets=[
                _secret(
                    help="Paste your v4 token.\nStored locally.",
                    env_key="EXAMPLE_TMDB_TOKEN",
                    mode="0600",
                ),
                _secret(
                    id="raw-key",
                    label="Raw Key",
                    target="~/.config/example/raw.token",
                    env_key=None,
                    mode=0o400,
                ),
            ]
        )
        manifest = self.load(doc)
        self.assertEqual(len(manifest.secrets), 2)
        first, second = manifest.secrets
        self.assertEqual(first.id, "tmdb-token")
        self.assertEqual(first.label, "TMDB Read Access Token")
        self.assertEqual(first.help, "Paste your v4 token.\nStored locally.")
        self.assertEqual(first.target, "~/.config/example/tmdb.env")
        self.assertEqual(first.env_key, "EXAMPLE_TMDB_TOKEN")
        self.assertEqual(first.mode, 0o600)
        self.assertEqual(second.help, "")
        self.assertIsNone(second.env_key)
        self.assertEqual(second.mode, 0o400)

        baked = self.bake(doc)["secrets"]
        self.assertEqual(
            baked,
            [
                {
                    "id": "tmdb-token",
                    "label": "TMDB Read Access Token",
                    "help": "Paste your v4 token.\nStored locally.",
                    "target": "~/.config/example/tmdb.env",
                    "env_key": "EXAMPLE_TMDB_TOKEN",
                    "mode": 0o600,
                },
                {
                    "id": "raw-key",
                    "label": "Raw Key",
                    "help": "",
                    "target": "~/.config/example/raw.token",
                    "env_key": None,
                    "mode": 0o400,
                },
            ],
        )
        report = pak_manifest.describe(manifest)
        self.assertIn("secrets:", report)
        self.assertIn("  tmdb-token: ~/.config/example/tmdb.env (mode 0600)", report)
        self.assertIn("  raw-key: ~/.config/example/raw.token (mode 0400)", report)

    def test_sixteen_secrets_load_and_seventeen_are_refused(self) -> None:
        sixteen = [
            _secret(id=f"s-{n}", target=f"~/.config/example/s{n}.env")
            for n in range(16)
        ]
        self.assertEqual(len(self.load(self.document(secrets=sixteen)).secrets), 16)
        seventeen = [
            _secret(id=f"s-{n}", target=f"~/.config/example/s{n}.env")
            for n in range(17)
        ]
        self.assertIn("16", self.refused(self.document(secrets=seventeen)))

    def test_non_list_and_bad_entry_shape_are_refused(self) -> None:
        bad_values: tuple[object, ...] = ("x", {}, True, 1, None)
        for bad in bad_values:
            with self.subTest(bad=bad):
                self.assertIn("secrets", self.refused(self.document(secrets=bad)))
        self.assertIn("JSON object", self.refused(self.document(secrets=["bad"])))
        self.assertIn("unknown", self.refused(self.document(secrets=[_secret(x=1)])))
        missing = _secret()
        del missing["target"]
        self.assertIn("target", self.refused(self.document(secrets=[missing])))

    def test_invalid_and_duplicate_ids_are_refused(self) -> None:
        for bad in ("", "Bad", "1abc", "-abc", "a_b", "a" * 33, 5):
            with self.subTest(bad=bad):
                msg = self.refused(self.document(secrets=[_secret(id=bad)]))
                self.assertIn("id", msg)
        dup = [_secret(id="tok", target="~/.a"), _secret(id="tok", target="~/.b")]
        self.assertIn("twice", self.refused(self.document(secrets=dup)))

    def test_invalid_label_and_help_are_refused(self) -> None:
        for bad_label in ("", "   ", "a" * 81, "bad\nline", "bad\u200bzw", 3):
            with self.subTest(bad_label=bad_label):
                msg = self.refused(self.document(secrets=[_secret(label=bad_label)]))
                self.assertIn("label", msg)
        for bad_help in ("a" * 401, "bad\x00nul", "bad\u202ebidi", "bad\ttab", 3):
            with self.subTest(bad_help=bad_help):
                msg = self.refused(self.document(secrets=[_secret(help=bad_help)]))
                self.assertIn("help", msg)

    def test_invalid_and_duplicate_targets_are_refused(self) -> None:
        for bad in (
            "",
            "/etc/passwd",
            "relative/path",
            "~/",
            "~//etc/passwd",
            "~/.config/dir/",
            "~/../outside",
            "~/.config/../outside",
            "~/.config/./token",
            "~/.config\\token",
            "~/.config/tok\x00en",
            "~/.config/tok\nen",
            "~/.config/tok\u200ben",
            123,
        ):
            with self.subTest(bad=bad):
                msg = self.refused(self.document(secrets=[_secret(target=bad)]))
                self.assertIn("target", msg)
        dup = [
            _secret(id="first", target="~/.config/App/Token.env"),
            _secret(id="second", target="~/.config/app/token.env"),
        ]
        self.assertIn("target", self.refused(self.document(secrets=dup)))

    def test_invalid_env_key_is_refused(self) -> None:
        for bad in ("", "lower", "1BAD", "BAD-KEY", "BAD KEY", "A" * 65, 123):
            with self.subTest(bad=bad):
                msg = self.refused(self.document(secrets=[_secret(env_key=bad)]))
                self.assertIn("env_key", msg)

    def test_invalid_mode_is_refused(self) -> None:
        for bad in (
            True,
            3.14,
            "600",
            "0800",
            "0644",
            "0700",
            "0200",
            0o644,
            0o700,
            0o200,
            0o1600,
            None,
        ):
            with self.subTest(bad=bad):
                msg = self.refused(self.document(secrets=[_secret(mode=bad)]))
                self.assertIn("mode", msg)


class DoctorActionManifestTest(SecretsCase):
    """``doctor_action``: optional action name referencing a declared action."""

    def test_defaults_to_none(self) -> None:
        manifest = self.load(client_document())
        self.assertIsNone(manifest.doctor_action)
        self.assertIsNone(self.bake(client_document())["doctor_action"])
        self.assertNotIn("doctor action:", pak_manifest.describe(manifest))

    def test_valid_doctor_action_loads_bakes_and_describes(self) -> None:
        doc = self.document(doctor_action="gaps")
        manifest = self.load(doc)
        self.assertEqual(manifest.doctor_action, "gaps")
        self.assertEqual(self.bake(doc)["doctor_action"], "gaps")
        self.assertIn("doctor action: gaps", pak_manifest.describe(manifest))

    def test_null_doctor_action_is_accepted_as_none(self) -> None:
        doc = self.document(doctor_action=None)
        self.assertIsNone(self.load(doc).doctor_action)

    def test_invalid_or_unknown_doctor_action_is_refused(self) -> None:
        bad_values: tuple[object, ...] = ("", "nonexistent", 42, True, [])
        for bad in bad_values:
            with self.subTest(bad=bad):
                msg = self.refused(self.document(doctor_action=bad))
                self.assertIn("doctor_action", msg)


class SecretsAndDoctorReservedNamesTest(SecretsCase):
    """``doctor`` is a reserved menu item; secret actions are native actions."""

    def test_doctor_menu_item_id_is_refused(self) -> None:
        item = {"item": "doctor", "title": "Doctor…", "key": ""}
        message = self.refused(self.document(menu_items=[item]))
        self.assertIn("doctor", message)

    def test_secret_native_action_names_are_refused(self) -> None:
        for name in ("open-secret-sheet", "secret-status"):
            with self.subTest(name=name):
                doc = self.document()
                doc["actions"][name] = {
                    "command": ["{python}", "./backend/run.py", "{request}"],
                    "timeout_seconds": 30,
                    "cancelable": False,
                }
                message = self.refused(doc)
                self.assertIn(name, message)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
