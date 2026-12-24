"""Interactive cut review: boundary edits, clip rebuilding, and atomic plan/report saves.

Pure helpers rebuild clips from edited boundaries so the review UI lets a user toggle,
delete, or promote boundaries without hand-editing ``plan.json``. Writes use a sibling
temporary file, ``fsync``, and ``os.replace``, refusing symlinks so a concurrent reader
never sees a half-written file and no link target outside the run folder is touched.
"""

from __future__ import annotations

import base64
import errno
import json
import math
import os
import re
import stat
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import cs_clips
import cs_cut
import cs_days
import cs_plan
import cs_report
from cs_errors import InputError, UsageError
from cs_plan import Plan, PlanClip
from cs_types import Boundary, Rejected

#: Maximum thumbnail byte size read into a data URI for the review page (4 MiB).
MAX_THUMB_BYTES: Final = 4 * 1024 * 1024
#: Maximum plan.json byte size read from disk (16 MiB).
MAX_PLAN_BYTES: Final = 16 * 1024 * 1024
#: Chunk size for bounded file reads.
_READ_CHUNK_BYTES: Final = 64 * 1024
#: Default short-clip threshold (seconds) when plan.settings omits ``short_clip``.
DEFAULT_SHORT_CLIP_S: Final = 2.0
#: Reason prefix attached when a boundary is toggled off to rejected.
TOGGLED_OFF_PREFIX: Final = "toggled off: "
#: Reason prefix attached when a rejected candidate is promoted to a boundary.
PROMOTED_PREFIX: Final = "promoted: "
#: Matches a clips folder name created by ``cs_cut`` (``clips`` or ``clips-2``).
_CLIPS_DIR_RE: Final = re.compile(rf"^{re.escape(cs_cut.CLIPS_STEM)}(?:-\d+)?$")


def read_regular_bytes(path: Path, *, max_bytes: int) -> bytes:
    """Read a regular, non-symlinked file at *path* up to *max_bytes* bytes.

    Opens with ``O_NOFOLLOW`` and ``O_NONBLOCK`` where available, verifies the open
    descriptor is a regular file via ``fstat``, and refuses files larger than *max_bytes*.
    """
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > max_bytes:
        raise ValueError(f"{path.name} exceeds {max_bytes} bytes")
    return data


def load_plan_safe(plan_path: Path) -> Plan:
    """Read and validate *plan_path* using ``O_NOFOLLOW`` and a byte cap."""
    try:
        raw = read_regular_bytes(plan_path, max_bytes=MAX_PLAN_BYTES)
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read plan {plan_path}: {exc}") from exc
    return cs_plan.plan_from_text(text)


def _short_clip_threshold(plan: Plan) -> float:
    """Short-clip threshold from *plan*'s settings, falling back to DEFAULT_SHORT_CLIP_S."""
    raw = plan.settings.get("short_clip")
    if (
        isinstance(raw, (int, float))
        and not isinstance(raw, bool)
        and math.isfinite(raw)
        and raw >= 0
    ):
        return float(raw)
    return DEFAULT_SHORT_CLIP_S


def _clip_metadata(
    clips: Sequence[PlanClip], start: float, end: float
) -> tuple[float, float, str | None]:
    """Return ``(trim_head, trim_tail, first_stamp)`` for span ``[start, end]``.

    Untouched clips whose rounded bounds match exactly keep their trims and first stamp.
    Merged or split spans keep ``first_stamp`` only from an original clip whose own start
    falls inside ``[start, end)``, so splitting a clip never copies its stamp to the
    second half.
    """
    for clip in clips:
        if _round_time(clip.start) == start and _round_time(clip.end) == end:
            return clip.trim_head, clip.trim_tail, clip.first_stamp
    for clip in clips:
        if clip.first_stamp is not None and start <= _round_time(clip.start) < end:
            return 0.0, 0.0, clip.first_stamp
    return 0.0, 0.0, None


