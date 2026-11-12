"""Read a fixed-pitch camcorder stamp by its glyph shapes: the reader's pure core, no I/O.

The stamp's character generator draws every glyph in a cell of one fixed pitch, so a stamp
box is cut into cells and each cell is matched against templates learned from the tape
itself. The pipeline, per tape: `row_blend` then `band_mask` on each crop, `on_screen` to
keep crops showing the stamp, `line_spans` for the text lines, `align_shifts` and
`shift_mask` for sideways drift, `joint_pitch` once, `line_phase` per line, `line_cells`
per crop and line. `train` learns templates from labeled cells (the caller's bootstrap
labels, one character per cell, a space for blank), and `decode_line` reads a line back.
Every value here was measured on four of the owner's tapes.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy as np

#: Ink is gray in [level - BAND_BELOW, level + BAND_ABOVE]: the stamp's own luma band,
#: which reads a gray stamp a fixed white threshold misses.
BAND_BELOW = 40.0
BAND_ABOVE = 25.0
#: A crop shows the stamp when its mask lights this share of the steady stroke pixels.
ON_SCREEN_SHARE = 0.5
#: A text row: the mean mask's row ink at least this share of the brightest row.
LINE_ROW_SHARE = 0.35
#: Dips of up to this many unlit rows inside a line are bridged (a dot's rows, combing).
LINE_BRIDGE_ROWS = 2
#: A text line is at least this many rows tall.
LINE_MIN_ROWS = 8
#: A bar font's uprights light far fewer pixels than its bars, so a short run of bar
#: rows can sit apart from its line across rows of uprights alone. A run under
#: LINE_MIN_ROWS joins a run next to it across at most LINE_MIN_ROWS rows when every
#: row between holds at least this share of the brightest row, half the text-row share;
#: joined one at a time, two runs of LINE_MIN_ROWS or more are two lines and never join.
LINE_UPRIGHT_SHARE = LINE_ROW_SHARE / 2
#: Sideways drift is searched over lags in [-ALIGN_MAX_LAG, ALIGN_MAX_LAG] px.
ALIGN_MAX_LAG = 16
#: Rounds of re-aligning every profile to the mean of the aligned profiles.
ALIGN_ITERATIONS = 3
#: The candidate pitches, in px.
PITCH_MIN = 14.0
PITCH_MAX = 40.0
PITCH_STEP = 0.25
#: The pitch is the peak of the highest-pitch run of pitches within this share of the
#: best alignment (each harmonic forms its own run): half and a third of the true pitch
#: align just as well, so the highest run is the true pitch's.
PITCH_NEAR_BEST = 0.9
#: A glyph is a run of at least GLYPH_MIN_COLUMNS columns, each with at least
#: GLYPH_MIN_ROWS lit rows; its center is the run's middle.
GLYPH_MIN_ROWS = 2
GLYPH_MIN_COLUMNS = 2
#: An edge cell is kept when it overlaps the box by at least this share of a pitch.
EDGE_OVERLAP_SHARE = 0.5
#: Spherical k-means: one seed per label's mean plus this many sampled cells.
EXTRA_SEEDS = 40
KMEANS_ITERATIONS = 15
#: A cluster with fewer members is dropped rather than trusted as a template.
CLUSTER_MIN_MEMBERS = 3
#: A position allows a character class seen there in at least this share of its labels.
CLASS_MIN_SHARE = 0.02
#: A cell with less mean ink than this is empty.
INK_MIN = 0.025
#: A best correlation under this is no match.
SCORE_MIN = 0.3
#: A line that does not parse tries its this-many lowest-margin cells at their runner-up,
#: up to REPAIR_MAX_SWAPS of them at once.
REPAIR_CELLS = 4
REPAIR_MAX_SWAPS = 2

BLANK = " "
UNREADABLE = "?"
_BLANK_CLASS = "blank"
_NAMED_CLASSES = {":": "colon", ".": "dot", BLANK: _BLANK_CLASS}
# Keeps an all-zero vector at zero instead of dividing by zero.
_UNIT_EPS = 1e-6


@dataclass(frozen=True)
class GlyphModel:
    """Templates learned from one tape, and which character classes each cell may hold.

    `templates` holds one zero-mean unit row per template, a flattened cell of `shape`;
    `labels[k]` names row k (several rows may share a label). `allowed` maps a
    (line, cell) position to the classes `char_class` names that were seen there.
    """

    templates: np.ndarray
    labels: tuple[str, ...]
    allowed: Mapping[tuple[int, int], frozenset[str]]
    shape: tuple[int, int]


def row_blend(gray: np.ndarray) -> np.ndarray:
    """Average each row with the next, which removes interlace combing; the last row stays."""
    out = np.asarray(gray, np.float32).copy()
    out[:-1] = (out[:-1] + out[1:]) / 2
    return out


def band_mask(gray: np.ndarray, level: float) -> np.ndarray:
    """True where the gray lies in the stamp's ink band around its stroke level."""
    return np.asarray((gray >= level - BAND_BELOW) & (gray <= level + BAND_ABOVE))


