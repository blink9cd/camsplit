"""The stamp marks: a medium `clock` or `date` boundary for each stamp change nothing else explains.

Pure: no IO, no clock, no randomness. `cs_decide` calls `stamp_marks` once its gaps and cuts
are judged. A clock jump no cut claimed, then a day change no clock pair or other taken span
explains, each gets a mark midway between its two readings; a pair of changes whose stamp
changes back within the revert window, with no accepted gap or cut (nor, for a date pair,
a kept clock mark) between, is dropped as a misread instead (`cs_revert`), and then a clock
jump left that one misread glyph explains is dropped too (`cs_misread`).
The config is read through `MarksConfig`, so this module need not import `cs_decide` back.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from functools import partial
from itertools import pairwise
from typing import Protocol

import cs_days
import cs_misread
import cs_revert
import cs_ticks
from cs_ticks import ClockConfig, Pair, clock_delta
from cs_types import Boundary, BoundaryKind, ClockReading, Rejected

Span = tuple[float, float]
Readings = Sequence[ClockReading]
#: Each mark with its pair's reading interval.
Marks = list[tuple[Boundary, Span]]


class MarksConfig(ClockConfig, Protocol):
    """The `DecideConfig` fields the stamp marks read: the clock and misread rules'."""

    @property
    def revert_window_s(self) -> float:
        """A stamp changing back within this many seconds is a misread; 0 is off."""

    @property
    def misread_digits(self) -> int:
        """A clock jump off by 1 to this many non-seconds digits is a misread; 0 is off."""


def _clock_jumps(
    stable: Readings, claimed: Sequence[Pair], cfg: ClockConfig
) -> Iterable[tuple[Pair, str]]:
    """Each jump between consecutive stable readings that no cut claimed, and its reason."""
    return (
        ((a, b), f"clock jump {cs_ticks.span_text(a, b)}")
        for a, b in pairwise(stable)
        if (a, b) not in claimed and cs_ticks.is_jump(clock_delta(a, b), cfg)
    )


def _midway(
    changes: Iterable[tuple[Pair, str]], kind: BoundaryKind, taken: Sequence[Span]
) -> Marks:
    """A medium boundary of `kind` midway through each change no taken span explains.

    Each comes back with its pair's reading interval: the date pass takes that whole
    interval, so one recording change seen by both clock and date gives one boundary.
    """
    found: Marks = []
    for (a, b), reason in changes:
        # Explained when any taken span touches the closed interval between the pair.
        if not any(start <= b.t and end >= a.t for start, end in taken):
            mid = round((a.t + b.t) / 2, cs_days.TIME_DECIMALS)
            found.append((Boundary(mid, mid, kind, "medium", reason), (a.t, b.t)))
    return found


def stamp_marks(
    stable: tuple[Readings, Readings],
    claimed: Sequence[Pair],
    taken: list[Span],
    accepted: Sequence[Boundary],
    cfg: MarksConfig,
) -> tuple[Marks, Marks, list[Rejected]]:
    """The clock marks, the date marks, and those dropped as misread or reverted.

    `stable` is the stable clock readings and the stable days. `taken` gains every clock
    pair's interval, a misread or reverted one's too: a misread clock still explains its
    day change. The `accepted` gaps and cuts, and each clock mark
    kept, block a revert across them; a jump a cut claimed needs no blocker of its own,
    since its cut's boundary covers it, and a jump dropped as misread is no blocker.
    """
    blockers = [(b.start, b.end) for b in accepted]
    split = partial(cs_revert.split_reverts, window=cfg.revert_window_s)
    ticks_back = partial(cs_ticks.ticks_back, cfg=cfg)
    # The revert split judges the clock jumps first and the misread filter only the ones
    # it kept: a misread that changes back is a reverted pair, rejected for its revert, not
    # as a misread.
    unclaimed = _clock_jumps(stable[0], claimed, cfg)
    jumps, back = split(unclaimed, ticks_back, blockers)
    jumps, misread = cs_misread.split_misreads(jumps, cfg.misread_digits)
    clocks = _midway(jumps, "clock", taken)
    dropped = _midway(back, "clock", taken)
    glyphs = _midway(misread, "clock", taken)
    taken += [s for _, s in clocks + dropped + glyphs]
    blockers += [s for _, s in clocks]
    steps, days_back = split(
        cs_days.day_steps(stable[1]), cs_days.day_returns, blockers
    )
    dates = _midway(cs_days.marked(steps), "date", taken)
    dropped += _midway(cs_days.marked(days_back), "date", taken)
    reason = partial(cs_revert.reverted_reason, window=cfg.revert_window_s)
    rejected = [Rejected(b.start, reason(b.reason)) for b, _ in dropped]
    return clocks, dates, rejected + [Rejected(b.start, b.reason) for b, _ in glyphs]
