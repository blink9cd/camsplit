"""A flash or exposure jump the picture holds through is no cut: the flash rule.

On the owner's tapes 21 false cuts were one- or two-frame flashes or exposure jumps,
every one a `pairs` single-frame hit whose pair the flash guard had already turned down
(`cs_pair_rule.is_flash`), and through every one the picture held (`cs_hold`). The guard
alone cannot be copied onto the single-frame rule: a quarter of the real cuts had a skip
share under 1. Their picture does not hold, though. So a `pairs` candidate is dropped when
all three hold at its frame t:

- the single-frame rule gives it and no unguarded pair does (`cs_pair_rule.single_only`);
- its pair's skip share, `skips[t] / max(scores[t], scores[t+1])`, is under
  `flash_skip_share_max`;
- `hold[t]` is over `flash_hold_min`.

The rule runs in `decide`, from the recorded frame scores, so `replan` can sweep both
bounds without the tape. A candidate is found at its frame by its time, which the detector
took from the same scores. Groups are judged after coalescing, as the glitch rule's
are (`cs_prune`): when every detector candidate in a group is a flash, the flashes go and
any glitches in it are left, still one group, to that rule, so dropping a flash never
splits a chain, and a dropped flash supports no glitch.

Pure: no IO. With no frame scores (the `scenedetect` detector), no `hold` series (a file
without one) or a `flash_skip_share_max` of 0 or less, nothing is dropped: no
share is under 0. An unknown share or hold (NaN) keeps its candidate.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Sequence
from typing import Protocol

import cs_cuts
import cs_pair_rule
import cs_prune
from cs_pair_rule import PairRule
from cs_types import CutCandidate, FrameScores

#: How the reason a dropped group is listed under in `rejected` begins (see `reason`).
REASON = "flash or exposure: picture holds"
#: The one detector whose candidates the rule judges: its single-frame rule is the source.
SOURCE = cs_cuts.PAIRS_NAME


class FlashConfig(Protocol):
    """The `DecideConfig` fields the flash rule reads."""

    @property
    def flash_skip_share_max(self) -> float:
        """The skip share a candidate's pair must be under to be a flash."""

    @property
    def flash_hold_min(self) -> float:
        """The hold a candidate's frame must be over to be a flash."""


Group = Sequence[CutCandidate]


def reason(cfg: FlashConfig) -> str:
    """The reason a dropped group is listed under in `rejected`, with the bounds it met."""
    return (
        f"{REASON} over {cfg.flash_hold_min:g}, "
        f"skip share under {cfg.flash_skip_share_max:g}"
    )


def skip_share(frames: FrameScores, t: int) -> float:
    """The pair at t's skip score over its larger half; NaN past the end or for a zero pair."""
    if t + 1 >= len(frames.scores):
        return math.nan
    larger = max(frames.scores[t], frames.scores[t + 1])
    return frames.skips[t] / larger if larger > 0 else math.nan


def flash_frames(frames: FrameScores, rule: PairRule, cfg: FlashConfig) -> set[int]:
    """Every frame index the flash rule calls a flash; none without a hold series.

    Raises ValueError when the hold series is not one value a frame.
    """
    hold = frames.hold
    if hold is None:
        return set()
    if len(hold) != len(frames.scores):
        raise ValueError(f"{len(hold)} hold values for {len(frames.scores)} frames")
    singles = cs_pair_rule.single_only(frames.scores, frames.skips, rule)
    return {
        t
        for t in singles
        if skip_share(frames, t) < cfg.flash_skip_share_max
        and hold[t] > cfg.flash_hold_min
    }


def _frames_at(seconds: Sequence[float], t: float) -> range:
    """The indexes of every frame whose time is exactly `t`; empty when no frame's is.

    A candidate carries only its time, and variable-frame-rate video can stamp two decoded
    frames alike, so the time may name more than one frame.
    """
    return range(bisect_left(seconds, t), bisect_right(seconds, t))


def _is_flash(seconds: Sequence[float], t: float, found: Collection[int]) -> bool:
    """True when frames lie at `t` and every one is a flash.

    All, not any: with frames sharing a time the candidate's own frame is unknown, so it is
    dropped only when it is a flash whichever frame it came from.
    """
    at = _frames_at(seconds, t)
    return len(at) > 0 and all(i in found for i in at)


def cuts_on(
    cuts: Sequence[CutCandidate], seconds: Sequence[float], found: Collection[int]
) -> frozenset[CutCandidate]:
    """The `pairs` candidates among `cuts` whose time lies only on frames in `found`.

    `found` is `flash_frames`'s set, which `cs_decide` finds once for this rule and for
    the date snap, so these are the candidates the flash rule calls flashes; given
    `cs_motion.motion_frames`'s set instead, they are those the motion rule calls motion.
    """
    return frozenset(
        c for c in cuts if c.source == SOURCE and _is_flash(seconds, c.t, found)
    )


def _all_flash(group: Group, flashes: frozenset[CutCandidate]) -> bool:
    """True when the group's detector candidates are all flashes, and it has one."""
    detected = [c for c in group if c.source != cs_prune.GLITCH_SOURCE]
    return bool(detected) and all(c in flashes for c in detected)


def split_flashes(
    groups: Sequence[Group], flashes: frozenset[CutCandidate]
) -> tuple[list[Group], list[Group]]:
    """Split coalesced groups into those left to the glitch rule and the all-flash ones.

    The second list holds each group whose detector cuts are all flashes whole, for its
    rejection. Only its flashes go: its glitches, if any, stay in the first list as one
    group, so that rule decides them under its own reason and off switch. A group with
    any other detector cut is left whole. `cs_decide` passes the flashes and the motion
    rule's cuts together, so a group of some of each is dropped too.
    """
    held: list[Group] = []
    flashy: list[Group] = []
    for group in groups:
        if not _all_flash(group, flashes):
            held.append(group)
            continue
        flashy.append(group)
        rest = [c for c in group if c not in flashes]
        held += [rest] if rest else []
    return held, flashy
