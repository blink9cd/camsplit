"""The `pairs` cut rule: AdaptiveDetector's single-frame rule, joined by a flash-guarded pair rule.

Pure decision logic over per-frame scores, with no IO and no library import, so every
branch is tested on hand-built arrays. `scores[t]` is PySceneDetect ContentDetector's
`content_val` for frame t against frame t-1, in decode order (frame 0 scores 0.0, as the
library scores it); `skips[t]` is the same score taken between frame t-1 and frame t+1,
so for the pair (t, t+1) it compares the frame before the pair with the pair's second frame.

Why a pair rule: AdaptiveDetector divides a frame's change by the mean of the two frames'
changes before it and the two after. A recording change that lands across two frames
puts each half in the other's denominator, so each scores well under the threshold while
the same change in one frame scores several times over it. The pair rule scores the two
frames together against the window outside both.

Why the guard: a one-frame flash (a dropout, a glitch) also scores high on two
consecutive frames, the step into it and the step back out, but the picture after it is
the picture before it, so the skip score between the frame before the pair and the pair's
second frame is small. A real cut changes the picture for good, so that score stays about
the sum of the two halves, and the guard keeps a pair only when it reaches the larger half.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: Frames each side of a frame, or of a pair, averaged into its background: AdaptiveDetector's
#: default window_width, kept so the single-frame half is the shipped rule unchanged.
WINDOW = 2
#: AdaptiveDetector's cap on a ratio, and the ratio it gives a zero background.
RATIO_CAP = 255.0
#: A background mean below this counts as zero, as in AdaptiveDetector.
ZERO_BACKGROUND = 0.00001
#: The flash guard: a pair is kept only when its skip score is at least this share of the
#: larger of its two halves. Across a real two-frame change the frame before the pair
#: differs from the pair's second frame by about the sum of the two halves, so by at least
#: the larger half; across a flash the picture returns, so that difference is small. On
#: the owner's tapes, by the library's own content score, one-frame flashes measured
#: 0.29 to 0.87 of the larger half and real two-frame cuts 1.2 to 1.7; a sweep of this
#: share held steady from 0.9 to 1.1, so 1.0, the whole larger half, is the bound.
FLASH_GUARD_SHARE = 1.0


@dataclass(frozen=True)
class PairRule:
    """The rule's thresholds: ratios for each half, the least content, the shortest scene.

    `single_threshold` is AdaptiveDetector's adaptive_threshold; `min_content` is its
    min_content_val, which a single frame's score, or a pair's summed score, must reach;
    `min_scene_len` is in frames.
    """

    single_threshold: float = 3.0
    pair_threshold: float = 6.0
    min_content: float = 15.0
    min_scene_len: int = 8


def _ratio(change: float, background: float, min_content: float) -> float:
    """`change` over `background`, capped; a zero background is the cap or 0, by content."""
    if abs(background) < ZERO_BACKGROUND:
        return RATIO_CAP if change >= min_content else 0.0
    return min(change / background, RATIO_CAP)


def adaptive_ratio(scores: Sequence[float], t: int, min_content: float) -> float:
    """Frame t's score over the mean of the WINDOW scores before it and the WINDOW after.

    The caller keeps t at least WINDOW frames from either end.
    """
    around = [*scores[t - WINDOW : t], *scores[t + 1 : t + 1 + WINDOW]]
    return _ratio(scores[t], sum(around) / (2 * WINDOW), min_content)


def pair_ratio(scores: Sequence[float], t: int, min_content: float) -> float:
    """Frames t and t+1's summed score over the mean of the WINDOW before t and after t+1.

    The caller keeps t at least WINDOW frames from the start and t+1 from the end.
    """
    around = [*scores[t - WINDOW : t], *scores[t + 2 : t + 2 + WINDOW]]
    return _ratio(scores[t] + scores[t + 1], sum(around) / (2 * WINDOW), min_content)


def _single_candidates(scores: Sequence[float], rule: PairRule) -> set[int]:
    """Every frame AdaptiveDetector's threshold test fires on, before min_scene_len."""
    return {
        t for t in range(WINDOW, len(scores) - WINDOW) if _is_single(scores, t, rule)
    }


def is_flash(scores: Sequence[float], skips: Sequence[float], t: int) -> bool:
    """Whether the pair at t returns to its earlier picture.

    A NaN skip score compares false, so an unknown skip is no flash and keeps its pair.
    """
    larger = max(scores[t], scores[t + 1])
    return skips[t] < FLASH_GUARD_SHARE * larger


