"""Tests for the one-digit misread rule: a clock jump one glyph explains.

Every stamp here is invented. A clock jump no cut claimed is no mark when the reading after
it equals the reading before it, carried on by the tape time between them within 1 s, in
every year, month, day, hour, and minute digit but at most `misread_digits` of them, and the
jump comes at a minute rollover (both readings showing their seconds) or is a whole number
of days; a jump that differs only in its seconds, or in more digits, or one digit off
mid-minute (a real short pause), stays a mark, and the revert rule judges first.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_misread  # noqa: E402 - import follows the sys.path bootstrap above
from cs_decide import DecideConfig, decide  # noqa: E402 - same bootstrap
from cs_types import ClockReading, Decision, Rejected  # noqa: E402 - same bootstrap
from test_cs_days import JULY, JUNE, tape  # noqa: E402 - shared fixture builders
from test_cs_decide import SIX, ticking  # noqa: E402 - shared fixture builders
from test_cs_revert import REVERTED, kinds  # noqa: E402 - shared fixture builders
from test_cs_revert import stamped as unshown  # noqa: E402 - shared fixture builders

ONE = ", one digit misread"
#: The tape's first reading for a minute rollover at 20 s: 06:59:40, so 20 s on is 07:00:00.
BEFORE_ROLL = datetime(1997, 6, 14, 6, 59, 40)
#: 07:00:00 with its minute ones digit read as 9: 540 s ahead, and it never reverts.
ROLL_MISREAD = datetime(1997, 6, 14, 7, 9, 0)
#: The 4th with its blank day tens position read as 1, and the 4th read right 20 s on.
DAY_MISREAD = datetime(1997, 6, 14, 6, 0, 0)
DAY_RIGHT = datetime(1997, 6, 4, 6, 0, 20)
#: 07:00:00 read with both minute digits wrong: two digits off, at the rollover.
ROLL_TWO = datetime(1997, 6, 14, 7, 19, 0)


def shown(moment: datetime, seconds: bool = True) -> str:
    """The OCR text of a two-line stamp showing `moment`, with or without its seconds."""
    clock = f"{moment:%H:%M:%S}" if seconds else f"{moment:%H:%M}"
    return f"{moment:%b} {moment.day} {moment.year}\n{clock}".upper()


def stamped(segments: Sequence[tuple[float, float, datetime]]) -> list[ClockReading]:
    """Readings once a second, each segment ticking from its moment, its seconds shown."""
    return [
        replace(r, text=shown(r.stamp)) if r.stamp is not None else r
        for r in unshown(list(segments))
    ]


def minutes_only(
    segments: Sequence[tuple[float, float, datetime]],
) -> list[ClockReading]:
    """Like `stamped`, but the stamp shows no seconds: each parses as second 0."""
    return [
        ClockReading(r.t, r.stamp.replace(second=0), shown(r.stamp, False), r.day)
        for r in unshown(list(segments))
        if r.stamp is not None
    ]


def reading_shown(t: float, stamp: datetime) -> ClockReading:
    """One clock reading whose text shows its stamp, seconds included."""
    return ClockReading(t, stamp, shown(stamp))


def rollover(
    cfg: DecideConfig = DecideConfig(), cuts: list[float] | None = None
) -> Decision:
    """Decide a 40 s tape whose minute rollover at 20 s is misread 9 for 0 and stays so."""
    clock = stamped([(0, 20, BEFORE_ROLL), (20, 40, ROLL_MISREAD)])
    return decide(tape(clock, 40.0, cuts or []), cfg)


def one_digit_at(carried: datetime) -> Decision:
    """Decide a 40 s tape whose reading at 20 s should be `carried` but reads its minute
    ones digit 5 off, the reading before it at 19 s ticking on to `carried` exactly."""
    wrong = carried.replace(
        minute=carried.minute // 10 * 10 + (carried.minute + 5) % 10
    )
    clock = stamped([(0, 20, carried - timedelta(seconds=20)), (20, 40, wrong)])
    return decide(tape(clock, 40.0), DecideConfig())


def days_off(off: timedelta) -> Decision:
    """Decide a 40 s tape whose reading at 20 s is 10 days plus `off` ahead, mid-minute."""
    ahead = SIX + timedelta(days=10, seconds=20) + off
    clock = stamped([(0, 20, SIX), (20, 40, ahead)])
    return decide(tape(clock, 40.0), DecideConfig())


def reading(t: float, stamp: datetime | None) -> ClockReading:
    """One clock reading with no OCR text."""
    return ClockReading(t, stamp, "")


class DigitsMisreadTests(unittest.TestCase):
    def test_a_rollover_misread_differs_in_one_digit(self) -> None:
        before = reading(19.0, BEFORE_ROLL + timedelta(seconds=19))
        self.assertEqual(
            cs_misread.digits_misread(before, reading(20.0, ROLL_MISREAD)), 1
        )

    def test_a_day_tens_misread_differs_in_one_digit(self) -> None:
        before = reading(19.0, DAY_MISREAD + timedelta(seconds=19))
        self.assertEqual(cs_misread.digits_misread(before, reading(20.0, DAY_RIGHT)), 1)

    def test_a_seconds_only_change_differs_in_no_digit(self) -> None:
        after = reading(20.0, SIX + timedelta(seconds=50))
        self.assertEqual(cs_misread.digits_misread(reading(19.0, SIX), after), 0)

    def test_a_jump_of_eleven_minutes_differs_in_two_digits(self) -> None:
        after = reading(1.0, SIX + timedelta(minutes=11, seconds=1))
        self.assertEqual(cs_misread.digits_misread(reading(0.0, SIX), after), 2)

    def test_a_reading_a_tick_off_still_matches_within_1_s(self) -> None:
        # 06:59:58 then 07:09:00 a second later: carried on exactly it is 06:59:59, two
        # digits off; one second more it is 07:00:00, one digit off.
        before = reading(19.0, BEFORE_ROLL + timedelta(seconds=18))
        self.assertEqual(
            cs_misread.digits_misread(before, reading(20.0, ROLL_MISREAD)), 1
        )

    def test_the_year_is_compared_as_its_two_stamp_digits(self) -> None:
        # 1997 to 2027 is one digit of a two-digit year, three of a four-digit one.
        after = reading(0.0, SIX.replace(year=SIX.year + 30))
        self.assertEqual(cs_misread.digits_misread(reading(0.0, SIX), after), 1)

    def test_a_reading_without_a_stamp_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            cs_misread.digits_misread(reading(0.0, None), reading(1.0, SIX))

    @given(
        st.datetimes(datetime(1990, 1, 1), datetime(2030, 12, 31)),
        st.integers(0, 10**6),
        st.integers(0, 10**8),
    )
    def test_property_digits_misread(
        self, start: datetime, elapsed: int, jump: int
    ) -> None:
        moment = start.replace(microsecond=0)
        before = reading(0.0, moment)
        ticked = reading(float(elapsed), moment + timedelta(seconds=elapsed))
        jumped = reading(float(elapsed), moment + timedelta(seconds=elapsed + jump))
        self.assertEqual(cs_misread.digits_misread(before, ticked), 0)
        count = cs_misread.digits_misread(before, jumped)
        self.assertGreaterEqual(count, 0)
        self.assertLessEqual(count, len(datetime.min.strftime(cs_misread.DIGIT_FORMAT)))


class ReasonTests(unittest.TestCase):
    def test_one_digit_reads_one_digit_misread(self) -> None:
        self.assertEqual(
            cs_misread.misread_reason("clock jump x", 1), "clock jump x" + ONE
        )

    def test_more_digits_are_counted(self) -> None:
        self.assertEqual(
            cs_misread.misread_reason("clock jump x", 3),
            "clock jump x, 3 digits misread",
        )


class MisreadRuleTests(unittest.TestCase):
    def test_the_default_allows_one_digit(self) -> None:
        self.assertEqual(DecideConfig().misread_digits, 1)

    def test_a_misread_rollover_is_rejected_not_marked(self) -> None:
        result = rollover()
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            result.rejected,
            (Rejected(19.5, "clock jump 06:59:59 to 07:09:00" + ONE),),
        )

    def test_a_reading_a_tick_off_is_still_a_misread(self) -> None:
        clock = stamped(
            [(0, 20, BEFORE_ROLL - timedelta(seconds=1)), (20, 40, ROLL_MISREAD)]
        )
        result = decide(tape(clock, 40.0), DecideConfig())
        self.assertEqual(kinds(result), [])
        self.assertEqual([r.t for r in result.rejected], [19.5])

    def test_a_misread_day_tens_digit_still_explains_its_date_change(self) -> None:
        # The dropped jump's reading interval is taken, so no date mark at it either.
        clock = stamped([(0, 20, DAY_MISREAD), (20, 80, DAY_RIGHT)])
        result = decide(tape(clock, 80.0), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual(
            result.rejected,
            (Rejected(19.5, "clock jump 06:00:19 to 06:00:20" + ONE),),
        )

    def test_a_jump_in_the_seconds_only_is_kept(self) -> None:
        clock = stamped([(0, 20, SIX), (20, 40, SIX + timedelta(seconds=50))])
        result = decide(tape(clock, 40.0), DecideConfig())
        self.assertEqual(kinds(result), [(19.5, "clock")])
        self.assertEqual(result.rejected, ())

    def test_a_jump_in_two_digits_is_kept(self) -> None:
        clock = stamped([(0, 20, BEFORE_ROLL), (20, 40, ROLL_TWO)])
        self.assertEqual(
            kinds(decide(tape(clock, 40.0), DecideConfig())), [(19.5, "clock")]
        )

    def test_a_larger_bound_drops_two_digits_and_counts_them(self) -> None:
        clock = stamped([(0, 20, BEFORE_ROLL), (20, 40, ROLL_TWO)])
        result = decide(tape(clock, 40.0), DecideConfig(misread_digits=2))
        self.assertEqual(kinds(result), [])
        self.assertEqual(
            [r.reason for r in result.rejected],
            ["clock jump 06:59:59 to 07:19:00, 2 digits misread"],
        )

    def test_a_bound_of_0_or_less_turns_the_rule_off(self) -> None:
        for bound in (0, -1):
            with self.subTest(bound=bound):
                result = rollover(DecideConfig(misread_digits=bound))
                self.assertEqual(kinds(result), [(19.5, "clock")])
                self.assertEqual(result.rejected, ())

    def test_a_jump_a_cut_claimed_is_untouched(self) -> None:
        result = rollover(cuts=[20.0])
        self.assertEqual(kinds(result), [(20.0, "cut+clock")])
        self.assertEqual(result.rejected, ())

    def test_a_misread_jump_does_not_block_a_date_revert_across_it(self) -> None:
        # The day reads July from 20 s to 50 s and June either side; the clock's minute
        # ones digit is misread from its rollover at 35 s on. A kept clock mark there would
        # keep both dates.
        rolls = datetime(1997, 6, 14, 5, 59, 25)
        clock = [(0, 35, rolls), (35, 80, datetime(1997, 6, 14, 6, 9, 0))]
        readings = [
            ClockReading(t, s, shown(s), JULY if 20 <= t < 50 else JUNE)
            for start, end, moment in clock
            for t, s in ticking(start, end, moment)
            if s is not None
        ]
        result = decide(tape(readings, 80.0), DecideConfig(day_vote_s=2.0))
        self.assertEqual(kinds(result), [])
        self.assertEqual(
            [(r.t, r.reason.split(", ")[-1]) for r in result.rejected],
            [
                (19.5, "stamp reverted within 60 s"),
                (34.5, "one digit misread"),
                (49.5, "stamp reverted within 60 s"),
            ],
        )

    def test_a_misread_that_changes_back_is_a_reverted_pair(self) -> None:
        # The revert rule judges first. The first jump
        # is a one-digit rollover misread, the second returns to the clock carried on.
        clock = stamped(
            [
                (0, 10, datetime(1997, 6, 14, 6, 59, 50)),
                (10, 25, datetime(1997, 6, 14, 7, 9, 0)),
                (25, 40, datetime(1997, 6, 14, 7, 0, 15)),
            ]
        )
        result = decide(tape(clock, 40.0), DecideConfig())
        self.assertEqual(kinds(result), [])
        self.assertEqual(
            [r.reason[-len(REVERTED) :] for r in result.rejected], [REVERTED] * 2
        )
        self.assertEqual(
            result, decide(tape(clock, 40.0), DecideConfig(misread_digits=0))
        )


class NarrowedRuleTests(unittest.TestCase):
    """One digit off is a misread only at a minute
    rollover or a whole number of days off; anywhere else it is a real short pause."""

    def test_a_one_digit_jump_mid_minute_is_a_real_pause_and_kept(self) -> None:
        result = one_digit_at(datetime(1997, 6, 14, 6, 0, 30))
        self.assertEqual(kinds(result), [(19.5, "clock")])
        self.assertEqual(result.rejected, ())

    def test_a_jump_within_2_s_of_the_rollover_is_dropped(self) -> None:
        for carried in (
            datetime(1997, 6, 14, 6, 59, 58),
            datetime(1997, 6, 14, 7, 0, 2),
        ):
            with self.subTest(carried=carried):
                result = one_digit_at(carried)
                self.assertEqual(kinds(result), [])
                self.assertEqual(
                    [r.reason[-len(ONE) :] for r in result.rejected], [ONE]
                )

    def test_a_jump_3_s_from_the_rollover_is_kept(self) -> None:
        for carried in (
            datetime(1997, 6, 14, 6, 59, 57),
            datetime(1997, 6, 14, 7, 0, 3),
        ):
            with self.subTest(carried=carried):
                self.assertEqual(kinds(one_digit_at(carried)), [(19.5, "clock")])

    def test_a_whole_number_of_days_within_2_s_is_dropped(self) -> None:
        for off in (timedelta(seconds=2), timedelta(seconds=-2), timedelta(0)):
            with self.subTest(off=off):
                result = days_off(off)
                self.assertEqual(kinds(result), [])
                self.assertEqual(
                    [r.reason[-len(ONE) :] for r in result.rejected], [ONE]
                )

    def test_a_whole_number_of_days_2_5_s_off_is_kept(self) -> None:
        self.assertEqual(kinds(days_off(timedelta(seconds=2.5))), [(19.5, "clock")])

    def test_the_rollover_is_read_from_the_carried_on_seconds(self) -> None:
        before = reading(0.0, datetime(1997, 6, 14, 6, 59, 57))
        self.assertTrue(cs_misread.near_rollover(before, reading(1.0, SIX)))
        self.assertFalse(cs_misread.near_rollover(before, reading(0.0, SIX)))

    def test_no_days_is_never_a_whole_number_of_days(self) -> None:
        before = reading(0.0, SIX)
        self.assertFalse(
            cs_misread.near_whole_days(before, reading(0.0, SIX + timedelta(seconds=1)))
        )
        ahead = SIX + timedelta(days=-1, seconds=1)
        self.assertTrue(cs_misread.near_whole_days(before, reading(0.0, ahead)))


class SecondsShownTests(unittest.TestCase):
    """A stamp without seconds parses as second 0, so it says nothing of a rollover."""

    def test_a_five_minute_pause_on_a_stamp_without_seconds_is_kept(self) -> None:
        clock = minutes_only(
            [
                (0, 10, datetime(1997, 6, 14, 6, 30, 0)),
                (10, 20, datetime(1997, 6, 14, 6, 35, 0)),
            ]
        )
        result = decide(tape(clock, 20.0), DecideConfig())
        self.assertEqual(kinds(result), [(9.5, "clock")])
        self.assertEqual(result.rejected, ())

    def test_a_whole_day_misread_without_seconds_is_still_dropped(self) -> None:
        clock = minutes_only(
            [
                (0, 30, datetime(1997, 6, 14, 6, 30, 0)),
                (30, 60, datetime(1997, 6, 4, 6, 30, 30)),
            ]
        )
        result = decide(tape(clock, 60.0), DecideConfig())
        self.assertEqual(result.boundaries, ())
        self.assertEqual([r.reason[-len(ONE) :] for r in result.rejected], [ONE])

    def test_both_readings_must_show_their_seconds(self) -> None:
        moment = datetime(1997, 6, 14, 6, 59, 59)
        with_s = ClockReading(0.0, moment, shown(moment))
        without = ClockReading(0.0, moment, shown(moment, False))
        self.assertTrue(cs_misread.both_show_seconds(with_s, with_s))
        self.assertFalse(cs_misread.both_show_seconds(with_s, without))
        self.assertFalse(cs_misread.both_show_seconds(without, with_s))


class SplitMisreadsTests(unittest.TestCase):
    def test_nothing_to_split_gives_nothing(self) -> None:
        self.assertEqual(cs_misread.split_misreads([], 1), ([], []))

    def test_kept_and_dropped_jumps_each_keep_time_order(self) -> None:
        rolled = (
            reading_shown(0.0, datetime(1997, 6, 14, 6, 59, 59)),
            reading_shown(1.0, datetime(1997, 6, 14, 7, 9, 0)),
        )
        paused = (
            reading_shown(10.0, datetime(1997, 6, 14, 6, 0, 29)),
            reading_shown(11.0, datetime(1997, 6, 14, 6, 5, 30)),
        )
        days = (
            reading_shown(20.0, SIX),
            reading_shown(21.0, SIX + timedelta(days=10, seconds=1)),
        )
        two = (
            reading_shown(30.0, datetime(1997, 6, 14, 6, 0, 29)),
            reading_shown(31.0, datetime(1997, 6, 14, 6, 11, 30)),
        )
        changes = [(rolled, "a"), (paused, "b"), (days, "c"), (two, "d")]
        self.assertEqual(
            cs_misread.split_misreads(changes, 1),
            ([(paused, "b"), (two, "d")], [(rolled, "a" + ONE), (days, "c" + ONE)]),
        )


if __name__ == "__main__":
    unittest.main()
