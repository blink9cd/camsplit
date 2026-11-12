"""The clock's part in the boundary rules: trusted readings, and spans that break the clock.

Pure: no IO, no clock, no randomness. A reading counts here only when its stamp parsed with
a clock (`ClockReading.stamp`); a date-only stamp gives no stable reading, so on such a tape
every verdict is unreadable and the day rules in `cs_days` judge instead. `cs_decide` calls
these; they read its config through `ClockConfig`, so this module need not import it back.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Protocol

from cs_types import ClockReading

STAMP_FORMAT = "%H:%M:%S"

Pair = tuple[ClockReading, ClockReading]
# A (start, end) span in tape seconds known to show no stamp, which readings chain across.
Bridge = tuple[float, float]


class ClockConfig(Protocol):
    """The `DecideConfig` fields the clock rules read."""

    @property
    def jump_forward_s(self) -> float:
        """A forward jump past this marks a new recording."""

    @property
    def jump_backward_s(self) -> float:
        """A backward jump past this marks a new recording."""

    @property
    def clock_window_s(self) -> float:
        """Seconds either side of a span whose readings judge it."""

    @property
    def stable_tolerance_s(self) -> float:
        """How far two readings may drift and still tick on together."""

    @property
    def min_stable_span_s(self) -> float:
        """A stable run shorter than this may be an island misread."""


@dataclass(frozen=True)
class Verdict:
    """What the stable readings around a span say: the jump it holds, and which sides read.

    `jump` is the jumping pair nearest the span, if any. With no jump, the clock runs on
    through the span only when a reading lies on both sides of it (`continuous`).
    """

    jump: Pair | None
    before: bool
    after: bool

    @property
    def continuous(self) -> bool:
        """True when no jump lies in the window and both sides have a reading."""
        return self.jump is None and self.before and self.after


def _stamp(reading: ClockReading) -> datetime:
    """A reading's parsed stamp; refuses an unparsed one."""
    if reading.stamp is None:
        raise ValueError(f"clock reading at {reading.t} s has no parsed stamp")
    return reading.stamp


def clock_delta(before: ClockReading, after: ClockReading) -> float:
    """Stamp difference minus tape-time difference: 0 ticking, + forward jump, - backward."""
    return (_stamp(after) - _stamp(before)).total_seconds() - (after.t - before.t)


def _reading_spacing(ordered: Sequence[ClockReading]) -> float:
    """The readings' own step: the smallest positive gap between two in time order."""
    return min((b.t - a.t for a, b in pairwise(ordered) if b.t > a.t), default=0.0)


def stable_readings(
    clock: Sequence[ClockReading],
    cfg: ClockConfig,
    bridges: Sequence[Bridge] = (),
) -> list[ClockReading]:
    """Keep each stamped reading that continues into, or is continued by, its stamped neighbor.

    Neighbors are compared only when they are within the tolerance plus the readings' own
    spacing of each other, so a long unreadable stretch never vouches for either side. A
    bridge, a span known to show no stamp (a short black run), between two neighbors
    widens their window by its own length: the dark frames are not an unread stretch.
    """
    ordered = sorted(clock, key=lambda r: r.t)
    spacing = _reading_spacing(ordered)
    stamped = [r for r in ordered if r.stamp is not None]
    runs = _stable_runs(stamped, cfg.stable_tolerance_s + spacing, cfg, bridges)
    return [r for run in _drop_islands(runs, spacing, cfg) for r in run]


def _bridged(a: ClockReading, b: ClockReading, bridges: Sequence[Bridge]) -> float:
    """The total length of the bridges lying wholly between two readings."""
    return sum(end - start for start, end in bridges if a.t <= start and end <= b.t)


def _stable_runs(
    stamped: Sequence[ClockReading],
    window: float,
    cfg: ClockConfig,
    bridges: Sequence[Bridge],
) -> list[list[ClockReading]]:
    """Chains of stamped readings, each continuing the one before within `window` seconds."""
    runs: list[list[ClockReading]] = []
    for a, b in pairwise(stamped):
        reach = window + _bridged(a, b, bridges)
        if b.t - a.t > reach or abs(clock_delta(a, b)) > cfg.stable_tolerance_s:
            continue
        if runs and runs[-1][-1] is a:
            runs[-1].append(b)
        else:
            runs.append([a, b])
    return runs


def _drop_islands(
    runs: Sequence[list[ClockReading]], spacing: float, cfg: ClockConfig
) -> list[list[ClockReading]]:
    """Drop each short run whose neighbors agree with each other: it is a misread.

    A short run between two neighbors that disagree is a real short recording, and one
    at either end of the tape has nothing to be judged against, so both are kept.
    """
    kept: list[list[ClockReading]] = []
    for i, run in enumerate(runs):
        short = run[-1].t - run[0].t < cfg.min_stable_span_s
        inside = 0 < i < len(runs) - 1
        if short and inside and _agree(runs[i - 1][-1], runs[i + 1][0], spacing, cfg):
            continue
        kept.append(run)
    return kept


def _agree(
    before: ClockReading, after: ClockReading, spacing: float, cfg: ClockConfig
) -> bool:
    """True when two readings tick on from each other, within tolerance plus spacing."""
    return abs(clock_delta(before, after)) <= cfg.stable_tolerance_s + spacing


def is_jump(delta: float, cfg: ClockConfig) -> bool:
    """True for a forward jump past the forward threshold or a backward one past its own."""
    return delta > cfg.jump_forward_s or delta < -cfg.jump_backward_s


def ticks_back(first: Pair, second: Pair, cfg: ClockConfig) -> bool:
    """True when the reading after the jump `second` ticks on from the one before `first`."""
    return not is_jump(clock_delta(first[0], second[1]), cfg)


def span_text(before: ClockReading, after: ClockReading) -> str:
    """`HH:MM:SS to HH:MM:SS` for two readings' stamps."""
    return f"{_stamp(before).strftime(STAMP_FORMAT)} to {_stamp(after).strftime(STAMP_FORMAT)}"


def _distance(lo: float, hi: float, pair: Pair) -> float:
    """Seconds between the span [lo, hi] and the closed interval of a pair (0 on overlap)."""
    return max(pair[0].t - hi, 0.0, lo - pair[1].t)


def judge_span(
    lo: float, hi: float, readings: Sequence[ClockReading], cfg: ClockConfig
) -> Verdict:
    """The stable readings' verdict on the span [lo, hi]: a cut is the span [t, t].

    A jump anywhere from `clock_window_s` before the span to as far after it is the span's
    own, because a detector's frame can land either side of the first reading that shows
    the new stamp; the nearest such jump wins.
    """
    ordered = sorted(readings, key=lambda r: r.t)
    window = cfg.clock_window_s
    jumps = [
        (a, b)
        for a, b in pairwise(ordered)
        if a.t >= lo - window and b.t <= hi + window and is_jump(clock_delta(a, b), cfg)
    ]
    return Verdict(
        jump=min(jumps, key=lambda p: _distance(lo, hi, p), default=None),
        before=any(lo - window <= r.t < lo for r in ordered),
        after=any(hi < r.t <= hi + window for r in ordered),
    )
