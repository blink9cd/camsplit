"""Tests for nested unit paths (M4) and untimed-clip chronological ordering (H6.1)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile_load  # noqa: E402 - import follows the sys.path bootstrap above


class CompileOrderingAndNestingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "cat"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_m4_build_units_nests_by_day_and_by_month_under_year(self) -> None:
        clip = cs_compile_load.CompileClip(
            path=Path("c1.mp4"),
            relpath="c1.mp4",
            day="1994-12-25",
            time="10:00",
            tape="t1",
            start=0.0,
            summary="Morning",
        )
        out = Path("/tmp/out")
        units = cs_compile_load.build_units([clip], ("day", "month", "year"), out)
        self.assertEqual(
            [(u.kind, u.key, u.output) for u in units],
            [
                ("day", "1994-12-25", out / "by_day" / "1994" / "1994-12-25.mp4"),
                ("month", "1994-12", out / "by_month" / "1994" / "1994-12.mp4"),
                ("year", "1994", out / "by_year" / "1994.mp4"),
            ],
        )

    def test_h6_untimed_clips_stay_anchored_in_tape_order_and_natural_tape_sort(
        self,
    ) -> None:
        files = [
            "by_year/2000/c10.mp4",
            "by_year/2000/c20.mp4",
            "by_year/2000/c24.mp4",
            "by_year/2000/c25.mp4",
            "by_year/2000/t2.mp4",
            "by_year/2000/t10.mp4",
        ]
        for rel in files:
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"mp4")
        (self.root / "categorize.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "tape": "2_tape",
                            "start": 140.0,
                            "destination": "by_year/2000/c24.mp4",
                            "vote": {"day": "2000-08-11", "time": None},
                            "ok": True,
                        },
                        {
                            "tape": "2_tape",
                            "start": 100.0,
                            "destination": "by_year/2000/c20.mp4",
                            "vote": {"day": "2000-08-11", "time": "15:09"},
                            "ok": True,
                        },
                        {
                            "tape": "2_tape",
                            "start": 20.0,
                            "destination": "by_year/2000/c10.mp4",
                            "vote": {"day": "2000-08-11", "time": None},
                            "ok": True,
                        },
                        {
                            "tape": "2_tape",
                            "start": 180.0,
                            "destination": "by_year/2000/c25.mp4",
                            "vote": {"day": "2000-08-11", "time": "15:20"},
                            "ok": True,
                        },
                        {
                            "tape": "10_tape",
                            "start": 5.0,
                            "destination": "by_year/2000/t10.mp4",
                            "vote": {"day": "2000-08-12", "time": None},
                            "ok": True,
                        },
                        {
                            "tape": "2_tape",
                            "start": 5.0,
                            "destination": "by_year/2000/t2.mp4",
                            "vote": {"day": "2000-08-12", "time": None},
                            "ok": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        clips, _ = cs_compile_load.load_categorized_clips(self.root)
        self.assertEqual(
            [(c.day, Path(c.relpath).stem, c.time) for c in clips],
            [
                ("2000-08-11", "c10", None),
                ("2000-08-11", "c20", "15:09"),
                ("2000-08-11", "c24", None),
                ("2000-08-11", "c25", "15:20"),
                ("2000-08-12", "t2", None),
                ("2000-08-12", "t10", None),
            ],
        )


if __name__ == "__main__":
    unittest.main()
