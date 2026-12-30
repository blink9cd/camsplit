"""The date stamp's part in the boundary rules: which days to trust, and what a change in one means.

Pure except for `filter_plausible_years` reading `date.today().year` when `max_year == 0`;
no IO or randomness. A day is a `ClockReading.day`, set whether or not a
clock parsed with it, so a camera that shows only the date still gives the rules a day.
`cs_decide` calls these; they read its config through `DayConfig`, so this module need
not import it back.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from typing import Protocol

from cs_types import Boundary, ClockReading

# Decimal places kept on every computed time: finer than any sampler's step, coarse enough
# to erase float noise such as 9.9 + 0.1 landing a hair off 10.0. `cs_decide` shares it.
TIME_DECIMALS = 6
REASON_DATE_ONLY = "cut, date-only stamp"
# Exactly one day on is a recording running past midnight, not a new recording.
MIDNIGHT_STEP = timedelta(days=1)
# Clock-time window consistent with a recording running past midnight.
MIDNIGHT_BEFORE_MIN = time(22, 0)
MIDNIGHT_AFTER_MAX = time(3, 0)
# The fewest parsed days a vote needs: one reading alone cannot outvote a misread.
MIN_VOTERS = 2
# Two consecutive stable days, and one such pair with a date boundary's reason.
DayPair = tuple[ClockReading, ClockReading]
DayChange = tuple[DayPair, str]


class DayConfig(Protocol):
    """The two `DecideConfig` fields the day rules read."""

    @property
    def day_vote_s(self) -> float:
        """Seconds either side of a reading whose parsed days vote on it."""

    @property
    def clock_window_s(self) -> float:
        """Seconds either side of a cut whose days are compared."""


def _day(reading: ClockReading) -> date:
    """A reading's parsed day; refuses a reading with none."""
    if reading.day is None:
        raise ValueError(f"clock reading at {reading.t} s has no parsed day")
    return reading.day


def filter_plausible_years(
    readings: Sequence[ClockReading], min_year: int, max_year: int
) -> tuple[ClockReading, ...]:
    """Drop readings whose parsed year falls outside `[min_year, max_year]`.

    `min_year <= 0` disables the lower bound; `max_year == 0` uses the current year
    and `max_year < 0` disables the upper bound. Unparsed readings pass through.
    """
    ceiling = date.today().year if max_year == 0 else max_year
    kept: list[ClockReading] = []
    for reading in readings:
        parsed = reading.stamp.date() if reading.stamp is not None else reading.day
        if parsed is None:
            kept.append(reading)
            continue
        if min_year > 0 and parsed.year < min_year:
            continue
        if ceiling > 0 and parsed.year > ceiling:
            continue
        kept.append(reading)
    return tuple(kept)


# fuzz-target
def stable_days(readings: Sequence[ClockReading], cfg: DayConfig) -> list[ClockReading]:
    """Keep each reading whose day is the strict majority of the parsed days near it.

    The voters are every reading with a parsed day within `day_vote_s` of it, itself
    included; at least `MIN_VOTERS` must vote, so a lone reading is never stable. The
    window's bounds are rounded like every computed time, so a voter exactly `day_vote_s`
    away on the sampler's grid is inside it.
    """
    parsed = sorted((r for r in readings if r.day is not None), key=lambda r: r.t)
    times = [r.t for r in parsed]
    kept: list[ClockReading] = []
    for r in parsed:
        lo = bisect_left(times, round(r.t - cfg.day_vote_s, TIME_DECIMALS))
        hi = bisect_right(times, round(r.t + cfg.day_vote_s, TIME_DECIMALS))
        votes = Counter(_day(o) for o in parsed[lo:hi])
        voters = hi - lo
        if voters >= MIN_VOTERS and 2 * votes[_day(r)] > voters:
            kept.append(r)
    return kept


def judge_day(
    t: float, days: Sequence[ClockReading], cfg: DayConfig, clock_seen: bool = False
) -> Boundary | None:
    """A cut the clock gave no verdict on, judged by the stable days within its clock window.

    A different day on each side confirms it (`cut+date`, high). Otherwise a day never
    decides it: with no clock reading on either side (`clock_seen` false) the same day, or
    a day on one side only, leaves it a medium date-only cut. None when the caller's
    own unreadable verdict stands: a clock was read on one side, or no stable day is near.
    """
    before = [r for r in days if t - cfg.clock_window_s <= r.t < t]
    after = [r for r in days if t < r.t <= t + cfg.clock_window_s]
    if before and after and _day(before[-1]) != _day(after[0]):
        reason = f"cut and date change {_change_text(before[-1], after[0])}"
        return Boundary(t, t, "cut+date", "high", reason)
    if clock_seen or not (before or after):
        return None
    return Boundary(t, t, "cut", "medium", REASON_DATE_ONLY)


def _change_text(before: ClockReading, after: ClockReading) -> str:
    """`YYYY-MM-DD to YYYY-MM-DD` for two readings' days."""
    return f"{_day(before).isoformat()} to {_day(after).isoformat()}"


def day_steps(days: Sequence[ClockReading]) -> Iterator[DayChange]:
    """Each pair of consecutive stable days that differ at all, with a date boundary's reason."""
    for a, b in pairwise(days):
        if _day(a) != _day(b):
            yield (a, b), f"date change {_change_text(a, b)}"


def _is_midnight_rollover(before: ClockReading, after: ClockReading) -> bool:
    """True when `before -> after` is a +1 day step consistent with running past midnight.

    When clock times are absent on either side, +1 day is treated as a possible midnight
    rollover. When both sides carry clock times, only `before >= 22:00` and `after <= 03:00`
    is suppressed as midnight.
    """
    if _day(after) - _day(before) != MIDNIGHT_STEP:
        return False
    if before.stamp is None or after.stamp is None:
        return True
    return (
        before.stamp.time() >= MIDNIGHT_BEFORE_MIN
        and after.stamp.time() <= MIDNIGHT_AFTER_MAX
    )


def marked(steps: Iterable[DayChange]) -> Iterator[DayChange]:
    """The steps a date boundary may mark: all but a +1 day midnight rollover."""
    return (s for s in steps if not _is_midnight_rollover(*s[0]))


def day_changes(days: Sequence[ClockReading]) -> Iterator[DayChange]:
    """Each pair of consecutive stable days that differ, excluding +1 day midnight rollovers.

    A +1 day step is treated as a midnight rollover (not a boundary) when either reading
    has no clock time or the times fall in the 22:00-03:00 rollover window.

    Yields the pair and the reason a `date` boundary between them would carry.
    """
    return marked(day_steps(days))


def day_returns(first: DayPair, second: DayPair) -> bool:
    """True when the day after the step `second` is the day before the step `first`."""
    return _day(second[1]) == _day(first[0])


def first_stamp(
    stable: Sequence[ClockReading],
    days: Sequence[ClockReading],
    start: float,
    end: float,
) -> date | None:
    """The first stable stamp inside [start, end), else the first stable day there, if any.

    A stamp is a `datetime`, a day alone a `date`, so the plan can tell the two apart.
    """
    stamp: datetime | None = next((r.stamp for r in stable if start <= r.t < end), None)
    if stamp is not None:
        return stamp
    return next((_day(r) for r in days if start <= r.t < end), None)
