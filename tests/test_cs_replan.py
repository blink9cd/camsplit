"""Tests for cs_replan and the `replan` command: a plan decided again from a run's
signals.json equals analyze's own for the same settings, lands in a new run folder, and
a missing, malformed, or unknown-schema signals file is refused with exit 2."""

from __future__ import annotations

import json
import math
import sys
import unittest
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_analyze  # noqa: E402 - same bootstrap
import cs_cuts  # noqa: E402 - same bootstrap
import cs_flash  # noqa: E402 - same bootstrap
import cs_motion  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_replan  # noqa: E402 - same bootstrap
import cs_snap  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import InputError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ClockReading, CutCandidate, ProbeFacts, StampBox  # noqa: E402 - same bootstrap
from test_cs_analyze import (  # noqa: E402 - the shared fake stages, after bootstrap
    CLOCK_STEP,
    CUT_T,
    GAP,
    SETTINGS,
    AnalyzeCase,
    FakeStages,
)
from test_cs_misread import shown  # noqa: E402 - the shared stamp text builder
from test_cs_snap import FPS, N, scores  # noqa: E402 - the shared frame-score builder

VERSION = camsplit.__version__
#: The flashed tape's frames: a flash-rule flash at 14.1 s and a softer change at 14.4 s, both
#: between the date-only readings at 14.0 s and 14.5 s that the day changes across.
FLASH, FLASH_SCORE, FLASH_SKIP, FLASH_HOLD = 141, 60.0, 18.0, 0.9
SOFT, SOFT_SCORE = 144, 19.2
#: Where the misread tape's minute digit starts reading 9 for 0, and how far ahead it reads.
MISREAD_T, MISREAD_AHEAD = 16.0, timedelta(minutes=9)
#: The moved tape's residual at its cut: one the flow explains, under the default bound.
MOVED_RESIDUAL = 0.2
DAY_CHANGE_T = 14.25
JUNE, JULY = date(1997, 6, 14), date(1997, 7, 2)
#: A day vote short enough for the 20 s fake tape to hold a stable day on each side.
SHORT_VOTE = replace(DecideConfig(), day_vote_s=2.0)


class FlashedStages(FakeStages):
    """The fake stages, but the cut stage's frames carry a hold series and a `pairs`
    flash, and the clock reads a date-only stamp whose day changes at DAY_CHANGE_T."""

    def cuts(self, tape: Path) -> cs_cuts.DetectedCuts:
        self.calls.append(("cuts", (tape,)))
        found = scores(
            {FLASH: FLASH_SCORE, SOFT: SOFT_SCORE},
            {FLASH - 1: FLASH_SKIP, FLASH: FLASH_SKIP},
        )
        hold = [0.0] * N
        hold[FLASH] = FLASH_HOLD
        frames = found._replace(hold=tuple(hold))
        return cs_cuts.DetectedCuts((CutCandidate(FLASH / FPS, "pairs"),), frames)

    def clock(
        self, tape: Path, facts: object, box: StampBox, scratch: Path
    ) -> Sequence[ClockReading]:
        self.calls.append(("clock", (tape, facts, box, scratch)))
        times = [i * CLOCK_STEP for i in range(round(20.0 / CLOCK_STEP))]
        return tuple(
            ClockReading(t, None, "", JUNE if t < DAY_CHANGE_T else JULY)
            for t in times
            if not GAP[0] <= t < GAP[1]
        )


class MovedStages(FakeStages):
    """The fake stages, but the cut at CUT_T is a `pairs` cut the flow explains: its frame
    scores carry a motion series with a low residual there, which the motion rule drops."""

    def cuts(self, tape: Path) -> cs_cuts.DetectedCuts:
        self.calls.append(("cuts", (tape,)))
        frame = round(CUT_T * FPS)
        motion = tuple(MOVED_RESIDUAL if t == frame else math.nan for t in range(N))
        frames = scores({frame: FLASH_SCORE})._replace(motion=motion)
        return cs_cuts.DetectedCuts((CutCandidate(CUT_T, "pairs"),), frames)