def on_screen(mask: np.ndarray, steady: np.ndarray) -> bool:
    """Whether the mask lights at least ON_SCREEN_SHARE of the steady stroke pixels.

    `steady` is coerced to bool, so any nonzero value marks a stroke pixel.
    """
    steady = np.asarray(steady, bool)
    total = int(np.count_nonzero(steady))
    if total == 0:
        return False
    return int(np.count_nonzero(mask & steady)) >= ON_SCREEN_SHARE * total


def _runs(flags: Sequence[bool] | np.ndarray) -> list[tuple[int, int]]:
    """The [start, end) runs of True."""
    padded = np.concatenate([[False], np.asarray(flags, bool), [False]])
    edges = np.flatnonzero(np.diff(padded.astype(np.int8)))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]


def row_shares(masks: Sequence[np.ndarray]) -> np.ndarray:
    """Each row's share of lit pixels over every mask, read one mask at a time.

    The same values as the masks stacked and averaged, without the stack: a two-hour
    tape's masks are read from a packed store, and stacked they would fill memory.
    """
    total = np.zeros(masks[0].shape[0], np.float64)
    for mask in masks:
        total += np.asarray(mask).sum(axis=1, dtype=np.float64)
    return total / (len(masks) * masks[0].shape[1])


def line_spans(masks: Sequence[np.ndarray]) -> list[tuple[int, int]]:
    """The text lines, as [top, bottom) row spans of the masks' mean row ink.

    Rows are bridged across short dips, runs too short for a line join one at a time
    across rows of uprights (`_best_join`), and runs still under LINE_MIN_ROWS drop.
    """
    if not masks or (rows := row_shares(masks)).max() <= 0:
        return []
    on = rows >= LINE_ROW_SHARE * rows.max()
    runs = _runs(on)
    for (_, end), (start, _) in zip(runs, runs[1:], strict=False):
        if start - end <= LINE_BRIDGE_ROWS:
            on[end:start] = True
    while (dip := _best_join(_runs(on), rows)) is not None:
        on[dip[0] : dip[1]] = True
    return [(a, b) for a, b in _runs(on) if b - a >= LINE_MIN_ROWS]


def _best_join(runs: list[tuple[int, int]], rows: np.ndarray) -> tuple[int, int] | None:
    """The next dip to join, as [start, end) rows, or None when no dip may join.

    A dip may when it is at most LINE_MIN_ROWS rows, a run beside it is shorter, and
    each row holds LINE_UPRIGHT_SHARE of the brightest: the more inked (by its mean)
    first, then the shorter, then the higher.
    """
    floor = LINE_UPRIGHT_SHARE * rows.max()
    dips = [
        (b, c)
        for (a, b), (c, d) in zip(runs, runs[1:], strict=False)
        if min(b - a, d - c) < LINE_MIN_ROWS
        and c - b <= LINE_MIN_ROWS
        and bool((rows[b:c] >= floor).all())
    ]
    order = [(-float(rows[b:c].mean()), c - b, b, (b, c)) for b, c in dips]
    return min(order)[-1] if order else None


def shift_mask(mask: np.ndarray, lag: int) -> np.ndarray:
    """The mask moved left by `lag` columns (right when negative), zero filled.

    A lag past the width leaves nothing: the mask is all zero.
    """
    out = np.zeros_like(mask)
    width = mask.shape[1]
    lag = max(-width, min(width, lag))
    if lag >= 0:
        out[:, : width - lag] = mask[:, lag:]
    else:
        out[:, -lag:] = mask[:, : width + lag]
    return out


