"""Junk evidence the owner's tapes show is picture, not a boundary: two rules.

Stamped snow: the strong-noise snow rule fires on panning or zooming picture whose noise sits just
over its line, and such a run is long enough to be a gap. A real gap's snow or blue field
carries no camcorder stamp, so no stamp reading parses inside one, while in most of those
false gaps the stamp's date still parses, often with no clock beside it. So a snow run in
which at least `min_readings` readings parse a date (`ClockReading.day`, with or without a
clock) is rejected, unless the stable stamp changes across it: a run two recordings meet
at stays a gap whatever is read on it, since rejected it would join them. Blue and black
runs are left alone: a blue field carries no picture, and a black one is the fade rule's
(`cs_decide`).

Glitch-only cuts: a junk run under the gap length proposes its midpoint as a cut candidate
(a glitch). On those tapes every real cut had a detector's candidate within a second, while
17 of 46 false cuts came from glitches alone. So a coalesced group of candidates made only
of glitches is dropped when no detector cut candidate lies within `radius` seconds of any
of them. Groups are judged after coalescing, so a dropped glitch never splits a chain it
bridged.

Pure: no IO. Either rule is off at 0 or less: `min_readings` rejects no run, `radius` keeps
every glitch.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Protocol, TypeVar

import cs_days
import cs_ticks
from cs_days import DayConfig
from cs_ticks import ClockConfig
from cs_types import ClockReading, CutCandidate

#: The one run kind the stamped-snow rule judges.
SNOW_KIND = "snow"
#: The source a glitch's cut candidate carries; any other is a detector's.
GLITCH_SOURCE = "glitch"
# Decimal places the radius test rounds to, as `cs_decide` rounds every computed time.
_TIME_DECIMALS = cs_days.TIME_DECIMALS


class RunLike(Protocol):
    """A junk run: `cs_decide.Run`, read through its edges and kind."""

    @property
    def start(self) -> float:
        """The run's first sample time."""

    @property
    def end(self) -> float:
        """One step past the run's last sample."""

    @property
    def kind(self) -> str:
        """The run's most common field kind."""


R = TypeVar("R", bound=RunLike)
Span = tuple[float, float]


class PruneConfig(ClockConfig, DayConfig, Protocol):
    """The `DecideConfig` fields the stamped-snow veto reads: the clock and day rules'."""


def _dated(reading: ClockReading) -> bool:
    """True when a reading parsed a date; a full stamp always has one."""
    return reading.day is not None or reading.stamp is not None


def _stamps_in(run: RunLike, clock: Sequence[ClockReading]) -> int:
    """How many readings in [start, end) of `run` parsed a date."""
    return sum(1 for r in clock if _dated(r) and run.start <= r.t < run.end)


def stamped_snow(
    gaps: Sequence[R], clock: Sequence[ClockReading], min_readings: int
) -> list[tuple[R, int]]:
    """Each snow gap with at least `min_readings` dated readings in it, and its count.

    A `min_readings` of 0 or less turns the rule off, so it returns nothing.
    """
    if min_readings <= 0:
        return []
    counted = ((g, _stamps_in(g, clock)) for g in gaps if g.kind == SNOW_KIND)
    return [(g, n) for g, n in counted if n >= min_readings]


def stamped_reason(run: RunLike, count: int) -> str:
    """The reason a stamp-read snow run is listed under in `rejected`."""
    noun = "reading" if count == 1 else "readings"
    length = run.end - run.start
    return (
        f"{run.kind} gap of {length:.1f} s with {count} stamp {noun}: picture, not snow"
    )


def stamp_changes(
    stable: Sequence[ClockReading], days: Sequence[ClockReading], cfg: PruneConfig
) -> list[Span]:
    """Each stable clock jump's and marked day change's reading interval, in tape seconds.

    These are the changes a `clock` or `date` mark shows, so the ones a taken run must
    never hide. A +1 day midnight rollover (no clock time, or 22:00 to 03:00) is not
    listed as a date change.
    """
    jumps = [
        (a.t, b.t)
        for a, b in pairwise(stable)
        if cs_ticks.is_jump(cs_ticks.clock_delta(a, b), cfg)
    ]
    return jumps + [(a.t, b.t) for (a, b), _ in cs_days.day_changes(days)]


def changes_across(
    run: RunLike,
    stable: Sequence[ClockReading],
    changes: Sequence[Span],
    cfg: PruneConfig,
) -> bool:
    """True when the stamp changes across `run`, so it must stay a gap.

    Either a stable clock jump lies within `clock_window_s` of the run, as a cut would be
    judged over it, or a change's reading interval touches the run, ends included: the
    readings either side of one can lie far apart, past any window.
    """
    if cs_ticks.judge_span(run.start, run.end, stable, cfg).jump is not None:
        return True
    return any(lo <= run.end and hi >= run.start for lo, hi in changes)


def _supported(
    group: Sequence[CutCandidate], cuts: Sequence[CutCandidate], radius: float
) -> bool:
    """True when a detector's candidate is in the group or within `radius` of a member.

    Inclusive, on the rounded distance.
    """
    if any(c.source != GLITCH_SOURCE for c in group):
        return True
    return any(
        round(abs(g.t - c.t), _TIME_DECIMALS) <= radius for g in group for c in cuts
    )


def split_unsupported(
    groups: Sequence[Sequence[CutCandidate]],
    cuts: Sequence[CutCandidate],
    radius: float,
) -> tuple[list[Sequence[CutCandidate]], list[Sequence[CutCandidate]]]:
    """Split coalesced candidate groups into those the glitch rule keeps and drops.

    A `radius` of 0 or less keeps every group.
    """
    if radius <= 0:
        return list(groups), []
    kept: list[Sequence[CutCandidate]] = []
    dropped: list[Sequence[CutCandidate]] = []
    for group in groups:
        (kept if _supported(group, cuts, radius) else dropped).append(group)
    return kept, dropped


def glitch_reason(radius: float) -> str:
    """The reason a group of glitches dropped for want of a detector cut is listed under."""
    return f"glitch, no detector cut within {radius:g} s"
