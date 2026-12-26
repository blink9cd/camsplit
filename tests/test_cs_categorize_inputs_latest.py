"""Tests for `use_latest_signals` in cs_categorize_inputs."""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_categorize_inputs as ci  # noqa: E402 - import follows the sys.path bootstrap above
import cs_cut  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
from _plan_fixtures import sample_plan  # noqa: E402 - same bootstrap
from cs_types import ClockReading, Signals  # noqa: E402 - same bootstrap

READINGS = (
    ClockReading(0.5, datetime(1997, 6, 14, 15, 41), "JUN 14 1997", date(1997, 6, 14)),
    ClockReading(12.0, None, "", None),
)


class LatestSignalsTests(unittest.TestCase):
    """`use_latest_signals` selects the highest-numbered sibling run-NN/signals.json."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tape_dir = Path(tmp.name).resolve() / "tape_a"
        self.run1 = self.tape_dir / "run-01"
        self.run1.mkdir(parents=True)
        self.plan = sample_plan()
        cs_plan.save_plan(self.run1 / "plan.json", self.plan)
        self._write_signals(self.run1, READINGS)
        self.clips = self.run1 / "clips"
        self.clips.mkdir()
        rows = []
        for clip in self.plan.clips:
            name = cs_cut.clip_name(self.plan.slug, clip.index)
            (self.clips / name).write_bytes(b"")
            rows.append((clip, f"clips/{name}"))
        (self.run1 / "splits.csv").write_bytes(cs_cut.splits_csv(rows))

    def _write_signals(self, run_dir: Path, readings: tuple[ClockReading, ...]) -> Path:
        run_dir.mkdir(exist_ok=True)
        sf = cs_signals.SignalsFile(
            tape=self.plan.tape,
            slug=self.plan.slug,
            stamp_box=self.plan.stamp_box,
            settings={},
            tool_version="0.1.0",
            signals=Signals(
                duration=self.plan.tape.duration,
                step=0.5,
                junk=(),
                cuts=(),
                clock=readings,
            ),
        )
        path = run_dir / "signals.json"
        path.write_text(cs_signals.signals_to_text(sf), encoding="utf-8", newline="\n")
        return path

    def test_picks_highest_numbered_sibling_run_signals(self) -> None:
        r2 = (ClockReading(1.0, None, "r2", date(1998, 1, 2)),)
        r10 = (ClockReading(1.0, None, "r10", date(1999, 3, 4)),)
        self._write_signals(self.tape_dir / "run-02", r2)
        sig10 = self._write_signals(self.tape_dir / "run-10", r10)
        # Ignored siblings: no signals.json, non-run dir, file, symlinked run dir,
        # and a real run dir whose signals.json is a symlink.
        (self.tape_dir / "run-11").mkdir()
        (self.tape_dir / "other").mkdir()
        (self.tape_dir / "run-99").write_bytes(b"not a dir")
        outside = self.tape_dir.parent / "outside-run"
        outside_sig = self._write_signals(outside, r2)
        (self.tape_dir / "run-50").symlink_to(outside, target_is_directory=True)
        run20 = self.tape_dir / "run-20"
        run20.mkdir()
        (run20 / "signals.json").symlink_to(outside_sig)

        # Default (False) stays on run-01/signals.json.
        default_got = ci.load_tape_inputs(
            self.clips, plan=None, splits=None, use_latest_signals=False
        )
        self.assertEqual(default_got.signals_path, self.run1 / "signals.json")
        self.assertEqual(default_got.readings, READINGS)

        # True picks run-10/signals.json (numeric 10 > 2).
        latest_got = ci.load_tape_inputs(
            self.clips, plan=None, splits=None, use_latest_signals=True
        )
        self.assertEqual(latest_got.signals_path, sig10)
        self.assertEqual(latest_got.readings, r10)

    def test_falls_back_to_own_signals_when_none_higher_or_not_run_dir(self) -> None:
        got = ci.load_tape_inputs(
            self.clips, plan=None, splits=None, use_latest_signals=True
        )
        self.assertEqual(got.signals_path, self.run1 / "signals.json")

        # Non-run-NN folder falls back cleanly to its own signals.json.
        custom = self.tape_dir / "custom"
        custom.mkdir()
        for name in ("plan.json", "signals.json", "splits.csv"):
            (custom / name).write_bytes((self.run1 / name).read_bytes())
        custom_clips = custom / "clips"
        custom_clips.mkdir()
        for p in self.clips.iterdir():
            (custom_clips / p.name).write_bytes(b"")
        got_custom = ci.load_tape_inputs(
            custom_clips, plan=None, splits=None, use_latest_signals=True
        )
        self.assertEqual(got_custom.signals_path, custom / "signals.json")

        # Sibling run-02 with another tape's signals raises InputError.
        other = replace(self.plan.tape, size=self.plan.tape.size + 1)
        bad_sf = cs_signals.SignalsFile(
            tape=other,
            slug=self.plan.slug,
            stamp_box=self.plan.stamp_box,
            settings={},
            tool_version="0.1.0",
            signals=Signals(
                duration=self.plan.tape.duration, step=0.5, junk=(), cuts=(), clock=()
            ),
        )
        run2 = self.tape_dir / "run-02"
        run2.mkdir()
        (run2 / "signals.json").write_text(
            cs_signals.signals_to_text(bad_sf), encoding="utf-8", newline="\n"
        )
        with self.assertRaisesRegex(ci.InputError, "another tape"):
            ci.load_tape_inputs(
                self.clips, plan=None, splits=None, use_latest_signals=True
            )

    def test_missing_plan_with_use_latest_signals_raises_input_error(self) -> None:
        missing_plan = self.tape_dir / "no_such_tape" / "run-01" / "plan.json"
        with self.assertRaisesRegex(ci.InputError, "plan"):
            ci.load_tape_inputs(
                self.clips, plan=missing_plan, splits=None, use_latest_signals=True
            )

    def test_latest_signals_guards_missing_parent_dir(self) -> None:
        missing_run = self.tape_dir / "no_such_tape" / "run-01"
        self.assertEqual(ci._latest_signals(missing_run), missing_run / ci.SIGNALS_NAME)


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
