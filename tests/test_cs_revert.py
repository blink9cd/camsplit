"""Tests for the stamp-revert rule: a stamp that returns within the window is a misread.

Every day and clock here is invented. A date or clock value that changes and changes back
within `revert_window_s`, with no accepted cut or gap between, drops both of its marks,
each recorded as rejected.
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cs_revert  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig, decide  # noqa: E402 - same bootstrap
from cs_types import ClockReading, Decision, Rejected  # noqa: E402 - same bootstrap
from test_cs_days import (  # noqa: E402 - shared fixture builders
    JULY,
    JUNE,
    NEXT_DAY,
    VOTE_2S,
    days_from,
    tape,
)
from test_cs_decide import SIX, ticking  # noqa: E402 - shared fixture builders

AUGUST = JULY + timedelta(days=30)
# A plausible misread year (10 years off) so the revert rule itself is exercised.
MISREAD_SIX = SIX.replace(year=SIX.year - 10)
REVERTED = ", stamp reverted within 60 s"
JUNE_TO_JULY = "date change 1997-06-14 to 1997-07-02"
JULY_TO_JUNE = "date change 1997-07-02 to 1997-06-14"


def kinds(result: Decision) -> list[tuple[float, str]]:
    """Each boundary's start and kind."""
    return [(b.start, b.kind) for b in result.boundaries]


def stamped(
    segments: list[tuple[float, float, datetime]],
) -> list[ClockReading]:
    """Stamped and dated readings once a second, each segment ticking from its own moment."""
    return [
        ClockReading(t, s, "", s.date())
        for start, end, moment in segments
        for t, s in ticking(start, end, moment)
        if s
    ]


def blip(start: int, end: int, duration: int = 30) -> list[ClockReading]:
    """A clock ticking from SIX whose readings in [start, end) read 600 s ahead."""
    ahead = SIX + timedelta(seconds=600 + start)
    return stamped(
        [
            (0, start, SIX),
            (start, end, ahead),
            (end, duration, SIX + timedelta(seconds=end)),
        ]
    )


class DateRevertTests(unittest.TestCase):
    def test_a_date_that_returns_within_the_window_drops_both_marks(self) -> None:
        sig = tape(days_from([(0, JUNE), (20, JULY), (50, JUNE)], 80), 80.0)
        result = decide(sig, VOTE_2S)
        self.assertEqual(result.boundaries, ())
        self.assertEqual([(c.start, c.end) for c in result.clips], [(0.0, 80.0)])
        self.assertEqual(
            result.rejected,
            (
                Rejected(19.5, JUNE_TO_JULY + REVERTED),
                Rejected(49.5, JULY_TO_JUNE + REVERTED),
            ),
        )

    def test_the_window_runs_from_the_reading_before_to_the_reading_after(
        self,
    ) -> None:
        # The last June reading is at 19 s and the first after July at 79 s: 60 s, inclusive.
        sig = tape(days_from([(0, JUNE), (20, JULY), (79, JUNE)], 100), 100.0)
        self.assertEqual(kinds(decide(sig, VOTE_2S)), [])

    def test_a_date_that_returns_after_the_window_keeps_both_marks(self) -> None:
        sig = tape(days_from([(0, JUNE), (20, JULY), (80, JUNE)], 100), 100.0)
        result = decide(sig, VOTE_2S)
        self.assertEqual(kinds(result), [(19.5, "date"), (79.5, "date")])
        self.assertEqual(result.rejected, ())

    def test_a_date_that_does_not_return_keeps_both_marks(self) -> None:
        sig = tape(days_from([(0, JUNE), (20, JULY), (40, AUGUST)], 60), 60.0)
        self.assertEqual(kinds(decide(sig, VOTE_2S)), [(19.5, "date"), (39.5, "date")])

    def test_a_cut_between_keeps_both_marks(self) -> None:
        sig = tape(days_from([(0, JUNE), (20, JULY), (50, JUNE)], 80), 80.0, [35.0])
        self.assertEqual(
            kinds(decide(sig, VOTE_2S)),
            [(19.5, "date"), (35.0, "cut"), (49.5, "date")],
        )

    def test_a_gap_between_keeps_both_marks(self) -> None:
        sig = tape(
            days_from([(0, JUNE), (20, JULY), (50, JUNE)], 80),
            80.0,
            junk={(35.0, 36.0): "blue"},
        )
        self.assertEqual(
            kinds(decide(sig, VOTE_2S)),
            [(19.5, "date"), (35.0, "gap"), (49.5, "date")],
        )

    def test_a_chain_of_five_changes_drops_four_and_keeps_the_last(self) -> None:
        segments = [(0, JUNE), (10, JULY), (20, JUNE), (30, JULY), (40, JUNE)]
        sig = tape(days_from([*segments, (50, JULY)], 70), 70.0)
        result = decide(sig, VOTE_2S)
        self.assertEqual(kinds(result), [(49.5, "date")])
        self.assertEqual([r.t for r in result.rejected], [9.5, 19.5, 29.5, 39.5])

    def test_a_nested_return_drops_the_inner_pair_then_the_outer(self) -> None:
        segments = [(0, JUNE), (10, JULY), (20, AUGUST), (30, JULY), (40, JUNE)]
        sig = tape(days_from(segments, 60), 60.0)
        result = decide(sig, VOTE_2S)
        self.assertEqual(kinds(result), [])
        self.assertEqual([r.t for r in result.rejected], [9.5, 19.5, 29.5, 39.5])

    def test_a_kept_clock_change_between_keeps_both_marks(self) -> None:
        # The clock jumps an hour at 35 s and stays: a real recording change, so July was real.
        later = SIX + timedelta(hours=1)
        clock = [(0, 35, SIX), (35, 80, later)]
        readings = [
            ClockReading(t, s, "", JULY if 20 <= t < 50 else JUNE)
            for start, end, moment in clock
            for t, s in ticking(start, end, moment)
        ]
        result = decide(tape(readings, 80.0), VOTE_2S)
        self.assertEqual(
            kinds(result), [(19.5, "date"), (34.5, "clock"), (49.5, "date")]
        )
        self.assertEqual(result.rejected, ())

    def test_a_misread_one_day_on_drops_the_change_back(self) -> None:
        # The step on is a recording running past midnight and has no mark;
        # the step back would have one.
        sig = tape(days_from([(0, JUNE), (20, NEXT_DAY), (50, JUNE)], 80), 80.0)
        result = decide(sig, VOTE_2S)
        self.assertEqual(kinds(result), [])
        self.assertEqual([r.t for r in result.rejected], [49.5])

    def test_a_window_of_0_turns_the_rule_off(self) -> None:
        sig = tape(days_from([(0, JUNE), (20, JULY), (50, JUNE)], 80), 80.0)
        cfg = replace(VOTE_2S, revert_window_s=0.0)
        result = decide(sig, cfg)
        self.assertEqual(kinds(result), [(19.5, "date"), (49.5, "date")])
        self.assertEqual(result.rejected, ())


