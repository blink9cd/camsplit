"""Tests for cs_vote: a clip's date by vote of its stamp readings, its flags, and its place."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_cut  # noqa: E402 - import follows the sys.path bootstrap above
import cs_vote  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    DateVote,
    Flag,
)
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


def source(slug: str = "family", index: int = 3) -> ClipSource:
    """Clip `index` of the tape with `slug`."""
    return ClipSource(
        path=Path("clips") / f"{slug}_clip{index:02d}.mp4",
        tape_slug=slug,
        tape_name="tape.mp4",
        index=index,
        start=0.0,
        end=10.0,
        stamp_box=None,
    )


def flags(votes: list[DateVote], i: int, minimum: float = 0.8) -> tuple[Flag, ...]:
    """The flags of vote `i` among `votes`, judged this year."""
    return cs_vote.flags_for(votes, i, min_confidence=minimum, this_year=THIS_YEAR)


class VoteTests(unittest.TestCase):
    """The voters are the dated readings in the span; the most common day wins."""

    def test_vote_share_and_time(self) -> None:
        rs = [
            reading(1.0, D, datetime(1997, 6, 14, 15, 41), "JUN 14 1997\n3:41PM"),
            reading(2.0, D),
            reading(3.0, date(1997, 6, 15)),
            reading(9.0, D),
        ]
        v = cs_vote.vote(rs, 0.0, 5.0)
        self.assertEqual((v.day, v.hhmm, v.voters, v.winners), (D, "15:41", 3, 2))
        self.assertAlmostEqual(v.share, 2 / 3)
        self.assertEqual(v.text, "JUN 14 1997\n3:41PM")

    def test_no_voters(self) -> None:
        rs = [reading(1.0, None, None, "garbage"), reading(6.0, D)]
        self.assertEqual(
            cs_vote.vote(rs, 0.0, 5.0), DateVote(None, None, 0.0, 0, 0, "")
        )

    def test_span_is_half_open(self) -> None:
        rs = [reading(5.0, D), reading(10.0, date(1997, 6, 15))]
        v = cs_vote.vote(rs, 5.0, 10.0)
        self.assertEqual((v.day, v.voters), (D, 1))

    def test_tie_goes_to_the_earliest_day(self) -> None:
        later = date(1997, 6, 15)
        rs = [
            reading(1.0, later),
            reading(2.0, D),
            reading(3.0, later),
            reading(4.0, D),
        ]
        self.assertEqual(cs_vote.vote(rs, 0.0, 5.0).day, D)

    def test_time_from_the_earliest_timed_voter_of_the_day(self) -> None:
        rs = [
            reading(4.0, D, datetime(1997, 6, 14, 9, 5), "late"),
            reading(1.0, D, None, "date only"),
            reading(2.0, D, datetime(1997, 6, 14, 8, 0), "early"),
            reading(0.5, date(1997, 6, 13), datetime(1997, 6, 13, 7, 0), "other day"),
        ]
        v = cs_vote.vote(rs, 0.0, 5.0)
        self.assertEqual((v.hhmm, v.text), ("08:00", "early"))

    def test_text_from_the_earliest_voter_when_none_is_timed(self) -> None:
        rs = [reading(3.0, D, None, "second"), reading(2.0, D, None, "first")]
        v = cs_vote.vote(rs, 0.0, 5.0)
        self.assertEqual((v.hhmm, v.text), (None, "first"))


class FlagTests(unittest.TestCase):
    """Each flag's rule, in the order the flags are reported."""

    def test_reset_clock_any_january_first(self) -> None:
        v = DateVote(date(1999, 1, 1), None, 1.0, 5, 5, "")
        self.assertEqual(
            cs_vote.flags_for([v], 0, min_confidence=0.8, this_year=2026),
            (Flag.RESET_CLOCK,),
        )

    def test_clean_vote_has_no_flag(self) -> None:
        self.assertEqual(flags([dated(D)], 0), ())

    def test_no_stamp_alone(self) -> None:
        self.assertEqual(flags([dated(D), dated(None), dated(D)], 1), (Flag.NO_STAMP,))

    def test_low_share(self) -> None:
        self.assertEqual(flags([dated(D, share=0.6)], 0), (Flag.LOW_CONFIDENCE,))

    def test_share_at_the_minimum_is_enough(self) -> None:
        self.assertEqual(flags([dated(D, share=0.8)], 0), ())

    def test_too_few_voters(self) -> None:
        few = dated(D, voters=cs_vote.MIN_VOTERS - 1)
        self.assertEqual(flags([few], 0), (Flag.LOW_CONFIDENCE,))
        self.assertEqual(flags([dated(D, voters=cs_vote.MIN_VOTERS)], 0), ())

    def test_implausible_years(self) -> None:
        early = date(cs_vote.EARLIEST_YEAR - 1, 6, 1)
        late = date(THIS_YEAR + 1, 6, 1)
        self.assertEqual(flags([dated(early)], 0), (Flag.IMPLAUSIBLE,))
        self.assertEqual(flags([dated(late)], 0), (Flag.IMPLAUSIBLE,))
        edges = [dated(date(cs_vote.EARLIEST_YEAR, 6, 1)), dated(date(THIS_YEAR, 6, 1))]
        self.assertEqual((flags(edges, 0), flags(edges, 1)), ((), ()))

    def test_every_flag_in_order(self) -> None:
        bad = DateVote(date(1970, 1, 1), None, 0.5, 2, 1, "")
        votes = [dated(D), bad, dated(D)]
        self.assertEqual(
            flags(votes, 1),
            (
                Flag.LOW_CONFIDENCE,
                Flag.IMPLAUSIBLE,
                Flag.RESET_CLOCK,
                Flag.OUT_OF_ORDER,
            ),
        )

    def test_out_of_order_skips_undated_neighbors(self) -> None:
        early = D - timedelta(days=30)
        votes = [dated(D), dated(None), dated(early), dated(None), dated(D)]
        self.assertEqual(flags(votes, 2), (Flag.OUT_OF_ORDER,))

    def test_not_out_of_order_without_both_sides(self) -> None:
        early = D - timedelta(days=30)
        self.assertEqual(flags([dated(early), dated(D)], 0), ())
        self.assertEqual(flags([dated(D), dated(early)], 1), ())
        self.assertEqual(flags([dated(None), dated(early), dated(D)], 1), ())

    def test_not_out_of_order_when_one_side_is_not_later(self) -> None:
        early = D - timedelta(days=30)
        self.assertEqual(flags([dated(early), dated(early), dated(D)], 1), ())
        self.assertEqual(flags([dated(D), dated(early), dated(early)], 1), ())


