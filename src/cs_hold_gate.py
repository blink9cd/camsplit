"""Picture-hold boundary gates for surviving gaps, unconfirmed cuts, and date-only boundaries.

Pure: no IO. All three gates run inside `cs_decide.decide` from the recorded frame scores
(`scores`, `hold`, `seconds`, and optional `audio_step`), so `replan` can sweep their
thresholds without decoding the tape again.

Gap picture-hold gate: a surviving gap whose peak-score frame's picture hold is over
`gap_hold_max` and whose peak content score is under `gap_score_max` is picture that
held across a brief glitch or dark span, not a real gap, and is rejected.

Combined picture-hold cut gate: an unconfirmed `cut` boundary (`kind == "cut"`, never
`cut+clock` or `cut+date`) whose peak-score frame's picture hold is over `cut_hold_max`
is rejected when either a high-score frame (>= 30.0) lies within +/- 5 s outside its
immediate +/- 0.5 s window (a burst of visual disturbance) or its audio spectral step is
available and under `cut_audio_step_min`.

Date picture-hold gate: a `date`-only boundary whose picture hold at the boundary time
is over `date_hold_max` is an OCR flicker across a continuous shot and is rejected.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from typing import Protocol

from cs_snap import SNAPPED_REASON
from cs_types import Boundary, FrameScores, Rejected

#: Window padding on either side of a boundary for peak score and hold lookup, in seconds.
WINDOW_PAD_S = 0.5
#: Outer window for counting neighboring high-score burst frames, in seconds.
BURST_WINDOW_S = 5.0
#: Maximum unsnapped date transition interval width evaluated with `_min_hold`, in seconds.
MAX_DATE_SPAN_S = 15.0
#: Content score threshold defining a high-score burst neighbor frame.
HIGH_SCORE_THRESHOLD = 30.0
#: Rejection reasons recorded in `Decision.rejected`.
REASON_GAP_HELD = "gap picture held"
REASON_CUT_BURST = "picture held in burst"
REASON_CUT_AUDIO = "picture and audio held"
REASON_DATE_HELD = "picture held"


class GapSpan(Protocol):
    """Any gap run carrying start, end, and kind."""

    @property
    def start(self) -> float:
        """Start time in seconds."""

    @property
    def end(self) -> float:
        """End time in seconds."""

    @property
    def kind(self) -> str:
        """Field junk kind."""


class GapHoldConfig(Protocol):
    """The `DecideConfig` fields the gap picture-hold gate reads."""

    @property
    def gap_hold_max(self) -> float:
        """Picture hold above which a low-score gap is rejected; <= 0 or >= 1 disables."""

    @property
    def gap_score_max(self) -> float:
        """Peak content score below which a held gap is rejected; <= 0 disables."""


class CutHoldConfig(Protocol):
    """The `DecideConfig` fields the combined picture-hold cut gate reads."""

    @property
    def cut_hold_max(self) -> float:
        """Picture hold above which an unconfirmed cut is gated; <= 0 or >= 1 disables."""

    @property
    def cut_audio_step_min(self) -> float:
        """Audio spectral step below which a held cut is rejected; <= 0 disables audio check."""


class DateHoldConfig(Protocol):
    """The `DecideConfig` field the date picture-hold gate reads."""

    @property
    def date_hold_max(self) -> float:
        """Picture hold above which a date-only boundary is rejected; <= 0 or >= 1 disables."""


def _peak_score_and_hold(frames: FrameScores, lo: int, hi: int) -> tuple[float, float]:
    """Peak finite content score and its hold in `[lo, hi)`, falling back to min window hold."""
    assert frames.hold is not None  # callers check frames.hold is not None
    best_k: int | None = None
    best_score = -math.inf
    for k in range(lo, hi):
        sc = frames.scores[k]
        if math.isfinite(sc) and sc > best_score:
            best_score = sc
            best_k = k
    cut_score_max = best_score if best_k is not None else math.nan
    if best_k is not None and math.isfinite(frames.hold[best_k]):
        return cut_score_max, frames.hold[best_k]
    win_holds = [frames.hold[k] for k in range(lo, hi) if math.isfinite(frames.hold[k])]
    peak_hold = min(win_holds) if win_holds else math.nan
    return cut_score_max, peak_hold


def _has_burst_neighbor(
    frames: FrameScores, start: float, end: float, lo: int, hi: int
) -> bool:
    """True when at least one frame within +/- BURST_WINDOW_S outside `[lo, hi)` scores >= 30."""
    lo5 = bisect_left(frames.seconds, start - BURST_WINDOW_S)
    hi5 = bisect_right(frames.seconds, end + BURST_WINDOW_S)
    scores = frames.scores
    return any(
        math.isfinite(scores[k]) and scores[k] >= HIGH_SCORE_THRESHOLD
        for k in (*range(lo5, lo), *range(hi, hi5))
    )


def _audio_step_at(frames: FrameScores, t: float, lo: int, hi: int) -> float:
    """Audio spectral step at frame(s) matching `t`, or nearest finite value in `[lo, hi)`."""
    steps = frames.audio_step
    if steps is None:
        return math.nan
    exact_lo = bisect_left(frames.seconds, t)
    exact_hi = bisect_right(frames.seconds, t)
    for k in range(exact_lo, exact_hi):
        if math.isfinite(steps[k]):
            return steps[k]
    candidates = [
        (abs(frames.seconds[k] - t), steps[k])
        for k in range(lo, hi)
        if math.isfinite(steps[k])
    ]
    return min(candidates)[1] if candidates else math.nan


def filter_held_gaps[T: GapSpan](
    gaps: Sequence[T], frames: FrameScores | None, cfg: GapHoldConfig
) -> tuple[tuple[T, ...], list[Rejected]]:
    """Reject surviving gaps whose picture held and whose peak content score stayed low."""
    disabled = (
        frames is None
        or frames.hold is None
        or not (0.0 < cfg.gap_hold_max < 1.0)
        or cfg.gap_score_max <= 0.0
    )
    if disabled:
        return tuple(gaps), []
    assert frames is not None  # narrowed by disabled check above
    kept: list[T] = []
    rejected: list[Rejected] = []
    for gap in gaps:
        lo = bisect_left(frames.seconds, gap.start - WINDOW_PAD_S)
        hi = bisect_right(frames.seconds, gap.end + WINDOW_PAD_S)
        score_max, hold_val = _peak_score_and_hold(frames, lo, hi)
        if hold_val > cfg.gap_hold_max and score_max < cfg.gap_score_max:
            reason = (
                f"{REASON_GAP_HELD} ({gap.kind} gap of {gap.end - gap.start:.1f} s)"
            )
            rejected.append(Rejected(gap.start, reason))
        else:
            kept.append(gap)
    return tuple(kept), rejected


def filter_held_cuts(
    cuts: Sequence[Boundary], frames: FrameScores | None, cfg: CutHoldConfig
) -> tuple[list[Boundary], list[Rejected]]:
    """Reject unconfirmed `cut` boundaries whose picture held in a burst or with steady audio."""
    disabled = (
        frames is None or frames.hold is None or not (0.0 < cfg.cut_hold_max < 1.0)
    )
    if disabled:
        return list(cuts), []
    assert frames is not None  # narrowed by disabled check above
    kept: list[Boundary] = []
    rejected: list[Rejected] = []
    for cut in cuts:
        if cut.kind != "cut":
            kept.append(cut)
            continue
        lo = bisect_left(frames.seconds, cut.start - WINDOW_PAD_S)
        hi = bisect_right(frames.seconds, cut.end + WINDOW_PAD_S)
        _score_max, hold_val = _peak_score_and_hold(frames, lo, hi)
        if not (hold_val > cfg.cut_hold_max):
            kept.append(cut)
            continue
        if _has_burst_neighbor(frames, cut.start, cut.end, lo, hi):
            rejected.append(Rejected(cut.start, REASON_CUT_BURST))
            continue
        step = _audio_step_at(frames, cut.start, lo, hi)
        if cfg.cut_audio_step_min > 0.0 and step < cfg.cut_audio_step_min:
            rejected.append(Rejected(cut.start, REASON_CUT_AUDIO))
            continue
        kept.append(cut)
    return kept, rejected


def _hold_at(frames: FrameScores, t: float, lo: int, hi: int) -> float:
    """Picture hold at the frame matching `t`, or the nearest finite hold in `[lo, hi)`."""
    assert frames.hold is not None  # callers check frames.hold is not None
    hold = frames.hold
    candidates = [
        (abs(frames.seconds[k] - t), hold[k])
        for k in range(lo, hi)
        if math.isfinite(hold[k])
    ]
    return min(candidates)[1] if candidates else math.nan


def _min_hold(frames: FrameScores, lo: int, hi: int) -> float:
    """Minimum finite picture hold in `[lo, hi)`, or NaN when none is finite."""
    assert frames.hold is not None  # callers check frames.hold is not None
    hold = frames.hold
    values = [hold[k] for k in range(lo, hi) if math.isfinite(hold[k])]
    return min(values) if values else math.nan


def filter_held_dates(
    dates: Sequence[Boundary],
    frames: FrameScores | None,
    cfg: DateHoldConfig,
    spans: Sequence[tuple[float, float]] | None = None,
) -> tuple[list[Boundary], list[Rejected]]:
    """Reject `date`-only boundaries whose picture hold stays over `date_hold_max`.

    When `spans` is supplied (one `(a.t, b.t)` reading transition interval per date
    boundary), an unsnapped boundary whose transition interval is at most
    `MAX_DATE_SPAN_S` wide is judged by the minimum finite hold across the interval
    covering both the transition span and `bnd +/- WINDOW_PAD_S`, so an unsnapped
    midpoint inside a continuous shot does not mask a real cut elsewhere in a tight
    transition bracket. Snapped boundaries and wide OCR-dropout intervals are judged at
    `bnd +/- WINDOW_PAD_S`.
    """
    if spans is not None and len(spans) != len(dates):
        raise ValueError(
            f"spans length ({len(spans)}) must match dates length ({len(dates)})"
        )
    disabled = (
        frames is None or frames.hold is None or not (0.0 < cfg.date_hold_max < 1.0)
    )
    if disabled:
        return list(dates), []
    assert frames is not None  # narrowed by disabled check above
    kept: list[Boundary] = []
    rejected: list[Rejected] = []
    for idx, bnd in enumerate(dates):
        use_span = (
            spans is not None
            and SNAPPED_REASON not in bnd.reason
            and spans[idx][1] - spans[idx][0] <= MAX_DATE_SPAN_S
        )
        if use_span:
            assert spans is not None  # narrowed by use_span above
            span_lo, span_hi = spans[idx]
            lo = bisect_left(frames.seconds, min(span_lo, bnd.start) - WINDOW_PAD_S)
            hi = bisect_right(frames.seconds, max(span_hi, bnd.end) + WINDOW_PAD_S)
            hold_val = _min_hold(frames, lo, hi)
        else:
            lo = bisect_left(frames.seconds, bnd.start - WINDOW_PAD_S)
            hi = bisect_right(frames.seconds, bnd.end + WINDOW_PAD_S)
            hold_val = _hold_at(frames, bnd.start, lo, hi)
        if hold_val > cfg.date_hold_max:
            rejected.append(Rejected(bnd.start, f"{bnd.reason}, {REASON_DATE_HELD}"))
        else:
            kept.append(bnd)
    return kept, rejected
