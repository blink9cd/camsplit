"""A `pairs` cut the picture's own motion explains is no camera stop: the motion rule.

A fast pan, a zoom, or a subject crossing close to the lens changes most of the picture in
one frame, so the `pairs` detector flags it, yet the frame after is the frame before
moved. `cs_motion_flow` measures, at each of the detector's candidates, how much of the
step is left once dense optical flow has warped the frame before onto it, and a candidate
whose residual is at or under `motion_residual_max` is motion, and dropped.

The rule runs in `decide`, from the recorded motion series, so `replan` can sweep the bound
without the tape. It sits beside the flash rule (`cs_flash`) and is judged the same
way: candidates are found at their frames by their times
(`cs_flash.cuts_on`), and a coalesced group whose detector candidates are all flashes or
motion is dropped, its glitches left to the glitch rule, which a dropped cut does not
support. The group's reason names the rule that dropped it, or both, joined by "; ", when
its candidates were some of each. The date snap keeps off a motion frame as off a flash.

Pure: no IO. With no frame scores (the `scenedetect` detector), no `motion` series (a file
without one) or a `motion_residual_max` of 0 or less, nothing is dropped. An
unknown residual (NaN: not a candidate when analyzed, or no step) is never motion.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Protocol

import cs_prune
from cs_types import CutCandidate, FrameScores

#: How the reason a dropped group is listed under in `rejected` begins (see `reason`).
REASON = "motion: flow explains the change"
#: Joins the flash and the motion reasons of a group dropped for some of each.
JOINER = "; "


class MotionConfig(Protocol):
    """The `DecideConfig` field the motion rule reads."""

    @property
    def motion_residual_max(self) -> float:
        """The residual a candidate's frame must be at or under to be motion."""


def reason(cfg: MotionConfig) -> str:
    """The reason a dropped group is listed under in `rejected`, with the bound it met."""
    return f"{REASON}, residual at or under {cfg.motion_residual_max:g}"


def motion_frames(frames: FrameScores, cfg: MotionConfig) -> set[int]:
    """Every frame index the motion rule calls motion; none without a series or bound.

    Raises ValueError when the motion series is not one value a frame.
    """
    motion = frames.motion
    bound = cfg.motion_residual_max
    if motion is None or bound <= 0:
        return set()
    if len(motion) != len(frames.scores):
        raise ValueError(f"{len(motion)} motion values for {len(frames.scores)} frames")
    # A NaN residual compares false, so an unknown one is never motion.
    return {t for t, value in enumerate(motion) if value <= bound}


def group_reason(
    group: Sequence[CutCandidate],
    flashes: Collection[CutCandidate],
    moving: Collection[CutCandidate],
    whys: tuple[str, str],
) -> str:
    """Why a group whose detector cuts are all flashes or motion is dropped.

    `whys` is the flash reason and the motion reason: the first when every detector cut
    is a flash, the second when every one is motion, else both, joined by JOINER. A cut
    that is both counts as either.
    """
    detected = [c for c in group if c.source != cs_prune.GLITCH_SOURCE]
    if all(c in flashes for c in detected):
        return whys[0]
    if all(c in moving for c in detected):
        return whys[1]
    return JOINER.join(whys)
