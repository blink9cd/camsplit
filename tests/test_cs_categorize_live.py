"""A live categorize: a synthetic tape is split, then its clips sorted with real programs.

The recipe stamps five recordings with five dates: a plain one, a January 1 (a reset
clock), another plain one, one earlier than the clips on both sides of it, and a last
plain one. `split` cuts them, then `categorize --no-transcript --no-scene` sorts them,
reading each clip's title overlay with the real ffmpeg and tesseract. Skipped without
ffmpeg, ffprobe, tesseract, or PySceneDetect.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_area  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_synth import Segment  # noqa: E402 - same bootstrap

#: Five stamped recordings, each between gaps, so split cuts one clip per recording.
RECIPE = (
    Segment("snow", 1.5),
    Segment("rec", 4.0, datetime(1997, 6, 14, 15, 41, 7), 0),
    Segment("blue", 1.5),
    Segment("rec", 4.0, datetime(1998, 1, 1, 0, 0, 3), 1),
    Segment("blue", 1.5),
    Segment("rec", 4.0, datetime(1999, 3, 3, 10, 5, 0), 2),
    Segment("blue", 1.5),
    Segment("rec", 4.0, datetime(1995, 5, 5, 9, 0, 0), 3),
    Segment("blue", 1.5),
    Segment("rec", 4.0, datetime(2000, 7, 7, 18, 30, 0), 4),
    Segment("snow", 1.5),
)
#: Where each clip's copy is expected, relative to the run folder.
EXPECTED = (
    "by_year/1997/1997-06-14_1541_synth_clip01.mp4",
    "undated/untrusted_date/synth_clip02.mp4",
    "by_year/1999/1999-03-03_1005_synth_clip03.mp4",
    "undated/untrusted_date/synth_clip04.mp4",
    "by_year/2000/2000-07-07_1830_synth_clip05.mp4",
)


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in _cli_case.TOOLS)
    or importlib.util.find_spec("scenedetect") is None,
    "ffmpeg, ffprobe, tesseract, and PySceneDetect are needed for a live categorize",
)
class CategorizeLiveTests(unittest.TestCase):
    # One synthetic tape, split and categorized once, serves every assertion.
    code: int
    doc: dict[str, Any]
    tree: list[str]
    first_txt: str
    unchanged: bool

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            area = Path(tmp).resolve() / "area"
            tape = area / "inputs" / "synth.mp4"
            tape.parent.mkdir(parents=True)
            cs_synth_write.write_tape(tape, RECIPE, width=720, height=480)
            with (
                mock.patch.object(cs_scratch, "LIVE_FSTAB", None),
                redirect_stdout(io.StringIO()),
            ):
                camsplit.main(["split", "--input", str(tape)])
            run = area / "work" / "synth" / "run-01"
            watched = [tape, *sorted(p for p in run.rglob("*") if p.is_file())]
            before = [cs_area.fingerprint(p) for p in watched]
            with redirect_stdout(io.StringIO()):
                cls.code = camsplit.main(
                    [
                        "categorize",
                        "--clips-dir",
                        str(run / "clips"),
                        "--no-transcript",
                        "--no-scene",
                    ]
                )
            out = area / "work" / "categorized" / "run-01"
            cls.doc = json.loads((out / "categorize.json").read_text(encoding="utf-8"))
            cls.tree = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.mp4"))
            cls.first_txt = (out / EXPECTED[0]).with_suffix(".txt").read_text("utf-8")
            cls.unchanged = [cs_area.fingerprint(p) for p in watched] == before

    def test_the_run_passes_and_leaves_every_input_unchanged(self) -> None:
        self.assertEqual(self.code, 0)
        self.assertTrue(self.unchanged)
        self.assertEqual((self.doc["passed"], self.doc["failed"]), (5, 0))

    def test_each_clip_is_sorted_by_its_stamp(self) -> None:
        self.assertEqual(self.tree, sorted(EXPECTED))
        self.assertEqual(
            [row["destination"] for row in self.doc["clips"]], list(EXPECTED)
        )

    def test_a_reset_clock_and_an_out_of_order_clip_are_flagged(self) -> None:
        flags = [row["flags"] for row in self.doc["clips"]]
        self.assertEqual(flags, [[], ["reset-clock"], [], ["out-of-order"], []])

    def test_a_dated_clip_has_its_text_record(self) -> None:
        lines = self.first_txt.splitlines()
        self.assertEqual(len(lines), 6)
        self.assertTrue(
            lines[0].startswith("Clip:        synth_clip01.mp4  (from synth.mp4")
        )
        self.assertIn("1997-06-14 15:41 (camera clock,", lines[1])
        self.assertEqual(lines[2], "Flags:       none")
        self.assertTrue(lines[3].startswith("Title text:"))
        self.assertEqual(lines[4], "Scene:       not made (--no-scene)")
        self.assertEqual(lines[5], "Transcript:  not made (--no-transcript)")


if __name__ == "__main__":
    unittest.main()
