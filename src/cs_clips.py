"""The clips stage of the boundary rules: content spans in, trimmed and numbered clips out.

Pure: no IO, no clock, no randomness. `cs_decide` calls it once the boundaries are found,
passing plain values: the content's edges, the gaps, the split points, the junk samples
and the stable readings. It reads its thresholds through `ClipsConfig`, so this module
need not import `cs_decide` back.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Collection, Sequence
from itertools import pairwise
from typing import Protocol

import cs_days
from cs_types import Clip, ClockReading, Dropped, JunkSample

#: The flag a clip under `short_clip_s` carries.
SHORT_FLAG = "short"
#: Every flag camsplit writes on a clip: all a plan may hold, since a flag reaches
#: splits.csv, where free text could be a spreadsheet formula.
CLIP_FLAGS = (SHORT_FLAG,)
#: A clip shorter than `short_clip_s` with at least this junk share is dropped.
SHORT_JUNK_SHARE_MIN = 0.20
Span = tuple[float, float]
Readings = Sequence[ClockReading]


class ClipsConfig(Protocol):
    """The `DecideConfig` fields the clips stage reads."""

    @property
    def edge_cap_s(self) -> float:
        """The most junk trimmed off either end of a clip."""

    @property
    def short_clip_s(self) -> float:
        """A clip shorter than this is flagged short."""

    @property
    def min_clip_s(self) -> float | None:
        """A span shorter than this is dropped, not a clip; None drops none."""


def _round(t: float) -> float:
    """A computed time, rounded to the precision `cs_decide` shares."""
    return round(t, cs_days.TIME_DECIMALS)


def junk_edges(
    content: Span, gaps: Sequence[Span], duration: float
) -> frozenset[float]:
    """Boundary timestamps abutting a gap or leading/trailing junk run."""
    edges = {t for gap in gaps for t in gap}
    if content[0] > 0.0:
        edges.add(content[0])
    if content[1] < duration:
        edges.add(content[1])
    return frozenset(edges)


def content_spans(
    content: Span, gaps: Sequence[Span], points: Sequence[float]
) -> list[Span]:
    """Content between the leading and trailing junk, minus the gaps, split at every point.

    `content` is where the content begins and ends; `gaps` are in time order.
    """
    edges = [content[0]]
    for start, end in gaps:
        edges += [start, end]
    edges.append(content[1])
    spans: list[tuple[float, float]] = []
    for start, end in zip(edges[::2], edges[1::2], strict=True):
        cuts = sorted(p for p in points if start < p < end)
        bounds = [start, *cuts, end]
        spans += [(a, b) for a, b in pairwise(bounds) if a < b]
    return spans


def _head_trim(
    samples: Sequence[JunkSample],
    times: Sequence[float],
    start: float,
    end: float,
    step: float,
    cap: float,
    *,
    scan_window: bool = False,
) -> float:
    """Seconds of junk of any kind at the span's start.

    When `scan_window` is True (the span abuts a gap or leading junk), scans up to `cap`
    inward without stopping on `None` samples; once inside contiguous junk, trimming
    continues through the entire contiguous junk run without stopping at `cap`.
    """
    trim = 0.0
    i = bisect_left(times, start)
    span_len = _round(end - start)
    if scan_window:
        limit = min(end, _round(start + cap))
        last_junk: int | None = None
        while i < len(samples) and samples[i].t < limit:
            if samples[i].kind is not None:
                trim = _round(samples[i].t + step - start)
                last_junk = i
            i += 1
        if last_junk is not None:
            j = last_junk + 1
            while (
                j < len(samples) and samples[j].t < end and samples[j].kind is not None
            ):
                trim = _round(samples[j].t + step - start)
                j += 1
        return min(trim, span_len)
    while i < len(samples) and samples[i].t < end and samples[i].kind is not None:
        trim = _round(samples[i].t + step - start)
        i += 1
    return min(trim, span_len)


def _tail_trim(
    samples: Sequence[JunkSample],
    times: Sequence[float],
    start: float,
    end: float,
    cap: float,
    *,
    scan_window: bool = False,
) -> float:
    """Seconds of junk of any kind at the span's end.

    When `scan_window` is True (the span abuts a gap or trailing junk), scans up to `cap`
    inward without stopping on `None` samples; once inside contiguous junk, trimming
    continues through the entire contiguous junk run without stopping at `cap`.
    """
    trim = 0.0
    i = bisect_left(times, end) - 1
    span_len = _round(end - start)
    if scan_window:
        floor = max(start, _round(end - cap))
        last_junk: int | None = None
        while i >= 0 and samples[i].t >= floor:
            if samples[i].kind is not None:
                trim = _round(end - samples[i].t)
                last_junk = i
            i -= 1
        if last_junk is not None:
            j = last_junk - 1
            while j >= 0 and samples[j].t >= start and samples[j].kind is not None:
                trim = _round(end - samples[j].t)
                j -= 1
        return min(trim, span_len)
    while i >= 0 and samples[i].t >= start and samples[i].kind is not None:
        trim = _round(end - samples[i].t)
        i -= 1
    return min(trim, span_len)


def _can_guard(span_len: float, step: float, floor: float) -> bool:
    """True when removing `step` from `span_len` stays positive and at or above `floor`."""
    after = _round(span_len - step)
    return after > 0.0 and after >= floor


def _guard_trim(
    head: float,
    tail: float,
    start: float,
    end: float,
    step: float,
    *,
    guard_head: bool,
    guard_tail: bool,
    min_clip_s: float | None,
) -> tuple[float, float]:
    """Add one sample step of edge guard where a span abuts or was trimmed of junk.

    Never shrinks a span below `min_clip_s` (or to zero when `min_clip_s` is None/0), so a
    valid clip is not dropped by the guard step alone.
    """
    floor = min_clip_s if min_clip_s is not None and min_clip_s > 0.0 else 0.0
    span_len = _round(end - start - head - tail)
    if guard_head and _can_guard(span_len, step, floor):
        head = _round(head + step)
        span_len = _round(span_len - step)
    if guard_tail and _can_guard(span_len, step, floor):
        tail = _round(tail + step)
    return head, tail


def _junk_counts(
    samples: Sequence[JunkSample], times: Sequence[float], lo: float, hi: float
) -> tuple[int, int]:
    """Return `(junk_count, total_count)` for samples with `lo <= t < hi`."""
    start_i = bisect_left(times, lo)
    end_i = bisect_left(times, hi)
    total = end_i - start_i
    junk_count = sum(1 for s in samples[start_i:end_i] if s.kind is not None)
    return junk_count, total


def make_clips(
    spans: Sequence[Span],
    junk: Sequence[JunkSample],
    step: float,
    stable: tuple[Readings, Readings],
    cfg: ClipsConfig,
    junk_edges: Collection[float] = frozenset(),
) -> tuple[list[Clip], list[Dropped]]:
    """Trim each span's edges, flag the short ones, number the rest.

    A span under `min_clip_s`, or under `short_clip_s` with at least
    `SHORT_JUNK_SHARE_MIN` junk samples, is not a clip but is never silent: it comes back
    as a Dropped record. A span trimmed to nothing has no length to report.
    `junk` is every sample's classification, `step` the sampler's, `stable` the stable
    clock readings and stable days (which give each clip its first stamp), and
    `junk_edges` the boundary timestamps abutting a gap or leading/trailing junk.
    """
    samples = sorted(junk, key=lambda s: s.t)
    times = [s.t for s in samples]
    clips: list[Clip] = []
    dropped: list[Dropped] = []
    for start, end in spans:
        head = _head_trim(
            samples,
            times,
            start,
            end,
            step,
            cfg.edge_cap_s,
            scan_window=start in junk_edges,
        )
        tail = _tail_trim(
            samples,
            times,
            _round(start + head),
            end,
            cfg.edge_cap_s,
            scan_window=end in junk_edges,
        )
        head, tail = _guard_trim(
            head,
            tail,
            start,
            end,
            step,
            guard_head=start in junk_edges or head > 0.0,
            guard_tail=end in junk_edges or tail > 0.0,
            min_clip_s=cfg.min_clip_s,
        )
        # Clamped so rounding never pushes a clip past an unrounded edge such as the duration.
        lo, hi = max(start, _round(start + head)), min(end, _round(end - tail))
        length = hi - lo
        if length <= 0:
            continue
        if cfg.min_clip_s is not None and length < cfg.min_clip_s:
            dropped.append(Dropped(lo, hi, _dropped_reason(length, cfg.min_clip_s)))
            continue
        if length < cfg.short_clip_s:
            junk_count, total = _junk_counts(samples, times, lo, hi)
            if total > 0 and junk_count / total >= SHORT_JUNK_SHARE_MIN:
                dropped.append(
                    Dropped(lo, hi, _junk_dropped_reason(length, junk_count, total))
                )
                continue
        flags = (SHORT_FLAG,) if length < cfg.short_clip_s else ()
        stamp = cs_days.first_stamp(*stable, lo, hi)
        clips.append(Clip(len(clips) + 1, lo, hi, head, tail, flags, stamp))
    return clips, dropped


def _dropped_reason(length: float, min_clip_s: float) -> str:
    """The reason text of a span dropped for being `length` seconds under `min_clip_s`."""
    return f"{length:.1f} s long, under --min-clip {min_clip_s:g} s"


def _junk_dropped_reason(length: float, junk_count: int, total: int) -> str:
    """The reason text of a short span dropped for being junk-heavy."""
    pct = round(100.0 * junk_count / total)
    return f"{length:.1f} s long with {pct}% junk"