class MisreadStages(FakeStages):
    """The fake stages, but from MISREAD_T on the clock's minute ones digit reads 9 for 0:
    a jump no cut claims, one digit off the clock carried on, which is 1.5 s past a new
    minute there, so at the rollover, the shape the misread rule needs."""

    def clock(
        self, tape: Path, facts: ProbeFacts, box: StampBox, scratch: Path
    ) -> Sequence[ClockReading]:
        readings = super().clock(tape, facts, box, scratch)
        moved = [
            replace(r, stamp=r.stamp + MISREAD_AHEAD)
            if r.t >= MISREAD_T and r.stamp is not None
            else r
            for r in readings
        ]
        # The text shows each stamp with its seconds, as a full clock line would.
        return tuple(
            replace(r, text=shown(r.stamp)) if r.stamp is not None else r for r in moved
        )


def without_origin(plan: cs_plan.Plan) -> cs_plan.Plan:
    """`plan` with the replan's own settings key taken out."""
    settings = dict(plan.settings)
    settings.pop(cs_replan.REPLANNED_FROM, None)
    return replace(plan, settings=settings)


class ReplanCase(AnalyzeCase):
    """The analyze case's area, with one fake analyze run already in its work folder."""

    def setUp(self) -> None:
        super().setUp()
        self.first_run = self.analyze(FakeStages())
        self.signals = self.first_run / "signals.json"
        self.plan = cs_plan.load_plan(self.first_run / "plan.json")

    def analyze(
        self, fakes: FakeStages, settings: cs_analyze.AnalyzeSettings = SETTINGS
    ) -> Path:
        """Run analyze_tape at the CLI's tool version, which replan records too."""
        return cs_analyze.analyze_tape(
            self.tape, self.work, settings, fakes.stages(), tool_version=VERSION
        )

    def replan(self, decide: DecideConfig = DecideConfig()) -> Path:
        """Replan the case's signals into its work folder."""
        return cs_replan.replan(self.signals, self.work, decide, tool_version=VERSION)