def _best_lag(profile: np.ndarray, reference: np.ndarray) -> int:
    """The lag whose shifted profile correlates best with the reference; ties to the smallest."""
    width = len(profile)
    padded = np.pad(profile, ALIGN_MAX_LAG)
    lags = sorted(
        range(-ALIGN_MAX_LAG, ALIGN_MAX_LAG + 1), key=lambda lag: (abs(lag), lag)
    )
    scores = [
        float(padded[ALIGN_MAX_LAG + lag : ALIGN_MAX_LAG + lag + width] @ reference)
        for lag in lags
    ]
    return lags[int(np.argmax(scores))]


def align_shifts(masks: Sequence[np.ndarray]) -> list[int]:
    """Each mask's sideways drift: the lag that best matches its column ink to the mean's.

    Apply a lag with `shift_mask`. Lags are relative to the mean, so only their
    differences are meaningful.
    """
    profiles = [np.asarray(m, np.float32).sum(axis=0) for m in masks]
    shifts = [0] * len(profiles)
    for _ in range(ALIGN_ITERATIONS):
        if not profiles:
            break
        aligned = [
            _shifted_profile(p, s) for p, s in zip(profiles, shifts, strict=True)
        ]
        reference = np.mean(aligned, axis=0)
        reference -= reference.mean()
        shifts = [_best_lag(p, reference) for p in profiles]
    return shifts


def _shifted_profile(profile: np.ndarray, lag: int) -> np.ndarray:
    """A column profile moved like `shift_mask` moves its mask."""
    return shift_mask(profile[None, :], lag)[0]


def glyph_centers(mask: np.ndarray) -> np.ndarray:
    """The center columns of the mask's glyphs: runs of columns with enough lit rows."""
    columns = np.count_nonzero(mask, axis=0) >= GLYPH_MIN_ROWS
    runs = [(a, b) for a, b in _runs(columns) if b - a >= GLYPH_MIN_COLUMNS]
    return np.array([(a + b - 1) / 2 for a, b in runs], np.float64)


def _line_centers(masks: Sequence[np.ndarray], span: tuple[int, int]) -> np.ndarray:
    """Every mask's glyph centers inside one line span, pooled."""
    top, bottom = span
    found = [glyph_centers(m[top:bottom]) for m in masks]
    return np.concatenate(found) if found else np.zeros(0)


def joint_pitch(masks: Sequence[np.ndarray], spans: Sequence[tuple[int, int]]) -> float:
    """The one pitch every line shares, from how well each pitch aligns the glyph centers.

    The pitch is the peak of the highest-pitch run of pitches within PITCH_NEAR_BEST of
    the best alignment (each harmonic forms its own run).

    Alignment is `|mean(exp(2 pi i c / P))|` over a line's centers, summed over the
    lines. Lines with no glyph are skipped; raises ValueError when no line has one.
    """
    pitches = np.arange(PITCH_MIN, PITCH_MAX + PITCH_STEP / 2, PITCH_STEP)
    score = np.zeros(len(pitches))
    lines = 0
    for span in spans:
        centers = _line_centers(masks, span)
        if centers.size == 0:
            continue
        lines += 1
        phases = np.exp(2j * np.pi * centers[:, None] / pitches[None, :])
        score += np.abs(phases.mean(axis=0))
    if lines == 0:
        raise ValueError("no glyph in any line: the pitch is undefined")
    # Take the peak of the highest-pitch run of pitches within PITCH_NEAR_BEST of the best
    # alignment (each harmonic, P/3, P/2 and P, forms its own run). The run's upper edge
    # would overshoot by about half a pixel on a line of ten glyphs.
    start, end = _runs(score >= PITCH_NEAR_BEST * score.max())[-1]
    return float(pitches[start + int(np.argmax(score[start:end]))])


def line_phase(
    masks: Sequence[np.ndarray], span: tuple[int, int], pitch: float
) -> float:
    """Where the line's cells start, modulo the pitch: half a pitch before the mean center.

    The mean is circular, over every mask's glyph centers in the span. Raises ValueError
    for a line with no glyph.
    """
    centers = _line_centers(masks, span)
    if centers.size == 0:
        raise ValueError("no glyph in this line: its phase is undefined")
    angle = float(np.angle(np.exp(2j * np.pi * centers / pitch).mean()))
    center = angle / (2 * np.pi) * pitch % pitch
    return float((center - pitch / 2) % pitch)


