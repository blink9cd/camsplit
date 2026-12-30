"""Tests for cs_vote extensions: AM/PM clock clustering, reset years, and short clips."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_vote  # noqa: E402 - import follows the sys.path bootstrap above
from cs_categorize_types import DateVote, Flag  # noqa: E402 - same bootstrap
from cs_types import ClockReading  # noqa: E402 - same bootstrap

THIS_YEAR = 2026
D = date(1997, 6, 14)


def reading(
    t: float, day: date | None = None, stamp: datetime | None = None, text: str = ""
) -> ClockReading:
    """A stamp reading at `t`, dated `day` and timed by `stamp` when given."""
    return ClockReading(t=t, stamp=stamp, text=text, day=day)


def dated(day: date | None, share: float = 1.0, voters: int = 5) -> DateVote:
    """A vote for `day` with `share` of `voters` behind it."""
    winners = round(share * voters)
    return DateVote(day, None, share if day else 0.0, voters if day else 0, winners, "")


class ClockClusterTests(unittest.TestCase):
    """_pick_timed chooses the largest agreeing clock cluster, breaking ties by detail."""

    def test_largest_cluster_beats_early_am_pm_flip_pair(self) -> None:
        rs = [
            reading(1.0, D, datetime(1997, 6, 14, 7, 37, 0), "JUN 14 1997 7:37"),
            reading(2.0, D, datetime(1997, 6, 14, 7, 37, 1), "JUN 14 1997 7:37"),
            *[
                reading(
                    3.0 + i,
                    D,
                    datetime(1997, 6, 14, 19, 37, 2) + timedelta(seconds=i),
                    f"JUN 14 1997 7:37:{2 + i:02d}PM",
                )
                for i in range(10)
            ],
        ]
        v = cs_vote.vote(rs, 0.0, 30.0)
        self.assertEqual(v.hhmm, "19:37")
        self.assertIn("7:37:02PM", v.text)

    def test_cluster_tie_breaks_by_seconds_and_meridiem_then_earliest(self) -> None:
        rs = [
            reading(1.0, D, datetime(1997, 6, 14, 7, 37, 0), "JUN 14 1997 7:37"),
            reading(2.0, D, datetime(1997, 6, 14, 7, 37, 1), "JUN 14 1997 7:37"),
            reading(3.0, D, datetime(1997, 6, 14, 19, 37, 2), "JUN 14 1997 7:37:02PM"),
            reading(4.0, D, datetime(1997, 6, 14, 19, 37, 3), "JUN 14 1997 7:37:03PM"),
        ]
        self.assertEqual(cs_vote.vote(rs, 0.0, 10.0).hhmm, "19:37")

        rs_tied = [
            reading(1.0, D, datetime(1997, 6, 14, 7, 37, 0), "JUN 14 1997 7:37:00AM"),
            reading(2.0, D, datetime(1997, 6, 14, 7, 37, 1), "JUN 14 1997 7:37:01AM"),
            reading(3.0, D, datetime(1997, 6, 14, 19, 37, 2), "JUN 14 1997 7:37:02PM"),
            reading(4.0, D, datetime(1997, 6, 14, 19, 37, 3), "JUN 14 1997 7:37:03PM"),
        ]
        self.assertEqual(cs_vote.vote(rs_tied, 0.0, 10.0).hhmm, "07:37")


class ResetYearAndShortClipTests(unittest.TestCase):
    """Reset-year drift and short-clip 2/2 unanimous voting rules."""

    def test_reset_years_flags_drifted_dates_without_duplicating_jan_1(self) -> None:
        drifted = DateVote(date(1986, 7, 21), None, 1.0, 5, 5, "")
        jan1 = DateVote(date(1986, 1, 1), None, 1.0, 5, 5, "")
        other = DateVote(date(1997, 6, 14), None, 1.0, 5, 5, "")
        reset = frozenset({1986})
        self.assertEqual(
            cs_vote.flags_for(
                [drifted], 0, min_confidence=0.8, this_year=THIS_YEAR, reset_years=reset
            ),
            (Flag.RESET_CLOCK,),
        )
        self.assertEqual(
            cs_vote.flags_for(
                [jan1], 0, min_confidence=0.8, this_year=THIS_YEAR, reset_years=reset
            ),
            (Flag.RESET_CLOCK,),
        )
        self.assertEqual(
            cs_vote.flags_for(
                [other], 0, min_confidence=0.8, this_year=THIS_YEAR, reset_years=reset
            ),
            (),
        )

    def test_tape_reset_years_collects_non_override_jan_1_years(self) -> None:
        votes = [
            dated(date(1986, 1, 1)),
            dated(date(1986, 7, 21)),
            DateVote(date(1999, 1, 1), None, 1.0, 1, 1, "override", override=True),
            dated(None),
        ]
        self.assertEqual(cs_vote.tape_reset_years(votes), frozenset({1986}))

    def test_short_clip_unanimous_two_of_two_passes(self) -> None:
        two_of_two = DateVote(D, None, 1.0, 2, 2, "")
        one_of_two = DateVote(D, None, 0.5, 2, 1, "")
        one_of_one = DateVote(D, None, 1.0, 1, 1, "")
        self.assertEqual(
            cs_vote.flags_for(
                [two_of_two],
                0,
                min_confidence=0.8,
                this_year=THIS_YEAR,
                short_clip=True,
            ),
            (),
        )
        self.assertEqual(
            cs_vote.flags_for(
                [two_of_two],
                0,
                min_confidence=0.8,
                this_year=THIS_YEAR,
                short_clip=False,
            ),
            (Flag.LOW_CONFIDENCE,),
        )
        self.assertEqual(
            cs_vote.flags_for(
                [one_of_two],
                0,
                min_confidence=0.8,
                this_year=THIS_YEAR,
                short_clip=True,
            ),
            (Flag.LOW_CONFIDENCE,),
        )
        self.assertEqual(
            cs_vote.flags_for(
                [one_of_one],
                0,
                min_confidence=0.8,
                this_year=THIS_YEAR,
                short_clip=True,
            ),
            (Flag.LOW_CONFIDENCE,),
        )


if __name__ == "__main__":
    unittest.main()