class ReplanTests(ReplanCase):
    def test_the_plan_equals_analyzes_for_the_same_settings(self) -> None:
        run = self.replan()
        plan = cs_plan.load_plan(run / "plan.json")
        self.assertEqual(without_origin(plan), self.plan)

    def test_a_flash_and_a_snapped_date_replan_as_analyze_decided_them(self) -> None:
        # The flash rule and the date snap both read the saved frame scores, hold series included.
        settings = replace(SETTINGS, decide=SHORT_VOTE)
        fresh = cs_plan.load_plan(self.analyze(FlashedStages(), settings) / "plan.json")
        self.signals = self.work / "family_tape_1" / "run-02" / "signals.json"
        plan = cs_plan.load_plan(self.replan(SHORT_VOTE) / "plan.json")
        self.assertEqual(without_origin(plan), fresh)
        dates = [b for b in plan.boundaries if b.kind == "date"]
        self.assertEqual(
            [(b.start, b.reason[-len(cs_snap.SNAPPED_REASON) :]) for b in dates],
            [(SOFT / FPS, cs_snap.SNAPPED_REASON)],
        )
        flashed = [r.t for r in plan.rejected if r.reason.startswith(cs_flash.REASON)]
        self.assertEqual(flashed, [FLASH / FPS])

    def test_a_motion_cut_replans_as_analyze_decided_it(self) -> None:
        fresh = cs_plan.load_plan(self.analyze(MovedStages()) / "plan.json")
        self.signals = self.work / "family_tape_1" / "run-02" / "signals.json"
        plan = cs_plan.load_plan(self.replan() / "plan.json")
        self.assertEqual(without_origin(plan), fresh)
        moved = [r.t for r in plan.rejected if r.reason.startswith(cs_motion.REASON)]
        self.assertEqual(moved, [CUT_T])
        self.assertNotIn(CUT_T, [b.start for b in plan.boundaries if b.kind != "clock"])

    def test_a_replan_with_the_motion_rule_off_keeps_the_cut(self) -> None:
        self.analyze(MovedStages())
        self.signals = self.work / "family_tape_1" / "run-02" / "signals.json"
        off = replace(DecideConfig(), motion_residual_max=0.0)
        plan = cs_plan.load_plan(self.replan(off) / "plan.json")
        cuts = [b.start for b in plan.boundaries if b.kind.startswith("cut")]
        self.assertIn(CUT_T, cuts)
        self.assertFalse(
            [r for r in plan.rejected if r.reason.startswith(cs_motion.REASON)]
        )

    def test_a_misread_clock_replans_as_analyze_decided_it(self) -> None:
        for decide in (DecideConfig(), replace(DecideConfig(), misread_digits=0)):
            with self.subTest(misread_digits=decide.misread_digits):
                settings = replace(SETTINGS, decide=decide)
                fresh = self.analyze(MisreadStages(), settings)
                self.signals = fresh / "signals.json"
                plan = cs_plan.load_plan(self.replan(decide) / "plan.json")
                self.assertEqual(
                    without_origin(plan), cs_plan.load_plan(fresh / "plan.json")
                )
                marked = [b.start for b in plan.boundaries if b.kind == "clock"]
                misread = [r.t for r in plan.rejected if "misread" in r.reason]
                on = decide.misread_digits > 0
                self.assertEqual(
                    (marked, misread), ([], [15.75]) if on else ([15.75], [])
                )

    def test_the_plan_records_that_it_was_replanned_from_the_signals(self) -> None:
        plan = cs_plan.load_plan(self.replan() / "plan.json")
        self.assertEqual(plan.settings[cs_replan.REPLANNED_FROM], "run-01/signals.json")
        self.assertNotIn(cs_replan.REPLANNED_FROM, self.plan.settings)

    def test_an_absolute_signals_path_is_recorded_by_run_folder_and_name_only(
        self,
    ) -> None:
        # Like plan.json's tape, named without the machine's folders above it.
        self.assertTrue(self.signals.is_absolute())
        plan = cs_plan.load_plan(self.replan() / "plan.json")
        recorded = str(plan.settings[cs_replan.REPLANNED_FROM])
        self.assertEqual(recorded, f"{self.first_run.name}/signals.json")
        self.assertNotIn(str(self.signals.parent.parent), recorded)

    def test_the_new_plan_takes_the_next_run_folder_and_leaves_the_old_one(
        self,
    ) -> None:
        before = (self.first_run / "plan.json").read_bytes()
        self.assertEqual(self.replan(), self.work / "family_tape_1" / "run-02")
        self.assertEqual(self.replan(), self.work / "family_tape_1" / "run-03")
        self.assertEqual((self.first_run / "plan.json").read_bytes(), before)

    def test_the_decide_options_given_are_the_ones_decided_with(self) -> None:
        # The analyze test's own case: a 5 s minimum gap leaves the 2 s blue run no gap.
        decide = replace(DecideConfig(), min_gap_s=5.0)
        plan = cs_plan.load_plan(self.replan(decide) / "plan.json")
        self.assertEqual(plan.settings["decide"], asdict(decide))
        self.assertNotIn("gap", [b.kind for b in plan.boundaries])
        fresh = self.analyze(FakeStages(), replace(SETTINGS, decide=decide))
        self.assertEqual(without_origin(plan), cs_plan.load_plan(fresh / "plan.json"))

    def test_the_tape_is_never_read(self) -> None:
        self.tape.unlink()
        run = self.replan()
        self.assertTrue((run / "plan.json").is_file())

    def test_a_work_folder_inside_the_inputs_is_refused(self) -> None:
        with self.assertRaises(UsageError):
            cs_replan.replan(
                self.signals,
                self.area / "inputs" / "work",
                DecideConfig(),
                tool_version=VERSION,
            )
        self.assertFalse((self.area / "inputs" / "work").exists())

    def test_the_signals_files_own_run_folder_is_refused_as_work(self) -> None:
        with self.assertRaises(UsageError):
            cs_replan.replan(
                self.signals, self.first_run, DecideConfig(), tool_version=VERSION
            )
        self.assertFalse((self.first_run / "family_tape_1").exists())

    def test_a_malformed_signals_file_makes_no_run_folder(self) -> None:
        self.signals.write_text("{}", encoding="utf-8", newline="\n")
        with self.assertRaises(InputError):
            self.replan()
        self.assertEqual(
            sorted(p.name for p in (self.work / "family_tape_1").iterdir()), ["run-01"]
        )