def _round_time(seconds: float) -> float:
    """Round *seconds* to camsplit's standard timestamp precision."""
    return round(seconds, cs_days.TIME_DECIMALS)


def _merge_clamped_gaps(
    gaps: Sequence[tuple[float, float]], lo: float, hi: float
) -> list[tuple[float, float]]:
    """Clamp *gaps* to ``[lo, hi]``, drop empty ones, and merge overlapping spans."""
    clamped = [
        (max(lo, start), min(hi, end))
        for start, end in gaps
        if min(hi, end) > max(lo, start)
    ]
    merged: list[tuple[float, float]] = []
    for start, end in sorted(clamped):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def rebuild_clips_from_boundaries(
    plan: Plan, boundaries: Sequence[Boundary]
) -> tuple[PlanClip, ...]:
    """Rebuild numbered clips from *plan*'s content span and active *boundaries*."""
    duration = plan.tape.duration
    if plan.clips:
        content_start = max(0.0, plan.clips[0].start)
        content_end = min(duration, plan.clips[-1].end)
    else:
        content_start, content_end = 0.0, duration
    ordered = sorted(boundaries, key=lambda b: (b.start, b.end))
    raw_gaps: list[tuple[float, float]] = []
    points: list[float] = []
    for boundary in ordered:
        if boundary.end > boundary.start:
            raw_gaps.append((boundary.start, boundary.end))
        else:
            points.append(boundary.start)
    gaps = _merge_clamped_gaps(raw_gaps, content_start, content_end)
    spans = cs_clips.content_spans((content_start, content_end), gaps, points)
    short_s = _short_clip_threshold(plan)
    rebuilt: list[PlanClip] = []
    for start, end in spans:
        lo = _round_time(max(0.0, start))
        hi = _round_time(min(duration, end))
        if hi <= lo:
            continue
        flags = (cs_clips.SHORT_FLAG,) if (hi - lo) < short_s else ()
        head, tail, stamp = _clip_metadata(plan.clips, lo, hi)
        rebuilt.append(PlanClip(len(rebuilt) + 1, lo, hi, flags, stamp, head, tail))
    return tuple(rebuilt)


def _validate_indices(indices: Sequence[int], limit: int, label: str) -> set[int]:
    """Return validated unique indices in ``[0, limit)``; raise InputError otherwise."""
    seen: set[int] = set()
    for idx in indices:
        if idx < 0 or idx >= limit:
            bounds = "no items available" if limit == 0 else f"0..{limit - 1}"
            raise InputError(f"{label} index {idx} out of range ({bounds})")
        seen.add(idx)
    return seen


def _plan_edit_items(
    plan: Plan,
    *,
    delete_indices: Sequence[int] = (),
    toggle_indices: Sequence[int] = (),
    promote_indices: Sequence[int] = (),
) -> tuple[list[tuple[Boundary, str]], list[tuple[Rejected, str]]]:
    """Compute sorted ``(Boundary, old_stem)`` and ``(Rejected, old_stem)`` lists."""
    deleted = _validate_indices(delete_indices, len(plan.boundaries), "delete")
    toggled = _validate_indices(toggle_indices, len(plan.boundaries), "toggle")
    promoted = _validate_indices(promote_indices, len(plan.rejected), "promote")
    if deleted & toggled:
        raise InputError("cannot both delete and toggle the same boundary index")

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

    new_boundaries.sort(key=lambda item: (item[0].start, item[0].end))
    new_rejected.sort(key=lambda item: item[0].t)
    return new_boundaries, new_rejected


def apply_boundary_edits(
    plan: Plan,
    *,
    delete_indices: Sequence[int] = (),
    toggle_indices: Sequence[int] = (),
    promote_indices: Sequence[int] = (),
) -> Plan:
    """Return a new Plan with boundary deletions, toggles, and promotions applied."""
    new_boundaries, new_rejected = _plan_edit_items(
        plan,
        delete_indices=delete_indices,
        toggle_indices=toggle_indices,
        promote_indices=promote_indices,
    )
    sorted_boundaries = tuple(b for b, _stem in new_boundaries)
    sorted_rejected = tuple(r for r, _stem in new_rejected)
    clips = rebuild_clips_from_boundaries(plan, sorted_boundaries)
    return Plan(
        tape=plan.tape,
        slug=plan.slug,
        stamp_box=plan.stamp_box,
        settings=plan.settings,
        boundaries=sorted_boundaries,
        rejected=sorted_rejected,
        clips=clips,
        tool_version=plan.tool_version,
        dropped=plan.dropped,
    )


