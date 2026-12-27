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
    """Seconds of junk of any kind at the span's start, at most `cap`.

    When `scan_window` is True (the span abuts a gap or leading junk), scans the full
    `cap` window inward without stopping on `None` samples, trimming past the farthest
    junk sample in the transition window.
    """
    trim = 0.0
    i = bisect_left(times, start)
    if scan_window:
        limit = min(end, _round(start + cap))
        while i < len(samples) and samples[i].t < limit:
            if samples[i].kind is not None:
                trim = _round(samples[i].t + step - start)
            i += 1
        return min(trim, cap)
    while (
        i < len(samples)
        and samples[i].t < end
        and samples[i].kind is not None
        and trim < cap
    ):
        trim = _round(samples[i].t + step - start)
        i += 1
    return min(trim, cap)


def _tail_trim(
    samples: Sequence[JunkSample],
    times: Sequence[float],
    start: float,
    end: float,
    cap: float,
    *,
    scan_window: bool = False,
) -> float:
    """Seconds of junk of any kind at the span's end, at most `cap`.

    When `scan_window` is True (the span abuts a gap or trailing junk), scans the full
    `cap` window inward without stopping on `None` samples, trimming past the farthest
    junk sample in the transition window.
    """
    trim = 0.0
    i = bisect_left(times, end) - 1
    if scan_window:
        floor = max(start, _round(end - cap))
        while i >= 0 and samples[i].t >= floor:
            if samples[i].kind is not None:
                trim = _round(end - samples[i].t)
            i -= 1
        return min(trim, cap)
    while (
        i >= 0 and samples[i].t >= start and samples[i].kind is not None and trim < cap
    ):
        trim = _round(end - samples[i].t)
        i -= 1
    return min(trim, cap)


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
