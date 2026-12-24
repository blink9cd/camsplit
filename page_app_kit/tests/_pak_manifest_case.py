"""The base case and edit helpers the manifest suites share.

`ClientCase` writes the invented client (``_pak_fixtures``) into a fresh temporary folder
for each test; `with_key` and `without_key` are the document edits its helpers apply.
It holds no test of its own, so importing it into a suite adds none.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from collections.abc import Callable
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


def with_key(key: str, value: object) -> Callable[[dict[str, Any]], None]:
    """An edit setting *key* to *value*."""

    def edit(document: dict[str, Any]) -> None:
        document[key] = value

    return edit


def without_key(key: str) -> Callable[[dict[str, Any]], None]:
    """An edit removing *key*."""

    def edit(document: dict[str, Any]) -> None:
        del document[key]

    return edit


class ClientCase(unittest.TestCase):
    """A temporary folder holding the invented client."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.path = write_client(self.folder)

    def load(self, document: object) -> pak_manifest.Manifest:
        """Write *document* as the manifest and load it."""
        return pak_manifest.load_manifest(write_document(self.folder, document))

    def refused(self, document: object) -> str:
        """The ManifestError message loading *document* raises."""
        with self.assertRaises(ManifestError) as caught:
            self.load(document)
        return str(caught.exception)

    def edited(self, edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """The client's document after *edit* changes it in place."""
        document = client_document()
        edit(document)
        return document

    def edited_action(self, edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """The client's document after *edit* changes its ``fill`` action in place."""
        document = client_document()
        actions = document["actions"]
        assert isinstance(actions, dict)
        edit(actions["fill"])
        return document
