"""A clip's date by vote of the stamp readings inside its span, its flags, and its place.

Pure functions, so every rule is pinned by a test without a tape: `vote` counts the
dated readings inside a clip's span, `flags_for` judges one clip's vote against its
tape's others, and `place` names the clip's copy inside the run folder. A flag is
reported, never fixed: it only sends the copy to the undated folder.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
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
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_MINUTE = 60
#: Minimum timed readings on the winning day before outlier-time filtering applies.
_MIN_OUTLIER_TIMED = 3
#: Maximum plausible drift (seconds) between two clock readings' gap and their tape-time gap.
_MAX_CLOCK_DRIFT_S = 600.0


def _time_seconds(stamp: datetime) -> int:
    """Seconds since midnight of a reading's clock time."""
    return (
        stamp.hour * _SECONDS_PER_HOUR
        + stamp.minute * _SECONDS_PER_MINUTE
        + stamp.second
    )


def _pick_timed(
    timed: Sequence[tuple[ClockReading, datetime]],
) -> tuple[ClockReading, datetime]:
    """Earliest timed reading on the winning day, skipping isolated clock-jump outliers.

    With at least `_MIN_OUTLIER_TIMED` timed readings, returns the earliest reading whose
    clock agrees within `_MAX_CLOCK_DRIFT_S` of elapsed tape time with at least one other
    timed reading on that day; falls back to `timed[0]` if none pair up.
    """
    if len(timed) < _MIN_OUTLIER_TIMED:
        return timed[0]
    secs = [_time_seconds(stamp) for _, stamp in timed]
    for i, (a, stamp_a) in enumerate(timed):
        for j, (b, _) in enumerate(timed):
            if i != j and abs((secs[j] - secs[i]) - (b.t - a.t)) <= _MAX_CLOCK_DRIFT_S:
                return a, stamp_a
    return timed[0]


# fuzz-target
def vote(
    readings: Sequence[ClockReading],
    start: float,
    end: float,
    *,
    this_year: int | None = None,
) -> DateVote:
    """The most common day among the dated readings with `start <= t < end`.

    A tie goes to the earliest day. The time and text come from the earliest timed voter
    for that day (skipping isolated >10-minute clock-jump outliers when at least three
    timed voters exist); with none, the text is the earliest voter's. When `this_year` is
    given, readings outside `EARLIEST_YEAR..this_year` are excluded whenever at least one
    plausible reading exists in the span; if all readings are implausible, all of them
    vote so `IMPLAUSIBLE` still fires.
    """
    voters = [(r, r.day) for r in readings if r.day is not None and start <= r.t < end]
    if not voters:
        return _NO_VOTE
    if this_year is not None:
        plausible = [
            pair for pair in voters if EARLIEST_YEAR <= pair[1].year <= this_year
        ]
        if plausible:
            voters = plausible
    counts = Counter(d for _, d in voters)
    day = min(counts, key=lambda d: (-counts[d], d))
    on_day = sorted((r for r, d in voters if d == day), key=lambda r: r.t)
    timed = [(r, r.stamp) for r in on_day if r.stamp is not None]
    if timed:
        first, stamp = _pick_timed(timed)
        hhmm: str | None = f"{stamp:%H:%M}"
    else:
        first, hhmm = on_day[0], None
    winners = counts[day]
    return DateVote(day, hhmm, winners / len(voters), len(voters), winners, first.text)


def flags_for(
    votes: Sequence[DateVote], i: int, *, min_confidence: float, this_year: int
) -> tuple[Flag, ...]:
    """The flags of `votes[i]`, where `votes` is one tape's, in tape order.

    A verified override carries no flags when dated, or `NO_STAMP` when undated. A clip
    with no voters is flagged no-stamp and nothing else. Otherwise each rule is checked
    in the order the flags are reported.
    """
    v = votes[i]
    if v.override:
        return (Flag.NO_STAMP,) if v.day is None else ()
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
    """True when the nearest non-override dated clips before and after `i` are both later."""
    before = next(
        (v.day for v in reversed(votes[:i]) if v.day is not None and not v.override),
        None,
    )
    after = next(
        (v.day for v in votes[i + 1 :] if v.day is not None and not v.override),
        None,
    )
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
