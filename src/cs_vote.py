"""A clip's date by vote of the stamp readings inside its span, its flags, and its place.

Pure functions, so every rule is pinned by a test without a tape: `vote` counts the
dated readings inside a clip's span, `flags_for` judges one clip's vote against its
tape's others, and `place` names the clip's copy inside the run folder. A flag is
reported, never fixed: it only sends the copy to the undated folder.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import PurePosixPath

import cs_cut
from cs_categorize_types import ClipSource, DateVote, Flag, Placement
from cs_types import ClockReading

#: Fewer dated readings than this inside a clip make its date a guess.
MIN_VOTERS = 3
#: A voted year before this one is taken for a misread or a reset clock, not a date.
EARLIEST_YEAR = 1980
#: The folders the copies go in, dated by year or not.
BY_YEAR, UNDATED = "by_year", "undated"
#: A camcorder's clock reset to its factory date shows January 1.
_RESET_MONTH_DAY = (1, 1)
#: The vote of a clip whose span holds no dated reading.
_NO_VOTE = DateVote(None, None, 0.0, 0, 0, "")


# fuzz-target
def vote(readings: Sequence[ClockReading], start: float, end: float) -> DateVote:
    """The most common day among the dated readings with `start <= t < end`.

    A tie goes to the earliest day. The time and text come from the earliest voter for
    that day whose stamp read a time; with none, the text is the earliest voter's.
    """
    voters = [r for r in readings if r.day is not None and start <= r.t < end]
    if not voters:
        return _NO_VOTE
    counts = Counter(r.day for r in voters)
    day = min(counts, key=lambda d: (-counts[d], d))
    on_day = sorted((r for r in voters if r.day == day), key=lambda r: r.t)
    timed = [r for r in on_day if r.stamp is not None]
    first = timed[0] if timed else on_day[0]
    hhmm = f"{first.stamp:%H:%M}" if first.stamp is not None else None
    winners = counts[day]
    return DateVote(day, hhmm, winners / len(voters), len(voters), winners, first.text)


def flags_for(
    votes: Sequence[DateVote], i: int, *, min_confidence: float, this_year: int
) -> tuple[Flag, ...]:
    """The flags of `votes[i]`, where `votes` is one tape's, in tape order.

    A clip with no voters is flagged no-stamp and nothing else. Otherwise each rule is
    checked in the order the flags are reported.
    """
    v = votes[i]
    if v.day is None:
        return (Flag.NO_STAMP,)
    raised: list[Flag] = []
    if v.share < min_confidence or v.voters < MIN_VOTERS:
        raised.append(Flag.LOW_CONFIDENCE)
    if not EARLIEST_YEAR <= v.day.year <= this_year:
        raised.append(Flag.IMPLAUSIBLE)
    if (v.day.month, v.day.day) == _RESET_MONTH_DAY:
        raised.append(Flag.RESET_CLOCK)
    if _earlier_than_both_sides(votes, i, v.day):
        raised.append(Flag.OUT_OF_ORDER)
    return tuple(raised)


def _earlier_than_both_sides(votes: Sequence[DateVote], i: int, day: date) -> bool:
    """True when the nearest dated clips before and after `i` both exist and are later."""
    before = next((v.day for v in reversed(votes[:i]) if v.day is not None), None)
    after = next((v.day for v in votes[i + 1 :] if v.day is not None), None)
    return before is not None and after is not None and before > day and after > day


# fuzz-target
def place(source: ClipSource, vote: DateVote, flags: tuple[Flag, ...]) -> Placement:
    """Where the copy of `source` goes: under its year and day, or undated when flagged.

    The name keeps the cut's `<slug>_clipNN.mp4`, so a copy is traced to its clip; a
    dated one is prefixed with the day and, when read, the time without its colon.
    ValueError for an undated vote with no flag, which `flags_for` never yields.
    """
    name = cs_cut.clip_name(source.tape_slug, source.index)
    if flags:
        return Placement(PurePosixPath(UNDATED, name), flags)
    if vote.day is None:
        raise ValueError("a clip with no voted day must carry the no-stamp flag")
    stem = vote.day.isoformat()
    if vote.hhmm is not None:
        stem += "_" + vote.hhmm.replace(":", "")
    year = f"{vote.day.year:04d}"
    return Placement(PurePosixPath(BY_YEAR, year, f"{stem}_{name}"), flags)