def _atomic_write_bytes(target: Path, payload: bytes, *, prefix: str) -> None:
    """Write *payload* to *target* via temp file + fsync + os.replace; refuse symlinks."""
    if target.is_symlink():
        raise UsageError(f"{target} is a symlink; refusing to overwrite")
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=prefix, suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def remap_thumbnails_atomic(
    run_dir: Path,
    old_plan: Plan,
    new_plan: Plan,
    *,
    delete_indices: Sequence[int] = (),
    toggle_indices: Sequence[int] = (),
    promote_indices: Sequence[int] = (),
) -> None:
    """Atomically remap positional ``bNN`` / ``rNN`` thumbnail files to match *new_plan*."""
    thumbs_dir = run_dir / cs_report.THUMBS_DIR
    if not thumbs_dir.is_dir() or thumbs_dir.is_symlink():
        return
    new_boundaries, new_rejected = _plan_edit_items(
        old_plan,
        delete_indices=delete_indices,
        toggle_indices=toggle_indices,
        promote_indices=promote_indices,
    )
    # Read all source bytes into memory first so swaps/shifts never clobber an unread source.
    desired: dict[str, bytes] = {}
    pairs: list[tuple[str, str]] = [
        (f"b{idx:02d}", old_stem)
        for idx, (_b, old_stem) in enumerate(new_boundaries, start=1)
    ] + [
        (f"r{idx:02d}", old_stem)
        for idx, (_r, old_stem) in enumerate(new_rejected, start=1)
    ]
    for new_stem, old_stem in pairs:
        for side in ("before", "after"):
            src = thumbs_dir / f"{old_stem}_{side}.jpg"
            try:
                desired[f"{new_stem}_{side}.jpg"] = read_regular_bytes(
                    src, max_bytes=MAX_THUMB_BYTES
                )
            except (OSError, ValueError):
                continue
    for filename, payload in desired.items():
        _atomic_write_bytes(thumbs_dir / filename, payload, prefix=".thumb-")
    # Remove any old positional boundary/rejected thumbnails no longer referenced.
    old_names = {
        f"b{i:02d}_{side}.jpg"
        for i in range(1, len(old_plan.boundaries) + 1)
        for side in ("before", "after")
    } | {
        f"r{i:02d}_{side}.jpg"
        for i in range(1, len(old_plan.rejected) + 1)
        for side in ("before", "after")
    }
    for stale in old_names - set(desired):
        target = thumbs_dir / stale
        if target.exists() and not target.is_symlink():
            target.unlink(missing_ok=True)


def save_plan_atomic(plan_path: Path, plan: Plan) -> None:
    """Validate *plan* and atomically replace *plan_path* via ``os.replace``."""
    text = json.dumps(cs_plan.plan_to_doc(plan), indent=2, allow_nan=False) + "\n"
    cs_plan.plan_from_text(text)
    _atomic_write_bytes(plan_path, text.encode("utf-8"), prefix=".plan-")


