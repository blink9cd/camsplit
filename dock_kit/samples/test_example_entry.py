"""The sample entry script, run for real across the process boundary.

Every run here points ``HOME`` (or the kit's ``home``) at a temporary folder, so no state
folder or Quick Action lands in the real home, and no run here drains through the real
notifier: the live drain passes a recording one, so no notification is shown.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import example_entry  # noqa: E402 - beside this file; puts the kit on sys.path
from bounded_run import run_bounded  # noqa: E402 - on sys.path once example_entry is

import dk_drain  # noqa: E402 - on sys.path once example_entry is imported
import dk_manifest  # noqa: E402 - on sys.path once example_entry is imported
import dk_spool  # noqa: E402 - on sys.path once example_entry is imported

#: How long one run of the entry script may take.
_RUN_TIMEOUT_SECONDS = 60
_ENTRY = _HERE / "example_entry.py"
_SUMMARY = "2 written, 1 needs a look"


class EntryCase(unittest.TestCase):
    """A temporary home holding one sample album: two files and a subfolder."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.album = self.home / "Sample Album"
        (self.album / "Extras").mkdir(parents=True)
        for name in ("one.txt", "two.txt"):
            (self.album / name).write_bytes(b"x")
        manifest = dk_manifest.load_manifest(_HERE / "manifest.json")
        self.manifest = manifest
        self.state = dk_spool.state_dir(manifest.name, self.home)

    def run_entry(self, *argv: str) -> tuple[int, str]:
        """Run the entry script with *argv* under the temporary HOME; (exit, stdout)."""
        env = {
            **os.environ,
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
        }
        done = run_bounded(
            [sys.executable, str(_ENTRY), *argv],
            timeout=_RUN_TIMEOUT_SECONDS,
            env=env,
        )
        return done.returncode, done.stdout


class EntryScriptTest(EntryCase):
    """The entry script finds the kit and its libraries, and names its own manifest."""

    def test_the_kit_is_importable_from_the_entry(self) -> None:
        self.assertTrue(hasattr(example_entry, "dock_kit"))

    def test_enqueue_then_status_through_the_script(self) -> None:
        code, out = self.run_entry("--mode", "enqueue", "--items", str(self.album))
        self.assertEqual((code, out), (0, "queued 1 item\n"))
        self.assertEqual(len(dk_spool.pending_names(self.state)), 1)
        code, out = self.run_entry("--mode", "status")
        self.assertEqual(code, 0)
        self.assertIn("pending: 1", out)

    def test_help_runs(self) -> None:
        code, out = self.run_entry("--help")
        self.assertEqual(code, 0)
        self.assertIn("Prerequisites", out)


class LiveDrainTest(EntryCase):
    """The drainer runs the sample tool through the real process seam."""

    def test_the_sample_tool_runs_and_renders_its_summary(self) -> None:
        posted: list[Sequence[str]] = []

        def record(argv: Sequence[str]) -> int:
            posted.append(argv)
            return 0

        seams = dk_drain.Seams(
            run_item=dk_drain.real_run_item,
            notify=record,
            clock_ns=time.time_ns,
            now_iso=dk_drain.utc_now_iso,
        )
        dk_spool.enqueue(self.state, [self.album], time.time_ns)
        (record_,) = dk_drain.drain_records(
            self.manifest, self.state, sys.executable, seams
        )
        self.assertEqual((record_.exit_code, record_.summary), (0, _SUMMARY))
        if sys.platform == "win32":
            self.assertEqual(len(posted), 1)
        else:
            self.assertEqual(posted, [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
