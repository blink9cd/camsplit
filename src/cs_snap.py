"""Place a `date` boundary on the strongest change between its readings: the date snap.

A day change is only known to lie between the last stable reading of the old day and the
first of the new, so `cs_decide` marks it midway. The real change is usually a cut, one
too soft to pass the cut rule (a blended frame), and the midpoint can sit seconds off it.
So when the cut detector's per-frame scores are at hand, the mark moves to the frame
whose change is strongest strictly between the readings, if that change reaches a floor.

A frame's strength is its change as a share of the threshold the cut rule would hold it
to: its single-frame ratio over the single threshold, or, for an unguarded pair it is the
larger half of, the pair's ratio over the pair threshold, whichever is more. The ratios,
the flash guard and the attribution are `cs_pair_rule`'s own, so a strength of 1 is a
frame the cut rule itself would flag (before min_scene_len). Pure: no IO.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterator, Sequence

import cs_pair_rule
from cs_pair_rule import WINDOW, PairRule
from cs_types import Boundary, FrameScores

Span = tuple[float, float]
#: Appended to a date boundary's reason when it was snapped to a frame.
SNAPPED_REASON = ", at the strongest change"
#: Fallback strength floor for a frame whose picture hold clearly breaks.
LOW_HOLD_SNAP_FLOOR = 0.62
#: Picture hold below which a softer change (down to LOW_HOLD_SNAP_FLOOR) may take a snap.
LOW_HOLD_SNAP_MAX = 0.5


def _check(frames: FrameScores) -> None:
    """Refuse frame scores whose three lists differ in length."""
    lengths = {len(frames.scores), len(frames.skips), len(frames.seconds)}
    if len(lengths) > 1:
        raise ValueError(f"frame score lists of lengths {sorted(lengths)}; need one")


def _singles(
    scores: Sequence[float], rule: PairRule, lo: int, hi: int
) -> Iterator[tuple[int, float]]:
    """Each frame in [lo, hi) the single-frame rule can score, with its strength."""
    for t in range(max(lo, WINDOW), min(hi, len(scores) - WINDOW)):
        if scores[t] >= rule.min_content:
            ratio = cs_pair_rule.adaptive_ratio(scores, t, rule.min_content)
            yield t, ratio / rule.single_threshold


def _pairs(
    frames: FrameScores, rule: PairRule, lo: int, hi: int
) -> Iterator[tuple[int, float]]:
    """Each unguarded pair's strength, at its larger half, for the halves in [lo, hi)."""
    scores = frames.scores
    # A pair at p lands on p or p + 1, so the pair before lo may still land on lo.
    for p in range(max(lo - 1, WINDOW), min(hi, len(scores) - WINDOW - 1)):
        if scores[p] + scores[p + 1] < rule.min_content:
            continue
        if cs_pair_rule.is_flash(scores, frames.skips, p):
            continue
        t = cs_pair_rule.larger_half(scores, p)
        if lo <= t < hi:
            ratio = cs_pair_rule.pair_ratio(scores, p, rule.min_content)
            yield t, ratio / rule.pair_threshold


def frame_strengths(
    frames: FrameScores, rule: PairRule, lo: int, hi: int
) -> dict[int, float]:
    """The strength of each frame index in [lo, hi) that either rule scores.

    Raises ValueError when the frame score lists differ in length.
    """
    _check(frames)
    strength: dict[int, float] = {}
    for t, value in (
        *_singles(frames.scores, rule, lo, hi),
        *_pairs(frames, rule, lo, hi),
    ):
        # A NaN ratio (an unknown score nearby) says nothing, so it never wipes a number.
        if not math.isnan(value):
            strength[t] = max(value, strength.get(t, value))
    return strength


def _near(seconds: Sequence[float], t: int, taken: Sequence[Span], frames: int) -> bool:
    """Whether a taken span lies under `frames` frames of frame t, as min_scene_len spaces cuts."""
    reach = max(frames - 1, 0)
    lo, hi = seconds[max(t - reach, 0)], seconds[min(t + reach, len(seconds) - 1)]
    return any(start <= hi and end >= lo for start, end in taken)


def _qualifies_strength(
    frames: FrameScores, t: int, value: float, floor: float
) -> bool:
    """True when frame `t` reaches `floor`, or `LOW_HOLD_SNAP_FLOOR` on a hold break."""
    if value >= floor:
        return True
    if frames.hold is None or value < LOW_HOLD_SNAP_FLOOR:
        return False
    hold_val = frames.hold[t]
    return math.isfinite(hold_val) and hold_val < LOW_HOLD_SNAP_MAX


def snap_time(
    frames: FrameScores,
    rule: PairRule,
    span: Span,
    taken: Sequence[Span],
    floor: float,
    flashes: Collection[int] = frozenset(),
) -> float | None:
    """The time of the strongest frame strictly inside `span`, or None when none qualifies.

    A frame qualifies when its time is strictly inside `span`, its strength reaches
    `floor` (above 0) — or `LOW_HOLD_SNAP_FLOOR` when its picture hold is finite and
    under `LOW_HOLD_SNAP_MAX` — it is not in `flashes`, and no taken span lies under
    min_scene_len frames of it; the earlier frame wins a tie. `flashes` holds the frames
    the flash rule calls a flash (`cs_flash.flash_frames`) and, from `decide`, those the
    motion rule calls motion (`cs_motion.motion_frames`): each rule says they are no cut,
    so a date mark never moves onto one, and so never onto a flash or motion cut
    `rejected` lists, whose time is such a frame's. The index range comes from bisecting
    `seconds`, which the signals file keeps in order; the time test holds the span even if
    they are not.
    """
    if floor <= 0:
        return None
    seconds = frames.seconds
    lo = bisect_right(seconds, span[0])
    hi = bisect_left(seconds, span[1])
    strength = frame_strengths(frames, rule, lo, hi)
    eligible = [
        t
        for t, value in strength.items()
        if span[0] < seconds[t] < span[1]
        and _qualifies_strength(frames, t, value, floor)
        and t not in flashes
        and not _near(seconds, t, taken, rule.min_scene_len)
    ]
    if not eligible:
        return None
    return frames.seconds[max(eligible, key=lambda t: (strength[t], -t))]


def snap_dates(
    dates: Sequence[tuple[Boundary, Span]],
    frames: FrameScores | None,
    rule: PairRule,
    taken: Sequence[Span],
    floor: float,
    flashes: Collection[int] = frozenset(),
) -> list[Boundary]:
    """Each date mark, moved to its strongest change where one qualifies (see snap_time).

    `dates` pairs each mark with its readings' interval. Each mark placed counts as taken
    for the marks after it, and each later mark's midpoint for the marks before it, so a
    snap never lands under min_scene_len frames of another date mark, wherever that one
    ends up. Two midpoints are not moved apart: they stand as they were found.
    """
    if frames is None:
        return [mark for mark, _ in dates]
    placed = list(taken)
    marks: list[Boundary] = []
    for i, (mark, span) in enumerate(dates):
        later = [(m.start, m.end) for m, _ in dates[i + 1 :]]
        t = snap_time(frames, rule, span, placed + later, floor, flashes)
        if t is not None:
            reason = mark.reason + SNAPPED_REASON
            mark = Boundary(t, t, mark.kind, mark.confidence, reason)
        placed.append((mark.start, mark.end))
        marks.append(mark)
    return marks
