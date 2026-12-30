"""Tests for the date stamp's part in the decision: the day vote, cut+date, date boundaries.

Every day here is invented.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from cs_days import day_changes, stable_days  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig, decide, judge_cut  # noqa: E402 - same bootstrap
from cs_types import Boundary, ClockReading, JunkKind, Rejected, Signals  # noqa: E402 - same bootstrap
from test_cs_decide import SIX, signals, ticking  # noqa: E402 - shared fixture builders

JUNE = date(1997, 6, 14)
JULY = date(1997, 7, 2)
NEXT_DAY = JUNE + timedelta(days=1)
DAY_BEFORE = JUNE - timedelta(days=1)
# The fixtures are drawn to a 2 s vote; the default vote is longer.
VOTE_2S = DecideConfig(day_vote_s=2.0)


def dated(t: float, day: date | None) -> ClockReading:
    """A date-only reading: a day and no clock."""
    return ClockReading(t, None, "", day)


def days_from(segments: Sequence[tuple[float, date]], end: float) -> list[ClockReading]:
    """Date-only readings once a second to `end`; each segment (start, day) runs to the next."""
    return [
        dated(float(t), max((s for s in segments if s[0] <= t), key=lambda s: s[0])[1])
        for t in range(int(end))
    ]


def tape(
    readings: Sequence[ClockReading],
    duration: float = 20.0,
    cuts: Sequence[float] = (),
    junk: Mapping[tuple[float, float], JunkKind] | None = None,
) -> Signals:
    """The shared test tape builder, with these readings as its clock."""
    base = signals(duration, junk, cuts)
    return Signals(base.duration, base.step, base.junk, base.cuts, tuple(readings))


class StableDayTests(unittest.TestCase):
    def test_one_misread_day_among_agreeing_neighbors_is_outvoted(self) -> None:
        readings = days_from([(0.0, JUNE)], 20.0)
        readings[10] = dated(10.0, JULY)
        kept = stable_days(readings, VOTE_2S)
        self.assertNotIn(10.0, [r.t for r in kept])
        self.assertEqual({r.day for r in kept}, {JUNE})
        self.assertEqual(decide(tape(readings), VOTE_2S).boundaries, ())

    def test_the_default_vote_outvotes_ten_seconds_of_misread_days(self) -> None:
        # A run of misreads outlasting a 2 s vote flips the stable day there and back;
        # the default vote, set by a sweep on real tapes, outvotes it.
        readings = days_from([(0.0, JUNE), (20.0, JULY), (30.0, JUNE)], 60.0)
        self.assertIn(JULY, {r.day for r in stable_days(readings, VOTE_2S)})
        kept = stable_days(readings, DecideConfig())
        self.assertEqual({r.day for r in kept}, {JUNE})
        self.assertEqual(decide(tape(readings, 60.0), DecideConfig()).boundaries, ())

    def test_a_lone_parsed_day_is_not_stable(self) -> None:
        readings = [dated(0.0, JUNE), dated(1.0, None), dated(9.0, JUNE)]
        self.assertEqual(stable_days(readings, VOTE_2S), [])

    def test_a_tie_is_not_a_strict_majority(self) -> None:
        readings = [dated(0.0, JUNE), dated(1.0, JULY)]
        self.assertEqual(stable_days(readings, VOTE_2S), [])

    def test_the_vote_window_is_inclusive_and_the_readings_come_back_in_time_order(
        self,
    ) -> None:
        readings = [dated(2.0, JUNE), dated(0.0, JUNE)]
        kept = stable_days(readings, VOTE_2S)
        self.assertEqual([r.t for r in kept], [0.0, 2.0])
        self.assertEqual(stable_days(readings, DecideConfig(day_vote_s=1.9)), [])

    def test_a_voter_exactly_the_window_away_on_the_tenth_second_grid_votes(
        self,
    ) -> None:
        # 2.1 - 2.0 is a hair over 0.1 in floating point; the bound is rounded first.
        readings = [dated(0.1, JUNE), dated(2.1, JUNE)]
        kept = stable_days(readings, VOTE_2S)
        self.assertEqual([r.t for r in kept], [0.1, 2.1])

    def test_a_stamped_reading_votes_with_its_own_day(self) -> None:
        readings = [ClockReading(0.0, SIX, "", JUNE), dated(1.0, JUNE)]
        self.assertEqual(len(stable_days(readings, VOTE_2S)), 2)


class UnparsedDayTests(unittest.TestCase):
    def test_a_reading_with_no_day_is_refused_where_one_is_needed(self) -> None:
        with self.assertRaises(ValueError):
            list(day_changes([dated(0.0, None), dated(1.0, JUNE)]))


class JudgeByDayTests(unittest.TestCase):
    def test_a_date_change_across_a_cut_is_cut_and_date_high(self) -> None:
        sig = tape(days_from([(0.0, JUNE), (10.0, JULY)], 20.0), cuts=[10.0])
        result = decide(sig, VOTE_2S)
        expected = Boundary(
            10.0,
            10.0,
            "cut+date",
            "high",
            "cut and date change 1997-06-14 to 1997-07-02",
        )
        self.assertEqual(result.boundaries, (expected,))
        self.assertEqual(len(result.clips), 2)

    def test_a_next_day_across_a_cut_still_confirms_it(self) -> None:
        sig = tape(days_from([(0.0, JUNE), (10.0, NEXT_DAY)], 20.0), cuts=[10.0])
        (boundary,) = decide(sig, VOTE_2S).boundaries
        self.assertEqual((boundary.kind, boundary.confidence), ("cut+date", "high"))

    def test_the_same_date_across_a_cut_is_a_medium_cut_never_rejected(self) -> None:
        sig = tape(days_from([(0.0, JUNE)], 20.0), cuts=[10.0])
        result = decide(sig, VOTE_2S)
        self.assertEqual(
            result.boundaries,
            (Boundary(10.0, 10.0, "cut", "medium", "cut, date-only stamp"),),
        )
        self.assertEqual(result.rejected, ())

    def test_a_side_with_no_day_is_a_medium_date_only_cut(self) -> None:
        readings = [dated(float(t), JUNE) for t in range(10)]
        result = judge_cut(10.0, (), VOTE_2S, stable_days(readings, VOTE_2S))
        self.assertEqual(
            result, Boundary(10.0, 10.0, "cut", "medium", "cut, date-only stamp")
        )

    def test_a_clock_reading_on_one_side_keeps_the_cut_unreadable_on_the_same_day(
        self,
    ) -> None:
        # The date-only reason is for a cut with no clock reading on either side.
        clock = [ClockReading(t, s, "", JUNE) for t, s in ticking(0, 10, SIX) if s]
        clock += [dated(float(t), JUNE) for t in range(11, 20)]
        result = decide(tape(clock, cuts=[10.0]), VOTE_2S)
        self.assertEqual(
            result.boundaries,
            (Boundary(10.0, 10.0, "cut", "medium", "cut, clock unreadable"),),
        )

    def test_a_clock_reading_on_one_side_still_confirms_a_day_change(self) -> None:
        clock = [ClockReading(t, s, "", JUNE) for t, s in ticking(0, 10, SIX) if s]
        clock += [dated(float(t), JULY) for t in range(11, 20)]
        (boundary,) = decide(tape(clock, cuts=[10.0]), VOTE_2S).boundaries
        self.assertEqual((boundary.kind, boundary.confidence), ("cut+date", "high"))

    def test_days_outside_the_clock_window_are_ignored(self) -> None:
        readings = [
            dated(0.0, JUNE),
            dated(1.0, JUNE),
            dated(19.0, JULY),
            dated(20.0, JULY),
        ]
        result = judge_cut(10.0, (), VOTE_2S, stable_days(readings, VOTE_2S))
        self.assertEqual(
            result, Boundary(10.0, 10.0, "cut", "medium", "cut, clock unreadable")
        )

    def test_a_continuous_clock_still_rejects_whatever_the_days(self) -> None:
        clock = [ClockReading(t, s, "", JUNE) for t, s in ticking(0, 20, SIX) if s]
        result = judge_cut(10.0, clock, VOTE_2S, stable_days(clock, VOTE_2S))
        self.assertEqual(result, Rejected(10.0, "clock continuous"))


class DateBoundaryTests(unittest.TestCase):
    def test_a_date_change_with_no_cut_is_one_medium_date_boundary(self) -> None:
        sig = tape(days_from([(0.0, JUNE), (10.0, JULY)], 20.0))
        result = decide(sig, VOTE_2S)
        expected = Boundary(
            9.5, 9.5, "date", "medium", "date change 1997-06-14 to 1997-07-02"
        )
        self.assertEqual(result.boundaries, (expected,))
        self.assertEqual(
            [(c.start, c.end) for c in result.clips], [(0.0, 9.5), (9.5, 20.0)]
        )

    def test_exactly_one_day_on_is_a_recording_past_midnight_not_a_boundary(
        self,
    ) -> None:
        sig = tape(days_from([(0.0, JUNE), (10.0, NEXT_DAY)], 20.0))
        self.assertEqual(decide(sig, VOTE_2S).boundaries, ())

    def test_one_day_on_with_non_midnight_clocks_emits_date_boundary(self) -> None:
        # e.g. 19:32 -> next day 19:28 is a 24-hour jump, not a midnight rollover.
        before = ClockReading(9.0, datetime(1997, 6, 14, 19, 32, 0), "", JUNE)
        after = ClockReading(10.0, datetime(1997, 6, 15, 19, 28, 0), "", NEXT_DAY)
        changes = list(day_changes([before, after]))
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0][0], (before, after))

    def test_one_day_on_with_midnight_clocks_is_suppressed(self) -> None:
        before = ClockReading(9.0, datetime(1997, 6, 14, 23, 55, 0), "", JUNE)
        after = ClockReading(10.0, datetime(1997, 6, 15, 0, 5, 0), "", NEXT_DAY)
        self.assertEqual(list(day_changes([before, after])), [])
        # Exact midnight window boundaries: 22:00 and 03:00.
        edge_a = ClockReading(9.0, datetime(1997, 6, 14, 22, 0, 0), "", JUNE)
        edge_b = ClockReading(10.0, datetime(1997, 6, 15, 3, 0, 0), "", NEXT_DAY)
        self.assertEqual(list(day_changes([edge_a, edge_b])), [])

    def test_one_day_on_with_late_night_to_morning_clocks_emits_date_boundary(
        self,
    ) -> None:
        before = ClockReading(9.0, datetime(1997, 6, 14, 23, 0, 0), "", JUNE)
        after = ClockReading(10.0, datetime(1997, 6, 15, 9, 0, 0), "", NEXT_DAY)
        self.assertEqual(len(list(day_changes([before, after]))), 1)

    def test_one_day_on_with_clock_on_one_side_only_is_suppressed(self) -> None:
        before = ClockReading(9.0, datetime(1997, 6, 14, 19, 32, 0), "", JUNE)
        after = dated(10.0, NEXT_DAY)
        self.assertEqual(list(day_changes([before, after])), [])

    def test_one_day_back_is_a_boundary(self) -> None:
        sig = tape(days_from([(0.0, JUNE), (10.0, DAY_BEFORE)], 20.0))
        (boundary,) = decide(sig, VOTE_2S).boundaries
        self.assertEqual((boundary.kind, boundary.start), ("date", 9.5))

    def test_a_date_change_across_a_gap_is_the_gap_alone(self) -> None:
        sig = tape(
            days_from([(0.0, JUNE), (10.0, JULY)], 20.0), junk={(9.5, 10.0): "blue"}
        )
        self.assertEqual([b.kind for b in decide(sig, VOTE_2S).boundaries], ["gap"])

    def test_a_date_change_with_a_clock_jump_is_the_clock_boundary_alone(self) -> None:
        later = datetime(1997, 7, 2, 9, 0, 0)
        clock = [
            ClockReading(t, s, "", s.date())
            for t, s in ticking(0, 10, SIX) + ticking(10, 20, later)
            if s
        ]
        self.assertEqual(
            [b.kind for b in decide(tape(clock), VOTE_2S).boundaries], ["clock"]
        )

    def test_a_clock_boundary_explains_a_day_change_inside_its_readings(
        self,
    ) -> None:
        # One recording change: the date pass must not add a second, 2.5 s clip.
        later = datetime(1997, 7, 2, 9, 0, 0)
        clock = [ClockReading(t, s, "", JUNE) for t, s in ticking(0, 5, SIX) if s]
        clock += days_from([(0.0, JUNE), (13.0, JULY)], 16.0)[5:]
        clock += [ClockReading(t, s, "", JULY) for t, s in ticking(16, 30, later) if s]
        result = decide(tape(clock, duration=30.0), VOTE_2S)
        self.assertEqual([b.kind for b in result.boundaries], ["clock"])

    def test_implausible_future_or_ancient_year_readings_are_ignored(self) -> None:
        future = date(2062, 12, 25)
        ancient = date(1972, 1, 1)
        sig = tape(days_from([(0.0, JUNE), (7.0, future), (14.0, ancient)], 20.0))
        self.assertEqual(decide(sig, VOTE_2S).boundaries, ())

    def test_year_filter_can_be_disabled_or_explicitly_capped(self) -> None:
        future = date(2062, 12, 25)
        sig = tape(days_from([(0.0, JUNE), (10.0, future)], 20.0))
        cfg_off = DecideConfig(day_vote_s=2.0, min_year=0, max_year=-1)
        self.assertEqual(len(decide(sig, cfg_off).boundaries), 1)
        cfg_cap = DecideConfig(day_vote_s=2.0, max_year=2000)
        self.assertEqual(decide(sig, cfg_cap).boundaries, ())


class FirstStampTests(unittest.TestCase):
    def test_a_date_only_clip_takes_its_first_stable_day(self) -> None:
        readings = [dated(0.0, JULY), *days_from([(0.0, JUNE)], 20.0)[1:]]
        (clip,) = decide(tape(readings), VOTE_2S).clips
        self.assertEqual(clip.first_stamp, JUNE)

    def test_a_stable_stamp_wins_over_an_earlier_day(self) -> None:
        clock = [dated(0.0, JUNE), dated(1.0, JUNE)]
        clock += [ClockReading(t, s, "", JUNE) for t, s in ticking(5, 20, SIX) if s]
        (clip,) = decide(tape(clock), VOTE_2S).clips
        self.assertEqual(clip.first_stamp, SIX)


DAY_CHOICES = [None, JUNE, JUNE, JULY, NEXT_DAY]


class StableDayProperties(unittest.TestCase):
    @given(st.lists(st.sampled_from(DAY_CHOICES), max_size=40))
    def test_fuzz_stable_days(self, days: list[date | None]) -> None:
        readings = [dated(i * 0.5, d) for i, d in enumerate(days)]
        kept = stable_days(readings, VOTE_2S)
        self.assertEqual([r.t for r in kept], sorted(r.t for r in kept))
        for r in readings:
            near = [o.day for o in readings if o.day and abs(o.t - r.t) <= 2.0]
            majority = 2 * sum(d == r.day for d in near) > len(near)
            stable = r.day is not None and len(near) >= 2 and majority
            self.assertEqual(r in kept, stable)


if __name__ == "__main__":
    unittest.main()
