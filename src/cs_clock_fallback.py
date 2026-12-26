"""Direct-OCR fallback for contiguous unreadable stretches and collision-free scratch OCR.

When template decoding leaves contiguous stretches of on-screen crops unreadable (for
example, a clip carrying a digit absent from the bootstrap sample), this module samples
indices across those stretches within a bounded budget and runs a direct OCR pass into a
dedicated scratch subdirectory so exclusive file opens never collide.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path

import numpy as np

import cs_bits
import cs_bootstrap
import cs_glyphs
from cs_stamp import DateOrder, LineKind, parse_line

#: Minimum contiguous unreadable on-screen crops to trigger direct OCR fallback.
FALLBACK_MIN_RUN = 3
#: Maximum on-screen crops sent to direct OCR across all unreadable stretches.
FALLBACK_MAX = 400

Ocr = Callable[[Sequence[np.ndarray]], list[str]]


def unreadable_runs(
    decoded: Sequence[Sequence[str | None]],
    kinds: Sequence[LineKind | None],
    *,
    min_run: int = FALLBACK_MIN_RUN,
) -> list[tuple[int, int]]:
    """Contiguous [start, end) runs of unreadable crops with length >= `min_run`.

    A crop is unreadable when any line with a non-None kind decoded as None.
    """
    active = [line for line, kind in enumerate(kinds) if kind is not None]
    if not active:
        return []
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for k, lines in enumerate(decoded):
        bad = any(lines[line] is None for line in active)
        if bad and start is None:
            start = k
        elif not bad and start is not None:
            if k - start >= min_run:
                runs.append((start, k))
            start = None
    if start is not None and len(decoded) - start >= min_run:
        runs.append((start, len(decoded)))
    return runs


def sample_unreadable(
    runs: Sequence[tuple[int, int]],
    limit: int = FALLBACK_MAX,
    *,
    skip: Collection[int] = (),
) -> list[int]:
    """Up to `limit` sorted crop indices spread evenly across `runs`, excluding `skip`.

    Indices in `skip` (such as crops already read during bootstrap) are excluded from the
    candidate pool without splitting the underlying contiguous runs. When there are more
    non-empty runs than `limit`, runs are sampled evenly and each chosen run contributes
    its midpoint candidate. Otherwise every non-empty run gets at least one sample and
    the remaining budget is distributed proportionally to each run's remaining length.
    """
    if not runs or limit <= 0:
        return []
    excluded = set(skip)
    candidates = [
        pool
        for start, end in runs
        if (pool := [k for k in range(start, end) if k not in excluded])
    ]
    if not candidates:
        return []
    total = sum(len(pool) for pool in candidates)
    if total <= limit:
        return [k for pool in candidates for k in pool]
    if len(candidates) >= limit:
        chosen = cs_bootstrap.sample_indices(len(candidates), limit)
        return [candidates[r][len(candidates[r]) // 2] for r in chosen]
    counts = [1] * len(candidates)
    rem = limit - len(candidates)
    caps = [len(pool) - 1 for pool in candidates]
    total_cap = sum(caps)
    for r, cap in enumerate(caps):
        extra = min(cap, int(rem * cap / total_cap))
        counts[r] += extra
    leftover = limit - sum(counts)
    by_slack = sorted(
        range(len(candidates)), key=lambda r: (-(caps[r] - (counts[r] - 1)), r)
    )
    for r in by_slack[:leftover]:
        counts[r] += 1
    picked: list[int] = []
    for pool, n in zip(candidates, counts, strict=True):
        if n == 1:
            picked.append(pool[len(pool) // 2])
        else:
            picked.extend(
                pool[offset] for offset in cs_bootstrap.sample_indices(len(pool), n)
            )
    return picked


def _parses_kind(text: str, kind: LineKind, order: DateOrder) -> bool:
    """Whether `text` yields a valid day (for date) or clock (for time)."""
    parsed = parse_line(text, kind, order)
    return parsed.day is not None if kind == "date" else parsed.clock is not None


def ocr_reads(
    ocr: Ocr,
    grays: Sequence[np.ndarray],
    spans: Sequence[tuple[int, int]],
    level: float,
) -> list[tuple[str, ...]]:
    """OCR of every line of each crop, read in one call, grouped back per crop.

    Each line's picture is made as the OCR reads it, so the pictures are never all held
    at once.
    """
    n = len(spans)
    images = cs_bits.Lazy(
        len(grays) * n,
        lambda k: cs_bootstrap.ocr_image(
            cs_glyphs.row_blend(grays[k // n]), spans[k % n], level
        ),
    )
    texts = ocr(images)
    return [tuple(texts[k * n : (k + 1) * n]) for k in range(len(grays))]


def _merge_read(
    lines: list[str | None],
    read: Sequence[str],
    kinds: Sequence[LineKind | None],
    order: DateOrder,
) -> None:
    """Fill None lines in `lines` from `read` wherever `read` parses cleanly."""
    for line, kind in enumerate(kinds):
        if (
            kind is not None
            and lines[line] is None
            and line < len(read)
            and _parses_kind(read[line], kind, order)
        ):
            lines[line] = read[line]


def fill_unreadable(
    decoded: list[list[str | None]],
    on: Sequence[int],
    grays: Sequence[np.ndarray],
    spans: Sequence[tuple[int, int]],
    level: float,
    kinds: Sequence[LineKind | None],
    order: DateOrder,
    ocr: Ocr,
    *,
    skip: Collection[int] = (),
    existing_reads: Mapping[int, Sequence[str]] | None = None,
    limit: int = FALLBACK_MAX,
) -> int:
    """Fill unreadable stretches in `decoded` via direct OCR; return crops sampled.

    Any index inside an unreadable run that is already present in `existing_reads` has
    its cleanly parsing lines merged directly without re-running OCR; `skip` prevents
    already-OCR'd crops from being selected for the fallback pass.
    """
    runs = unreadable_runs(decoded, kinds)
    if existing_reads:
        for start, end in runs:
            for k in range(start, end):
                if (existing := existing_reads.get(k)) is not None:
                    _merge_read(decoded[k], existing, kinds, order)
    picked = sample_unreadable(runs, limit=limit, skip=skip)
    if not picked:
        return 0
    reads = ocr_reads(ocr, [grays[on[k]] for k in picked], spans, level)
    for k, read in zip(picked, reads, strict=True):
        _merge_read(decoded[k], read, kinds, order)
    return len(picked)


#: Number of contiguous windows scanned when global recurrence finds no steady pixels.
STEADY_WINDOWS = 10
#: Minimum crops in a window so tiny tails cannot turn single-frame noise into steady ink.
STEADY_WINDOW_MIN = 4


def window_steady(
    packed: Sequence[np.ndarray],
    *,
    min_share: float,
    windows: int = STEADY_WINDOWS,
) -> np.ndarray:
    """Union of pixels steady in at least one contiguous tape window.

    Used when a stamp appears on less than `RECUR_MIN` of a tape so global recurrence
    is empty, while a localized segment still holds a clear steady stamp.
    """
    n = len(packed)
    shape = packed[0].shape
    steady = np.zeros(shape, dtype=bool)
    step = max(STEADY_WINDOW_MIN, n // windows)
    for start in range(0, n, step):
        end = min(n, start + step)
        size = end - start
        if size < STEADY_WINDOW_MIN:
            continue
        count = np.zeros(shape, dtype=np.uint32)
        for i in range(start, end):
            count += packed[i]
        steady |= (count / size) >= min_share
    return steady


class ScratchOcr:
    """Routes each OCR call into its own scratch folder so exclusive opens never collide.

    Call 0 writes into `root` directly (matching the single-pass layout); call 1 writes
    into `root / "fallback"`; any later call writes into `root / f"fallback_{n}"`.
    """

    def __init__(
        self,
        root: Path,
        runner: Callable[[Path, Sequence[np.ndarray]], list[str]],
    ) -> None:
        """Create a scratch-routing OCR wrapper rooted at `root`."""
        self._root = root
        self._runner = runner
        self._calls = 0

    def __call__(self, images: Sequence[np.ndarray]) -> list[str]:
        """Run the underlying OCR in a fresh scratch folder for this call."""
        if self._calls == 0:
            target = self._root
        elif self._calls == 1:
            target = self._root / "fallback"
        else:
            target = self._root / f"fallback_{self._calls}"
        self._calls += 1
        target.mkdir(parents=True, exist_ok=True)
        return self._runner(target, images)