def _read_thumb_data_uri(run_dir: Path, stem: str) -> str | None:
    """Read ``run_dir/thumbs/<stem>.jpg`` as a data URI, refusing symlinks or oversize."""
    thumbs_dir = run_dir / cs_report.THUMBS_DIR
    if thumbs_dir.is_symlink():
        return None
    path = thumbs_dir / f"{stem}.jpg"
    try:
        raw = read_regular_bytes(path, max_bytes=MAX_THUMB_BYTES)
    except (OSError, ValueError):
        return None
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _existing_thumb_relpaths(run_dir: Path, plan: Plan) -> dict[str, str]:
    """Map every present regular thumbnail stem to its relative ``thumbs/<stem>.jpg`` path."""
    thumbs_dir = run_dir / cs_report.THUMBS_DIR
    if thumbs_dir.is_symlink():
        return {}
    found: dict[str, str] = {}
    for stem, _t in cs_report.thumb_times(plan):
        path = thumbs_dir / f"{stem}.jpg"
        if path.is_file() and not path.is_symlink():
            found[stem] = f"{cs_report.THUMBS_DIR}/{path.name}"
    return found


def refresh_report_atomic(run_dir: Path, plan: Plan) -> Path:
    """Re-render ``report.html`` from *plan* and existing thumbs, replacing it atomically."""
    thumbs = _existing_thumb_relpaths(run_dir, plan)
    payload = cs_report.render_html(plan, thumbs).encode("utf-8")
    target = run_dir / cs_report.REPORT_NAME
    _atomic_write_bytes(target, payload, prefix=".report-")
    return target


def _has_clips_dir(run_dir: Path) -> bool:
    """Whether *run_dir* already holds a ``clips`` or ``clips-N`` output folder."""
    try:
        entries = list(run_dir.iterdir())
    except OSError:
        return False
    return any(p.is_dir() and _CLIPS_DIR_RE.match(p.name) for p in entries)


def load_review_state(run_dir: Path) -> dict[str, object]:
    """Load *run_dir*'s ``plan.json`` and thumbnails into a review-UI state dictionary."""
    if not run_dir.is_dir():
        raise InputError(f"{run_dir} is not a folder")
    plan = load_plan_safe(run_dir / "plan.json")
    boundaries = [
        {
            "index": i,
            "start": b.start,
            "end": b.end,
            "start_clock": cs_report.clock(b.start),
            "end_clock": cs_report.clock(b.end),
            "kind": b.kind,
            "confidence": b.confidence,
            "reason": b.reason,
            "thumb_before": _read_thumb_data_uri(run_dir, f"b{i + 1:02d}_before"),
            "thumb_after": _read_thumb_data_uri(run_dir, f"b{i + 1:02d}_after"),
        }
        for i, b in enumerate(plan.boundaries)
    ]
    rejected = [
        {
            "index": i,
            "t": r.t,
            "clock": cs_report.clock(r.t),
            "reason": r.reason,
            "thumb_before": _read_thumb_data_uri(run_dir, f"r{i + 1:02d}_before"),
            "thumb_after": _read_thumb_data_uri(run_dir, f"r{i + 1:02d}_after"),
        }
        for i, r in enumerate(plan.rejected)
    ]
    dropped = [
        {
            "index": i,
            "start": d.start,
            "end": d.end,
            "start_clock": cs_report.clock(d.start),
            "end_clock": cs_report.clock(d.end),
            "reason": d.reason,
        }
        for i, d in enumerate(plan.dropped)
    ]
    clips = [
        {
            "index": c.index,
            "start": c.start,
            "end": c.end,
            "duration": _round_time(c.end - c.start),
            "start_clock": cs_report.clock(c.start),
            "end_clock": cs_report.clock(c.end),
            "duration_clock": cs_report.clock(c.end - c.start),
            "trim_head": c.trim_head,
            "trim_tail": c.trim_tail,
            "flags": list(c.flags),
            "first_stamp": c.first_stamp,
        }
        for c in plan.clips
    ]
    return {
        "run_dir": str(run_dir),
        "slug": plan.slug,
        "tool_version": plan.tool_version,
        "tape": {
            "name": plan.tape.name,
            "size": plan.tape.size,
            "duration": plan.tape.duration,
            "duration_clock": cs_report.clock(plan.tape.duration),
        },
        "boundaries": boundaries,
        "rejected": rejected,
        "dropped": dropped,
        "clips": clips,
        "has_clips_dir": _has_clips_dir(run_dir),
    }
