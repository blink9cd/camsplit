"""Stand-in programs for the suites: a fake tool written into a test's own bin folder.

A suite points PATH at the folder it writes fakes into, so no test runs a real ffmpeg or
ffprobe from the host. Each fake is a shebang script run by this same interpreter.
`FakeToolsCase` is the shared base for suites that run fake tools; it holds no tests.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

#: rwxr-xr-x: the user who wrote a fake may rewrite it, and anyone may run it.
EXECUTABLE_MODE = 0o755


def write_fake_tool(bin_dir: Path, name: str, body: str) -> Path:
    """Write an executable Python script called `name` into bin_dir and return its path.

    `body` is the script's Python source; it runs under this interpreter, whatever
    python the host's PATH would otherwise find.
    """
    path = bin_dir / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8", newline="\n")
    path.chmod(EXECUTABLE_MODE)
    return path


class FakeToolsCase(unittest.TestCase):
    """A temporary folder whose bin/ is the whole PATH, so no host tool can run.

    `scratch` names a run folder's clock scratch inside it, not yet created.
    """

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.scratch = self.tmp / "run-01" / ".scratch" / "clock"
        self.enterContext(mock.patch.dict(os.environ, {"PATH": str(self.bin)}))

    def _fake(self, name: str, body: str) -> None:
        """Write the fake tool `name` with Python source `body` into this case's bin/."""
        write_fake_tool(self.bin, name, body)