class PlaceTests(unittest.TestCase):
    """A clean clip goes under its year and day; a flagged one goes to undated."""

    def test_dated_with_time(self) -> None:
        v = DateVote(D, "15:41", 1.0, 5, 5, "")
        p = cs_vote.place(source(), v, ())
        self.assertEqual(
            p.relpath,
            PurePosixPath("by_year/1997/1997-06-14_1541_family_clip03.mp4"),
        )
        self.assertTrue(p.dated)

    def test_dated_without_time(self) -> None:
        v = DateVote(D, None, 1.0, 5, 5, "")
        p = cs_vote.place(source(index=104), v, ())
        self.assertEqual(
            p.relpath, PurePosixPath("by_year/1997/1997-06-14_family_clip104.mp4")
        )

    def test_flagged_goes_to_undated(self) -> None:
        v = DateVote(date(1999, 1, 1), None, 1.0, 5, 5, "")
        p = cs_vote.place(source(), v, (Flag.RESET_CLOCK,))
        self.assertEqual(p.relpath, PurePosixPath("undated/family_clip03.mp4"))
        self.assertEqual(p.flags, (Flag.RESET_CLOCK,))
        self.assertFalse(p.dated)

    def test_undated_vote_must_carry_a_flag(self) -> None:
        with self.assertRaises(ValueError):
            cs_vote.place(source(), DateVote(None, None, 0.0, 0, 0, ""), ())


_DAYS = st.dates(min_value=date(1970, 1, 1), max_value=date(2040, 12, 31))
_READING = st.builds(
    reading,
    t=st.floats(min_value=-10.0, max_value=100.0, allow_nan=False),
    day=st.none() | _DAYS,
    stamp=st.none() | st.datetimes(min_value=datetime(1970, 1, 1)),
    text=st.text(max_size=8),
)
_SPAN = st.floats(min_value=-10.0, max_value=100.0, allow_nan=False)
_SLUG = st.from_regex(r"[a-z0-9]+(?:_[a-z0-9]+)*", fullmatch=True)
_INDEX = st.integers(min_value=1, max_value=100_000)
_FLAGS = st.lists(st.sampled_from(list(Flag)), unique=True).map(tuple)


class VotePropertyTests(unittest.TestCase):
    """Invariants of the vote for any readings and span."""

    @given(st.lists(_READING, max_size=30), _SPAN, _SPAN)
    def test_fuzz_vote(self, rs: list[ClockReading], start: float, end: float) -> None:
        v = cs_vote.vote(rs, start, end)
        days = [r.day for r in rs if r.day is not None and start <= r.t < end]
        self.assertEqual(v.voters, len(days))
        if days:
            self.assertGreater(v.share, 0.0)
            self.assertLessEqual(v.share, 1.0)
            self.assertIn(v.day, days)
            self.assertEqual(v.winners, sum(day == v.day for day in days))
        else:
            self.assertEqual(v, DateVote(None, None, 0.0, 0, 0, ""))


class PlacePropertyTests(unittest.TestCase):
    """Invariants of the place for any slug, index, vote, and flags."""

    @given(_SLUG, _INDEX, _DAYS, st.none() | st.just("07:05"), _FLAGS)
    def test_fuzz_place(
        self,
        slug: str,
        index: int,
        day: date,
        hhmm: str | None,
        raised: tuple[Flag, ...],
    ) -> None:
        p = cs_vote.place(
            source(slug, index), DateVote(day, hhmm, 1.0, 3, 3, ""), raised
        )
        parts = p.relpath.parts
        self.assertEqual(p.flags, raised)
        self.assertTrue(parts[-1].endswith(cs_cut.clip_name(slug, index)))
        if raised:
            self.assertEqual(parts[:-1], ("undated",))
        else:
            self.assertEqual(parts[:-1], ("by_year", f"{day.year:04d}"))
            self.assertTrue(parts[-1].startswith(day.isoformat()))

    @given(_SLUG, _INDEX, _SLUG, _INDEX)
    def test_distinct_clips_get_distinct_names(
        self, slug_a: str, index_a: int, slug_b: str, index_b: int
    ) -> None:
        same = (slug_a, index_a) == (slug_b, index_b)
        v = DateVote(D, "07:05", 1.0, 3, 3, "")
        for raised in ((), (Flag.RESET_CLOCK,)):
            a = cs_vote.place(source(slug_a, index_a), v, raised)
            b = cs_vote.place(source(slug_b, index_b), v, raised)
            self.assertEqual(a.relpath == b.relpath, same)


if __name__ == "__main__":
    unittest.main()
