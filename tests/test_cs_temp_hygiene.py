"""The area suite leaves nothing behind in the system temp dir.

Its cases built their fixture trees with bare ``mkdtemp()`` calls nothing removed, so
every run of camsplit's suite left a few dozen trees in the per-user temp dir, once per
gate of this folder. This case runs that suite in a child whose temp dir is a fresh empty
folder, and requires the folder to be empty again when the child exits.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_SUITE_DIR = Path(__file__).resolve().parent
#: The suite module checked; a later leaking module would get its own entry here.
_SUITES = ("test_cs_area",)
#: Seconds the child may take to run the suite on a loaded machine.
_CHILD_TIMEOUT_SECONDS = 300.0


def _child_env(temp: str) -> dict[str, str]:
    """This environment, with every temp-dir variable ``tempfile`` reads set to *temp*."""
    env = dict(os.environ)
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = temp
    return env


class SuiteLeavesNoTempTreesTest(unittest.TestCase):
    """Each listed suite, run to completion, removes every temp tree it made."""

    def test_the_area_suite_leaves_its_temp_dir_empty(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # The child's output goes to an anonymous file, not a pipe: a timeout cannot
        # bound a pipe a surviving grandchild still holds open, and a file has no
        # reader to block, so RL005's hazard is absent here.
        with tempfile.TemporaryFile() as log:
            done = subprocess.run(  # reliability: ignore[RL005] stdout is a file, not a pipe
                [sys.executable, "-m", "unittest", "-q", *_SUITES],
                cwd=_SUITE_DIR,
                env=_child_env(temp.name),
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=_CHILD_TIMEOUT_SECONDS,
            )
            log.seek(0)
            output = log.read().decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, output)
        self.assertEqual(sorted(os.listdir(temp.name)), [])


if __name__ == "__main__":
    unittest.main()