class ClockRevertTests(unittest.TestCase):
    def test_a_clock_blip_that_returns_drops_both_jumps(self) -> None:
        result = decide(tape(blip(10, 13)), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            result.rejected,
            (
                Rejected(9.5, "clock jump 06:00:09 to 06:10:10" + REVERTED),
                Rejected(12.5, "clock jump 06:10:12 to 06:00:13" + REVERTED),
            ),
        )

    def test_a_clock_jump_that_does_not_return_is_kept(self) -> None:
        later = SIX + timedelta(hours=1)
        clock = stamped(
            [(0, 10, SIX), (10, 15, later), (15, 30, later + timedelta(hours=1))]
        )
        self.assertEqual(
            kinds(decide(tape(clock), DecideConfig())),
            [(9.5, "clock"), (14.5, "clock")],
        )

    def test_a_single_clock_jump_is_kept(self) -> None:
        clock = stamped([(0, 10, SIX), (10, 30, SIX + timedelta(hours=1))])
        self.assertEqual(kinds(decide(tape(clock), DecideConfig())), [(9.5, "clock")])

    def test_a_cut_claiming_one_jump_keeps_the_other(self) -> None:
        result = decide(tape(blip(10, 13), cuts=[10.0]), DecideConfig())
        self.assertEqual(kinds(result), [(10.0, "cut+clock"), (12.5, "clock")])

    def test_a_gap_between_keeps_both_jumps(self) -> None:
        result = decide(tape(blip(10, 20), junk={(15.0, 16.0): "blue"}), DecideConfig())
        self.assertEqual(
            kinds(result), [(9.5, "clock"), (15.0, "gap"), (19.5, "clock")]
        )

    def test_a_return_after_the_window_keeps_both_jumps(self) -> None:
        result = decide(tape(blip(10, 80, 100), duration=100.0), DecideConfig())
        self.assertEqual(kinds(result), [(9.5, "clock"), (79.5, "clock")])

    def test_a_window_of_0_keeps_both_jumps(self) -> None:
        cfg = DecideConfig(revert_window_s=0.0)
        self.assertEqual(
            kinds(decide(tape(blip(10, 13)), cfg)), [(9.5, "clock"), (12.5, "clock")]
        )

    def test_a_misread_year_on_a_stamped_tape_drops_clock_and_date_alike(
        self,
    ) -> None:
        clock = stamped(
            [
                (0, 20, SIX),
                (20, 50, MISREAD_SIX + timedelta(seconds=20)),
                (50, 80, SIX + timedelta(seconds=50)),
            ]
        )
        result = decide(tape(clock, duration=80.0), DecideConfig())
        # The reverted jumps still explain the date changes at the same readings.
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            [r.reason.split(" ")[:2] for r in result.rejected], [["clock", "jump"]] * 2
        )


class SplitRevertsTests(unittest.TestCase):
    def test_the_default_window_is_60_s(self) -> None:
        self.assertEqual(DecideConfig().revert_window_s, 60.0)

    def test_nothing_to_split_gives_nothing(self) -> None:
        self.assertEqual(
            cs_revert.split_reverts([], lambda a, b: True, [], 60.0), ([], [])
        )


if __name__ == "__main__":
    unittest.main()