class ReplanCliTests(ReplanCase):
    def main(self, *extra: str) -> tuple[int, str, str]:
        """Run `camsplit replan` on the case's signals and work folder, plus `extra`."""
        argv = ["replan", "--signals", str(self.signals), "--work", str(self.work)]
        return _cli_case.run_main([*argv, *extra])

    def test_replan_writes_a_new_plan_and_prints_its_folder(self) -> None:
        code, out, err = self.main()
        run = self.work / "family_tape_1" / "run-02"
        self.assertEqual((code, err), (0, ""))
        self.assertIn(str(run), out)
        self.assertEqual(
            without_origin(cs_plan.load_plan(run / "plan.json")), self.plan
        )

    def test_the_decide_options_reach_the_plan(self) -> None:
        code, _out, _err = self.main("--min-gap", "5")
        self.assertEqual(code, 0)
        plan = cs_plan.load_plan(self.work / "family_tape_1" / "run-02" / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["min_gap_s"], 5.0)

    def test_the_date_snap_floor_option_reaches_the_plan(self) -> None:
        code, _out, _err = self.main("--date-snap-floor", "0")
        self.assertEqual(code, 0)
        plan = cs_plan.load_plan(self.work / "family_tape_1" / "run-02" / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["date_snap_floor"], 0.0)

    def test_the_revert_window_option_reaches_the_plan(self) -> None:
        code, _out, _err = self.main("--revert-window", "0")
        self.assertEqual(code, 0)
        plan = cs_plan.load_plan(self.work / "family_tape_1" / "run-02" / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["revert_window_s"], 0.0)

    def test_the_motion_residual_max_option_reaches_the_plan(self) -> None:
        code, _out, _err = self.main("--motion-residual-max", "0")
        self.assertEqual(code, 0)
        plan = cs_plan.load_plan(self.work / "family_tape_1" / "run-02" / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["motion_residual_max"], 0.0)

    def test_the_misread_digits_option_reaches_the_plan(self) -> None:
        code, _out, _err = self.main("--misread-digits", "0")
        self.assertEqual(code, 0)
        plan = cs_plan.load_plan(self.work / "family_tape_1" / "run-02" / "plan.json")
        decide = plan.settings["decide"]
        assert isinstance(decide, dict)
        self.assertEqual(decide["misread_digits"], 0)

    def test_a_missing_signals_file_exits_2_naming_it(self) -> None:
        self.signals.unlink()
        code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn(str(self.signals), err)

    def test_a_malformed_signals_file_exits_2(self) -> None:
        self.signals.write_text("[1, 2", encoding="utf-8", newline="\n")
        code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_a_signals_file_nested_too_deep_to_parse_exits_2(self) -> None:
        deep = '{"a":' * 200_000 + "1" + "}" * 200_000
        self.signals.write_text(deep, encoding="utf-8", newline="\n")
        code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_an_unknown_schema_version_exits_2(self) -> None:
        doc = json.loads(self.signals.read_text(encoding="utf-8"))
        doc["schema"] = 99
        self.signals.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("schema must be 1", err)

    def test_a_work_that_is_a_file_exits_2_and_is_left_alone(self) -> None:
        self.work = self.area / "work.txt"
        self.work.write_text("kept", encoding="utf-8", newline="\n")
        code, _out, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("exists and is not a folder: pass a folder to --work", err)
        self.assertEqual(self.work.read_text(encoding="utf-8"), "kept")

    def test_signals_and_work_are_required(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            _cli_case.run_main(["replan", "--signals", str(self.signals)])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
