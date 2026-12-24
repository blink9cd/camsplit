"""Shared fixture for the queue and history suites: a fresh state folder per test.

Importing this module puts the kit's ``src/`` and the sibling ``atomic_write`` and
``run_lock`` libraries on ``sys.path``, all derived from this file's own location, because
the kit's modules import the libraries as top-level modules and never locate them
themselves. Every state
folder is made under a temporary folder, never under the real home.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_KIT.parent / "atomic_write"))
sys.path.insert(0, str(_KIT.parent / "run_lock"))
sys.path.insert(0, str(_KIT / "src"))


class StateCase(unittest.TestCase):
    """A temporary home holding a not-yet-made state folder at ``self.state``."""

    def setUp(self) -> None:
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.state = self.home / "state"
        self.items = self.home / "items"
        self.items.mkdir()

    def item(self, name: str) -> Path:
        """Make a folder *name* under the items folder and return its path."""
        path = self.items / name
        path.mkdir()
        return path
