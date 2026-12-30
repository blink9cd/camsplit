"""Validation and application helpers for manual cuts, boundary edits, and clip trims.

Keeps ``cs_review.py`` concise while giving both the interactive Review UI and backend
actions strict numeric, bounds, and non-overlap validation before modifying ``plan.json``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Final

import cs_days
from cs_errors import InputError
from cs_plan import Plan, PlanClip
from cs_types import Boundary, Rejected

#: Reason recorded on cuts added manually in the Review UI.
MANUAL_CUT_REASON: Final = "added in review"
#: Reason prefix attached when a boundary is toggled off to rejected.
TOGGLED_OFF_PREFIX: Final = "toggled off: "
#: Reason prefix attached when a rejected candidate is promoted to a boundary.
PROMOTED_PREFIX: Final = "promoted: "


def _round_time(seconds: float) -> float:
    """Round *seconds* to camsplit's standard timestamp precision."""
    return round(seconds, cs_days.TIME_DECIMALS)


def _finite_number(raw: object, label: str) -> float:
    """Return *raw* as a finite float (rejecting booleans), or raise InputError."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise InputError(f"{label} must be a number")
    value = float(raw)
    if not math.isfinite(value):
        raise InputError(f"{label} must be finite")
    return value


def _require_index(raw: object, limit: int, label: str, *, base: int = 0) -> int:
    """Validate integer index in ``[base, base + limit)``."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise InputError(f"{label} index must be an integer")
    if raw < base or raw >= base + limit:
        raise InputError(f"{label} index {raw} out of range")
    return raw


def parse_manual_cuts(add_cuts: Sequence[float], duration: float) -> list[Boundary]:
    """Validate manual cut timestamps in ``(0, duration)`` and return cut boundaries."""
    seen: set[float] = set()
    cuts: list[Boundary] = []
    for raw in add_cuts:
        t = _round_time(_finite_number(raw, "cut time"))
        if not (0.0 < t < duration):
            raise InputError(f"cut time {t} must lie between 0 and {duration}")
        if t not in seen:
            seen.add(t)
            cuts.append(Boundary(t, t, "cut", "high", MANUAL_CUT_REASON))
    return cuts


def parse_boundary_edits(
    boundary_edits: Sequence[Mapping[str, object]],
    count: int,
    duration: float,
    excluded: set[int],
) -> dict[int, tuple[float, float]]:
    """Validate boundary timestamp adjustments; reject edits to deleted/toggled indices."""
    edits: dict[int, tuple[float, float]] = {}
    for item in boundary_edits:
        idx = _require_index(item.get("index"), count, "boundary")
        if idx in excluded:
            raise InputError(f"cannot edit deleted or toggled boundary index {idx}")
        if idx in edits:
            raise InputError(f"duplicate edit for boundary index {idx}")
        start = _round_time(_finite_number(item.get("start"), "boundary start"))
        end = _round_time(_finite_number(item.get("end"), "boundary end"))
        if start < 0.0 or end > duration or start > end:
            raise InputError(
                f"boundary edit {idx} ({start} to {end}) must satisfy 0 <= start <= end <= {duration}"
            )
        edits[idx] = (start, end)
    return edits


def apply_clip_trims(
    clips: tuple[PlanClip, ...],
    clip_trims: Sequence[Mapping[str, object]],
) -> tuple[PlanClip, ...]:
    """Validate and apply ``(trim_head, trim_tail)`` overrides by 1-based clip index."""
    if not clip_trims:
        return clips
    by_index: dict[int, tuple[float, float]] = {}
    for item in clip_trims:
        idx = _require_index(item.get("index"), len(clips), "clip", base=1)
        if idx in by_index:
            raise InputError(f"duplicate trim for clip {idx}")
        head = _round_time(_finite_number(item.get("trim_head"), "trim_head"))
        tail = _round_time(_finite_number(item.get("trim_tail"), "trim_tail"))
        clip = clips[idx - 1]
        if head < 0.0 or tail < 0.0:
            raise InputError(f"clip {idx} trims must be non-negative")
        if head + tail >= _round_time(clip.end - clip.start):
            raise InputError(f"clip {idx} trims leave no video")
        by_index[idx] = (head, tail)
    return tuple(
        PlanClip(
            c.index,
            c.start,
            c.end,
            c.flags,
            c.first_stamp,
            by_index[c.index][0],
            by_index[c.index][1],
        )
        if c.index in by_index
        else c
        for c in clips
    )


def validate_indices(indices: Sequence[int], limit: int, label: str) -> set[int]:
    """Return validated unique indices in ``[0, limit)``; raise InputError otherwise."""
    seen: set[int] = set()
    for idx in indices:
        if isinstance(idx, bool) or not isinstance(idx, int):
            raise InputError(f"{label} index must be an integer, got {idx!r}")
        if idx < 0 or idx >= limit:
            bounds = "no items available" if limit == 0 else f"0..{limit - 1}"
            raise InputError(f"{label} index {idx} out of range ({bounds})")
        seen.add(idx)
    return seen


def plan_edit_items(
    plan: Plan,
    *,
    delete_indices: Sequence[int] = (),
    toggle_indices: Sequence[int] = (),
    promote_indices: Sequence[int] = (),
    add_cuts: Sequence[float] = (),
    boundary_edits: Sequence[Mapping[str, object]] = (),
) -> tuple[list[tuple[Boundary, str]], list[tuple[Rejected, str]]]:
    """Compute sorted ``(Boundary, old_stem)`` and ``(Rejected, old_stem)`` lists."""
    deleted = validate_indices(delete_indices, len(plan.boundaries), "delete")
    toggled = validate_indices(toggle_indices, len(plan.boundaries), "toggle")
    promoted = validate_indices(promote_indices, len(plan.rejected), "promote")
    if deleted & toggled:
        raise InputError("cannot both delete and toggle the same boundary index")
    edits = parse_boundary_edits(
        boundary_edits, len(plan.boundaries), plan.tape.duration, deleted | toggled
    )
    manual = parse_manual_cuts(add_cuts, plan.tape.duration)

    new_boundaries: list[tuple[Boundary, str]] = []
    new_rejected: list[tuple[Rejected, str]] = []

    for i, boundary in enumerate(plan.boundaries):
        old_stem = f"b{i + 1:02d}"
        if i in deleted:
            continue
        if i in toggled:
            midpoint = _round_time((boundary.start + boundary.end) / 2.0)
            reason = f"{TOGGLED_OFF_PREFIX}{boundary.reason}"
            new_rejected.append((Rejected(midpoint, reason), old_stem))
            continue
        if i in edits:
            start, end = edits[i]
            boundary = Boundary(
                start, end, boundary.kind, boundary.confidence, boundary.reason
            )
        new_boundaries.append((boundary, old_stem))

    for i, candidate in enumerate(plan.rejected):
        old_stem = f"r{i + 1:02d}"
        if i in promoted:
            reason = candidate.reason.removeprefix(TOGGLED_OFF_PREFIX)
            if not reason.startswith(PROMOTED_PREFIX):
                reason = f"{PROMOTED_PREFIX}{reason}"
            new_boundaries.append(
                (Boundary(candidate.t, candidate.t, "cut", "medium", reason), old_stem)
            )
            continue
        new_rejected.append((candidate, old_stem))

    for cut in manual:
        new_boundaries.append((cut, ""))

    new_boundaries.sort(key=lambda item: (item[0].start, item[0].end))
    new_rejected.sort(key=lambda item: item[0].t)
    return new_boundaries, new_rejected