def line_cells(
    mask: np.ndarray, span: tuple[int, int], pitch: float, phase: float
) -> np.ndarray:
    """One line's cells, left to right, as a (cells, rows, round(pitch)) float32 array.

    A cell starts every pitch from `phase`; an edge cell is kept when it overlaps the box
    by at least EDGE_OVERLAP_SHARE of a pitch, its outside columns zero.
    """
    top, bottom = span
    line = np.asarray(mask[top:bottom], np.float32)
    width = line.shape[1]
    cell_w = int(round(pitch))
    padded = np.pad(line, ((0, 0), (cell_w, cell_w)))
    cells = []
    # phase % pitch is in [0, pitch), so cell -1 is the only one starting left of 0.
    k = -1
    while (start := int(round(phase % pitch + k * pitch))) < width:
        overlap = min(start + cell_w, width) - max(start, 0)
        if overlap >= EDGE_OVERLAP_SHARE * pitch:
            cells.append(padded[:, start + cell_w : start + 2 * cell_w])
        k += 1
    if not cells:
        return np.zeros((0, line.shape[0], cell_w), np.float32)
    return np.stack(cells)


def char_class(ch: str) -> str:
    """A character's class: a position allows classes, not single characters."""
    if ch.isdigit():
        return "digit"
    if ch.isalpha():
        return "letter"
    return _NAMED_CLASSES.get(ch, ch)


