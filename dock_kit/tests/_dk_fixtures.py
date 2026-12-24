"""Shared fixtures for the dock manifest suites: a sample document and a manifest writer.

The one real-shaped document is a command-line tool's, used only as test data: the kit
itself names no tool. Every manifest is written into a temporary folder.

Importing this module puts the kit's ``src/`` on ``sys.path``; the kit is vendored, so the
folder is derived from this file's own location.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import dk_manifest  # noqa: E402 - imported once src/ is on sys.path above

SAMPLE: dict[str, Any] = {
    "name": "lyricstool",
    "action_title": "Find lyrics",
    "accepts": {"folders": True, "extensions": []},
    "command": [
        "{python}",
        "../lyricstool.py",
        "album",
        "--album",
        "{item}",
        "--mode",
        "run",
    ],
    "timeout_seconds": 3600,
    "summary": {
        "pattern": (
            "^synced (?P<synced>\\d+) · unsynced (?P<unsynced>\\d+) · "
            "unchanged (?P<unchanged>\\d+) · not found (?P<not_found>\\d+) .*· "
            "errors (?P<errors>\\d+) · flagged (?P<flagged>\\d+)"
        ),
        "sums": {
            "got": ["synced", "unsynced"],
            "look": ["not_found", "errors", "flagged"],
        },
        "template": "{got} got lyrics, {look} need a look",
    },
    "undo": [
        "{python}",
        "../lyricstool.py",
        "album",
        "--album",
        "{item}",
        "--mode",
        "undo",
    ],
}

#: The counts line from the album doc's "What goes to stdout and stderr" section.
COUNTS_LINE = (
    "synced 3 · unsynced 1 · unchanged 4 · not found 1 · no lyrics expected 0 · "
    "silent 0 · kept existing 0 · removed 0 · errors 0 · flagged 1 · genius: absent"
)


def sample_document(**changes: object) -> dict[str, Any]:
    """A deep copy of SAMPLE with top-level *changes* applied."""
    document = copy.deepcopy(SAMPLE)
    document.update(changes)
    return document


def sample_summary(**changes: object) -> dict[str, Any]:
    """A deep copy of SAMPLE's summary with *changes* applied."""
    summary = copy.deepcopy(SAMPLE["summary"])
    summary.update(changes)
    return summary


class ManifestCase(unittest.TestCase):
    """A temporary folder holding a tool folder, with a manifest writer."""

    def setUp(self) -> None:
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.tool_dir = self.root / "tool" / "dock"
        self.tool_dir.mkdir(parents=True)

    def write(self, document: object) -> Path:
        """Write *document* as the tool's manifest and return its path."""
        path = self.tool_dir / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        return path

    def load(self, document: object) -> dk_manifest.Manifest:
        """Write and load *document*."""
        return dk_manifest.load_manifest(self.write(document))

    def refused(self, document: object) -> str:
        """The ManifestError message *document* is refused with."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.load(document)
        return str(caught.exception)
