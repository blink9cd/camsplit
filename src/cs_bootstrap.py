"""Label a tape's stamp cells from OCR, so cs_glyphs can learn the tape's own glyphs.

Pure: no I/O. The clock reader (cs_clock) picks up to BOOTSTRAP_MAX on-screen crops with
`sample_indices`, turns each text line into the picture OCR reads best with `ocr_image`,
and hands the reads back here. `line_kinds` decides which line is the date and which the
clock, `bootstrap_set` aligns each read's parsing substring to the line's inked cells,
and `fallback_reasons` says whether there are enough labels to train on. After a first
decode, `retrain_set` keeps the lines a neighboring crop confirms. Every value here was
measured on four of the owner's tapes.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import time

import cv2
import numpy as np

import cs_decide
import cs_glyphs
from cs_stamp import DateOrder, LineKind, clean_ocr, line_match, parse_line

#: At most this many on-screen crops are read by OCR to label cells.
BOOTSTRAP_MAX = 1500
#: A character with fewer labels than this cannot form a template cluster (the same
#: minimum as cs_glyphs' clusters), so a line holding it cannot be decoded; and a line
#: kind with fewer trainable labeled lines than this sends the reader to the OCR reads.
MIN_LABELS = cs_glyphs.CLUSTER_MIN_MEMBERS
#: A secondary line needs at least this share of the strongest line's parse count
#: (and at least MIN_LABELS) to be given a kind, ignoring rare stray parses on noise lines.
LINE_KIND_MIN_SHARE = 0.02
#: OCR line pictures: scaled up this much (cubic), blurred by this sigma, then banded.
OCR_SCALE = 3
OCR_BLUR_SIGMA = 1.5
#: Rows of the crop kept above and below a line's span, before scaling.
OCR_LINE_PAD = 2
#: White pixels added around each OCR picture: OCR misses text touching the edge.
OCR_BORDER = 20
#: Two neighboring clock readings agree when their clocks differ by their crops' time
#: apart within this: the tolerance the decision rules already allow a stable clock.
AGREE_TOLERANCE_S = cs_decide.DecideConfig.stable_tolerance_s

_INK, _PAPER = 0, 255
_KINDS: tuple[LineKind, ...] = ("date", "time")
_SECONDS_PER_MINUTE = 60
_SECONDS_PER_HOUR = 3600


@dataclass(frozen=True)
class TrainingSet:
    """Labeled cells as cs_glyphs.train takes them: each cell, its label, its position.

    `lines` holds each labeled line once, as (its crop's index in the crops given, its
    line index, its labels joined, one character per cell).
    """

    cells: tuple[np.ndarray, ...]
    labels: tuple[str, ...]
    positions: tuple[tuple[int, int], ...]
    lines: tuple[tuple[int, int, str], ...] = ()


def sample_indices(count: int, limit: int = BOOTSTRAP_MAX) -> list[int]:
    """Up to `limit` indices spread evenly over `count` items, first and last included."""
    if count <= limit:
        return list(range(count))
    return [round(i * (count - 1) / (limit - 1)) for i in range(limit)]


def ocr_image(blended: np.ndarray, span: tuple[int, int], level: float) -> np.ndarray:
    """One line of a row-blended crop as OCR reads it best: black ink on white, uint8.

    The line's rows, padded by OCR_LINE_PAD inside the crop, are scaled by OCR_SCALE
    (cubic) and blurred by OCR_BLUR_SIGMA before banding at the stamp's level, which
    smooths the cell grid's jagged edges; OCR_BORDER white pixels frame the result.
    """
    top = max(0, span[0] - OCR_LINE_PAD)
    line = np.asarray(blended[top : span[1] + OCR_LINE_PAD], np.float32)
    scaled = cv2.resize(
        line, None, fx=OCR_SCALE, fy=OCR_SCALE, interpolation=cv2.INTER_CUBIC
    )
    soft = cv2.GaussianBlur(scaled, (0, 0), OCR_BLUR_SIGMA)
    picture = np.where(cs_glyphs.band_mask(soft, level), _INK, _PAPER).astype(np.uint8)
    return np.pad(picture, OCR_BORDER, constant_values=_PAPER)


# fuzz-target
def matched_text(text: str, kind: LineKind, order: DateOrder) -> str | None:
    """The cleaned substring of an OCR line that parses as `kind`, or None; never raises.

    A clock must be full, with seconds and AM/PM: a shorter one cannot label a time
    line's every cell. The text is cleaned the way the parser reads it, so a label is the
    character the stamp meant ("3:S1" labels a 5).
    """
    found = line_match(text, kind, order, full_clock=True)
    if found is None:
        return None
    start, end = found[1]
    return clean_ocr(text)[start:end].strip() or None


def _kind_of(text: str, order: DateOrder) -> LineKind | None:
    """The kind an OCR line parses as, the date tried first, or None."""
    return next((k for k in _KINDS if matched_text(text, k, order) is not None), None)


def line_kinds(
    reads: Sequence[Sequence[str]], lines: int, order: DateOrder
) -> tuple[LineKind | None, ...]:
    """Each of the stamp's `lines` lines' kind: the majority over the reads that parse.

    Only reads with exactly `lines` lines vote. When any line has at least MIN_LABELS
    parses, stray lines with fewer than max(MIN_LABELS, int(best * LINE_KIND_MIN_SHARE))
    parses are ignored. At most one line keeps each kind (the one with the most votes,
    ties to the earlier line).
    """
    votes = [Counter[LineKind]() for _ in range(lines)]
    for read in reads:
        if len(read) != lines:
            continue
        for vote, text in zip(votes, read, strict=True):
            kind = _kind_of(text, order)
            if kind is not None:
                vote[kind] += 1
    top: list[tuple[LineKind, int] | None] = [
        vote.most_common(1)[0] if vote else None for vote in votes
    ]
    best_count = max((item[1] for item in top if item is not None), default=0)
    floor = (
        max(MIN_LABELS, int(best_count * LINE_KIND_MIN_SHARE))
        if best_count >= MIN_LABELS
        else 1
    )
    best_for: dict[LineKind, tuple[int, int]] = {}
    for idx, item in enumerate(top):
        if item is None or item[1] < floor:
            continue
        kind, count = item
        prev = best_for.get(kind)
        if prev is None or count > prev[1]:
            best_for[kind] = (idx, count)
    winners = {idx: kind for kind, (idx, _) in best_for.items()}
    return tuple(winners.get(idx) for idx in range(lines))


def cell_labels(cells: np.ndarray, text: str) -> list[str] | None:
    """The text's characters on the line's inked cells, blank elsewhere; None on a mismatch.

    A cell is inked at cs_glyphs.INK_MIN mean ink. The text's spaces are dropped: only
    when its characters and the inked cells are equal in number is the alignment trusted.
    """
    chars = [ch for ch in text if ch != cs_glyphs.BLANK]
    inked = [j for j, cell in enumerate(cells) if np.mean(cell) >= cs_glyphs.INK_MIN]
    if len(chars) != len(inked):
        return None
    labels = [cs_glyphs.BLANK] * len(cells)
    for ch, j in zip(chars, inked, strict=True):
        labels[j] = ch
    return labels


class _Collector:
    """Gathers labeled lines into a TrainingSet."""

    def __init__(self) -> None:
        self.cells: list[np.ndarray] = []
        self.labels: list[str] = []
        self.positions: list[tuple[int, int]] = []
        self.lines: list[tuple[int, int, str]] = []

    def add(
        self, crop: int, line: int, cells: np.ndarray, labels: Sequence[str]
    ) -> None:
        """One line of crop `crop`: its cells with their labels, at (line, cell) positions."""
        self.cells.extend(cells[j] for j in range(len(labels)))
        self.labels.extend(labels)
        self.positions.extend((line, j) for j in range(len(labels)))
        self.lines.append((crop, line, "".join(labels)))

    def result(self) -> TrainingSet:
        """Everything added, as a TrainingSet."""
        return TrainingSet(
            tuple(self.cells),
            tuple(self.labels),
            tuple(self.positions),
            tuple(self.lines),
        )


def bootstrap_set(
    crops: Sequence[Sequence[np.ndarray]],
    reads: Sequence[Sequence[str]],
    kinds: Sequence[LineKind | None],
    order: DateOrder,
) -> TrainingSet:
    """Labeled cells from OCR reads: `crops[i][line]` is a line's cells, `reads[i]` its read.

    A line is labeled when it has a kind, its read has that line, the read parses as the
    kind, and the parsing substring's characters match its inked cells in number.
    """
    found = _Collector()
    for crop, (cells_of, read) in enumerate(zip(crops, reads, strict=True)):
        for line, (cells, kind) in enumerate(zip(cells_of, kinds, strict=True)):
            if kind is None or line >= len(read):
                continue
            text = matched_text(read[line], kind, order)
            labels = None if text is None else cell_labels(cells, text)
            if labels is not None:
                found.add(crop, line, cells, labels)
    return found.result()


def untrained(labels: Sequence[str]) -> tuple[str, ...]:
    """The non-blank characters with fewer than MIN_LABELS labels, in sorted order."""
    counts = Counter(ch for ch in labels if ch != cs_glyphs.BLANK)
    return tuple(sorted(ch for ch, n in counts.items() if n < MIN_LABELS))


def pinned_lines(
    boot: TrainingSet, extra_untrained: Collection[str] = ()
) -> dict[tuple[int, int], str]:
    """The labeled lines holding an untrained character, by (crop, line): their labels.

    No template can read such a character, so its line keeps the OCR read's labels,
    one character per cell, rather than decoding as a lookalike. `extra_untrained`
    names any additional characters that failed template training (e.g. purity-dropped).
    """
    short = set(untrained(boot.labels)) | set(extra_untrained)
    return {
        (crop, line): chars for crop, line, chars in boot.lines if short & set(chars)
    }


def fallback_reasons(
    boot: TrainingSet, kinds: Sequence[LineKind | None]
) -> tuple[str, ...]:
    """Why the bootstrap is too thin to train on; empty when templates can be trained.

    A labeled line is trainable when every character on it has MIN_LABELS labels. Each
    line with a kind needs MIN_LABELS trainable lines, and some line must have a kind.
    """
    if all(kind is None for kind in kinds):
        return ("no line parses",)
    short = set(untrained(boot.labels))
    trainable = Counter(line for _, line, chars in boot.lines if not short & set(chars))
    return tuple(
        f"line {line + 1} ({kind})"
        for line, kind in enumerate(kinds)
        if kind is not None and trainable[line] < MIN_LABELS
    )


def clock_seconds(clock: time) -> int:
    """A clock time as seconds since midnight."""
    return (
        clock.hour * _SECONDS_PER_HOUR
        + clock.minute * _SECONDS_PER_MINUTE
        + clock.second
    )


def agrees(
    text: str | None,
    kind: LineKind,
    times: tuple[float, float],
    neighbor: str | None,
    order: DateOrder,
) -> bool:
    """Whether a decoded line agrees with a neighboring crop's same line.

    `times` is (this crop's t, the neighbor's t). Equal text agrees; for a time line, so
    do clocks that differ by the crops' time apart within AGREE_TOLERANCE_S.
    """
    if text is None or neighbor is None:
        return False
    if text == neighbor:
        return True
    if kind != "time":
        return False
    mine, theirs = (
        parse_line(text, kind, order).clock,
        parse_line(neighbor, kind, order).clock,
    )
    if mine is None or theirs is None:
        return False
    drift = clock_seconds(mine) - clock_seconds(theirs) - (times[0] - times[1])
    return abs(drift) <= AGREE_TOLERANCE_S


def _neighbor_agrees(
    times: Sequence[float],
    texts: Sequence[str | None],
    i: int,
    kind: LineKind,
    order: DateOrder,
) -> bool:
    """Whether crop i's line agrees with the same line of the crop before or after it."""
    return any(
        agrees(texts[i], kind, (times[i], times[j]), texts[j], order)
        for j in (i - 1, i + 1)
        if 0 <= j < len(texts)
    )


def combine_training(first: TrainingSet, second: TrainingSet) -> TrainingSet:
    """Combine two TrainingSets, preserving all cells, labels, positions, and lines."""
    return TrainingSet(
        first.cells + second.cells,
        first.labels + second.labels,
        first.positions + second.positions,
        first.lines + second.lines,
    )


def retrain_set(
    times: Sequence[float],
    crops: Sequence[Sequence[np.ndarray]],
    decoded: Sequence[Sequence[str | None]],
    kinds: Sequence[LineKind | None],
    order: DateOrder,
) -> TrainingSet:
    """Labeled cells from decoded lines a neighbor confirms; one label per cell.

    `decoded[i][line]` is the decoded text of crop i's line, one character per cell,
    None when void. Lines compare with their blank edge cells stripped.
    """
    found = _Collector()
    for line, kind in enumerate(kinds):
        if kind is None:
            continue
        raw = [lines[line] for lines in decoded]
        texts = [None if t is None else t.strip() for t in raw]
        for i, text in enumerate(raw):
            if text is not None and _neighbor_agrees(times, texts, i, kind, order):
                found.add(i, line, crops[i][line], text)
    return found.result()
