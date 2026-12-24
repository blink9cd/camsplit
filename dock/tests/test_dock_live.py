"""The live smoke test: a synthetic tape through `dock.py run`, with the real camsplit.

`camsplit synth` writes its demo tape into a temporary inputs folder, and the entry file
runs the job on it as the Dock app does, with a temporary work folder and the scene
caption off, under a temporary home, so no model is found and the `auto` transcript is
skipped. Skipped without ffmpeg, ffprobe, and tesseract.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Final

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - beside this file; puts the dock and camsplit on sys.path

import cs_proc  # noqa: E402, F401 - camsplit's src/; puts bounded_run on sys.path
from bounded_run import run_bounded  # noqa: E402 - on sys.path once cs_proc is imported

#: The programs a real split and categorize run.
TOOLS: Final = ("ffmpeg", "ffprobe", "tesseract")
#: How long the synth, and then the job, may each take.
RUN_TIMEOUT_SECONDS: Final = 600


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in TOOLS),
    "ffmpeg, ffprobe, and tesseract are needed for a live job",
)
class LiveJobTest(unittest.TestCase):
    """One synthetic tape, split and sorted by the entry file."""

    def test_a_synthetic_tape_runs_to_a_record(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            tape, work, home = (
                root / "inputs" / "demo.mp4",
                root / "work",
                root / "home",
            )
            for folder in (tape.parent, work, home):
                folder.mkdir()
            env = {**os.environ, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
            synth = run_bounded(
                [sys.executable, str(dock_case.PROJECT / "camsplit.py"), "synth",
                 "--out", str(tape)],
                timeout=RUN_TIMEOUT_SECONDS, cwd=root, env=env,
            )  # fmt: skip
            self.assertEqual(synth.returncode, 0, synth.stderr)
            done = run_bounded(
                [sys.executable, str(dock_case.DOCK / "dock.py"), "run",
                 "--item", str(tape), "--work", str(work), "--no-scene"],
                timeout=RUN_TIMEOUT_SECONDS, cwd=root, env=env,
            )  # fmt: skip
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = done.stdout.splitlines()
            self.assertRegex(lines[-2], r"^clips \d+ · dated \d+ · look \d+$")
            self.assertEqual(lines[-1], "record: demo/dock/run-01/")
            record = json.loads(
                (work / "demo" / "dock" / "run-01" / "record.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertGreaterEqual(len(record["clips"]), 1)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