def fit_cell(cell: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """The cell cropped or zero padded at the bottom and right to `shape`."""
    rows, cols = shape
    out = np.zeros(shape, np.float32)
    part = np.asarray(cell, np.float32)[:rows, :cols]
    out[: part.shape[0], : part.shape[1]] = part
    return out


def _unit_rows(vectors: np.ndarray) -> np.ndarray:
    """Each row made zero mean and unit length, so a dot product is a correlation."""
    centered = vectors - vectors.mean(axis=1, keepdims=True)
    return centered / (np.linalg.norm(centered, axis=1, keepdims=True) + _UNIT_EPS)


def _check_training(
    cells: Sequence[np.ndarray],
    labels: Sequence[str],
    positions: Sequence[tuple[int, int]],
) -> None:
    """Reject training input train cannot use."""
    if not cells:
        raise ValueError("no cells to train on")
    if not len(cells) == len(labels) == len(positions):
        raise ValueError("cells, labels, and positions differ in length")
    if any(len(label) != 1 for label in labels):
        raise ValueError("each label is one character, a space for blank")


def _allowed_classes(
    labels: Sequence[str], positions: Sequence[tuple[int, int]]
) -> dict[tuple[int, int], frozenset[str]]:
    """Per position, the classes with at least CLASS_MIN_SHARE of its labels."""
    seen: dict[tuple[int, int], Counter[str]] = {}
    for label, position in zip(labels, positions, strict=True):
        seen.setdefault(position, Counter())[char_class(label)] += 1
    return {
        position: frozenset(
            c for c, n in counts.items() if n >= CLASS_MIN_SHARE * counts.total()
        )
        for position, counts in seen.items()
    }


def _kmeans(vectors: np.ndarray, labels: np.ndarray, seed: int) -> np.ndarray:
    """Spherical k-means centroids, seeded by each label's mean and sampled cells."""
    names = sorted(set(labels.tolist()))
    means = np.array([vectors[labels == name].mean(axis=0) for name in names])
    rng = np.random.default_rng(seed)
    extra = vectors[
        rng.choice(len(vectors), min(EXTRA_SEEDS, len(vectors)), replace=False)
    ]
    centroids = np.vstack([_unit_rows(means), extra])
    for _ in range(KMEANS_ITERATIONS):
        assigned = np.argmax(vectors @ centroids.T, axis=1)
        moved = [
            vectors[assigned == k].mean(axis=0)
            if np.any(assigned == k)
            else centroids[k]
            for k in range(len(centroids))
        ]
        centroids = _unit_rows(np.array(moved))
    return centroids


def _named_clusters(
    vectors: np.ndarray, labels: np.ndarray, centroids: np.ndarray
) -> tuple[np.ndarray, tuple[str, ...]]:
    """Clusters with enough members, each named by its members' majority label."""
    assigned = np.argmax(vectors @ centroids.T, axis=1)
    kept, names = [], []
    for k in range(len(centroids)):
        members = labels[assigned == k]
        if len(members) < CLUSTER_MIN_MEMBERS:
            continue
        values, counts = np.unique(members, return_counts=True)
        names.append(str(values[np.argmax(counts)]))
        kept.append(k)
    return centroids[kept], tuple(names)


def train(
    cells: Sequence[np.ndarray],
    labels: Sequence[str],
    positions: Sequence[tuple[int, int]],
    seed: int = 0,
) -> GlyphModel:
    """Learn a tape's glyph templates from labeled cells; the same input gives the same model.

    `labels[i]` is cell i's character (a space for blank) and `positions[i]` its (line,
    cell index). A misread label is outvoted inside the cluster of the glyph it really is.
    Cells of different heights are fitted to the largest shape. Raises ValueError on
    empty or mismatched input.
    """
    _check_training(cells, labels, positions)
    shape = (max(c.shape[0] for c in cells), max(c.shape[1] for c in cells))
    inked = [i for i, label in enumerate(labels) if label != BLANK]
    allowed = _allowed_classes(labels, positions)
    if not inked:
        return GlyphModel(
            np.zeros((0, shape[0] * shape[1]), np.float32), (), allowed, shape
        )
    vectors = _unit_rows(np.array([fit_cell(cells[i], shape).ravel() for i in inked]))
    names = np.array([labels[i] for i in inked])
    templates, kept = _named_clusters(vectors, names, _kmeans(vectors, names, seed))
    return GlyphModel(templates.astype(np.float32), kept, allowed, shape)


def _ranked(
    model: GlyphModel, classes: frozenset[str], cell: np.ndarray
) -> list[tuple[float, str]]:
    """The allowed characters by their best template correlation with the cell, best first."""
    vector = _unit_rows(fit_cell(cell, model.shape).reshape(1, -1))[0]
    best: dict[str, float] = {}
    for row, label in zip(model.templates, model.labels, strict=True):
        if char_class(label) in classes:
            best[label] = max(best.get(label, -np.inf), float(row @ vector))
    return sorted(
        ((score, label) for label, score in best.items()), key=lambda s: (-s[0], s[1])
    )


def _read_cell(
    model: GlyphModel, classes: frozenset[str], cell: np.ndarray
) -> tuple[str, tuple[float, str] | None]:
    """A cell's character, and its (margin, runner-up) when a runner-up exists."""
    # A zero-size cell has no ink to average; it reads as empty without a mean.
    inked = np.size(cell) > 0 and float(np.mean(cell)) >= INK_MIN
    ranked = _ranked(model, classes, cell) if inked else []
    if not ranked or ranked[0][0] < SCORE_MIN:
        return (BLANK if _BLANK_CLASS in classes else UNREADABLE), None
    if len(ranked) == 1:
        return ranked[0][1], None
    return ranked[0][1], (ranked[0][0] - ranked[1][0], ranked[1][1])


def _repair(
    chars: list[str],
    alternatives: list[tuple[float, int, str]],
    parses: Callable[[str], bool],
) -> str | None:
    """The first line that parses with low-margin cells swapped to their runner-up."""
    lowest = sorted(alternatives)[:REPAIR_CELLS]
    for count in range(1, REPAIR_MAX_SWAPS + 1):
        for combo in combinations(lowest, count):
            trial = list(chars)
            for _, j, runner_up in combo:
                trial[j] = runner_up
            text = "".join(trial)
            if parses(text):
                return text
    return None


# fuzz-target
def decode_line(
    model: GlyphModel, line: int, cells: np.ndarray, parses: Callable[[str], bool]
) -> str | None:
    """Read one line's cells, one character per cell; None for an unreadable line.

    A line with an unreadable cell is void. A line `parses` rejects is repaired by
    swapping its lowest-margin cells to their runner-up, singly then in pairs; the first
    that parses is returned, else None. Never raises on any `(n, rows, cols)` array.
    """
    chars: list[str] = []
    alternatives: list[tuple[float, int, str]] = []
    for j, cell in enumerate(cells):
        ch, alternative = _read_cell(
            model, model.allowed.get((line, j), frozenset()), cell
        )
        chars.append(ch)
        if alternative is not None:
            alternatives.append((alternative[0], j, alternative[1]))
    if UNREADABLE in chars:
        return None
    text = "".join(chars)
    return text if parses(text) else _repair(chars, alternatives, parses)