def larger_half(scores: Sequence[float], t: int) -> int:
    """The frame the pair at t is attributed to: its larger half, the earlier on a tie."""
    return t if scores[t] >= scores[t + 1] else t + 1


def _is_single(scores: Sequence[float], t: int, rule: PairRule) -> bool:
    """Whether the single-frame rule fires on frame t, which may lie outside its range."""
    return (
        WINDOW <= t < len(scores) - WINDOW
        and scores[t] >= rule.min_content
        and adaptive_ratio(scores, t, rule.min_content) >= rule.single_threshold
    )


def _pair_fires(
    scores: Sequence[float], skips: Sequence[float], t: int, rule: PairRule
) -> bool:
    """Whether the pair at t, which may lie outside its range, is an unguarded cut."""
    return (
        WINDOW <= t < len(scores) - WINDOW - 1
        and scores[t] + scores[t + 1] >= rule.min_content
        and pair_ratio(scores, t, rule.min_content) >= rule.pair_threshold
        and not is_flash(scores, skips, t)
    )


def _pair_candidates(
    scores: Sequence[float], skips: Sequence[float], rule: PairRule
) -> set[int]:
    """Each unguarded pair over the pair threshold, at its larger half (the earlier on a tie)."""
    return {
        larger_half(scores, t)
        for t in range(WINDOW, len(scores) - WINDOW - 1)
        if _pair_fires(scores, skips, t, rule)
    }


# fuzz-target
def is_candidate(
    scores: Sequence[float], skips: Sequence[float], t: int, rule: PairRule
) -> bool:
    """Whether frame t is a `pairs` candidate before spacing: in `candidate_frames`.

    Judged from the frames near t alone: the single-frame rule at t, and the pairs at
    t - 1 and t whose larger half is t. So it reads `scores` only through t + WINDOW + 1,
    and `skips` only through t, and a caller streaming the scores can judge t as soon as
    those are known, while `len(scores)` exceeds t + WINDOW + 1.
    """
    if _is_single(scores, t, rule):
        return True
    return any(
        _pair_fires(scores, skips, p, rule) and larger_half(scores, p) == t
        for p in (t - 1, t)
    )


def _space(candidates: set[int], min_scene_len: int) -> list[int]:
    """The candidates in order, each kept only min_scene_len frames past the last kept.

    The first is measured from frame 0, where AdaptiveDetector starts its last cut.
    """
    # Counted in decoded frames, where AdaptiveDetector compares rounded timestamp
    # differences; the two agree on constant-frame-rate video.
    kept: list[int] = []
    last = 0
    for t in sorted(candidates):
        if t - last >= min_scene_len:
            kept.append(t)
            last = t
    return kept


def single_only(
    scores: Sequence[float], skips: Sequence[float], rule: PairRule
) -> set[int]:
    """The frames the single-frame rule fires on that no unguarded pair gives, before spacing.

    The flash rule judges these alone: a pair that reaches them would keep the cut.
    The caller keeps `skips` as long as `scores`.
    """
    # Frame for frame, not after spacing: a real two-frame change the pair guard turned
    # down can leave a single-only frame here, but its new picture fills t..t+2, so the
    # hold (frame t-3 against t-2..t+2) is low there and the flash rule keeps the cut.
    return _single_candidates(scores, rule) - _pair_candidates(scores, skips, rule)


def single_frames(scores: Sequence[float], rule: PairRule) -> list[int]:
    """The cut frames of the single-frame rule alone: AdaptiveDetector's, frame for frame."""
    return _space(_single_candidates(scores, rule), rule.min_scene_len)


# fuzz-target
def cut_frames(
    scores: Sequence[float], skips: Sequence[float], rule: PairRule
) -> list[int]:
    """The `pairs` cut frames: either rule's candidates, in order, spaced by min_scene_len.

    Raises ValueError when `skips` is not as long as `scores`. A NaN skip score, which
    the detector never gives inside the scored window, keeps its pair.
    """
    return _space(candidate_frames(scores, skips, rule), rule.min_scene_len)


def candidate_frames(
    scores: Sequence[float], skips: Sequence[float], rule: PairRule
) -> set[int]:
    """Every frame either rule fires on, before min_scene_len spaces them.

    These are the frames the motion rule measures the motion residual at. Raises
    ValueError when `skips` is not as long as `scores`.
    """
    if len(skips) != len(scores):
        raise ValueError(
            f"{len(skips)} skip scores for {len(scores)} frame scores; need one each"
        )
    return _single_candidates(scores, rule) | _pair_candidates(scores, skips, rule)
