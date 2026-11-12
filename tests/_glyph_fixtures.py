"""Generated stamp pictures for the cs_glyphs suites: glyphs drawn one per fixed-pitch cell.

Every picture is drawn here with OpenCV's built-in Hershey font, so no test reads a real
frame. A line is drawn with a dark outline under a gray stroke, the way camcorder stamps are.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from functools import cache
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_glyphs  # noqa: E402 - import follows the sys.path bootstrap above

#: The stamp's character pitch, as measured on real tapes, rounded to a whole pixel.
PITCH = 23
#: A softer stamp, closer to real video: a pitch between whole pixels, so glyphs land on a
#: rounded grid, and a mild Gaussian blur (its sigma, in px) over the whole picture.
SOFT_PITCH = 23.4
SOFT_BLUR = 0.5
#: Rows per drawn text line, and the dark rows between two lines.
LINE_ROWS = 24
LINE_GAP = 6
#: Blank pixels left and right of the text, so edge cells exist.
MARGIN = 14
#: The stamp's stroke luma, its outline luma, and a bright sky behind it.
LEVEL = 175
OUTLINE = 20
BRIGHT = 230
_FONT = cv2.FONT_HERSHEY_SIMPLEX
_SCALE = 0.6
_STROKE = 2
_OUTLINE_STROKE = 5
_BASELINE = 18

#: Stamps in the shared training set.
TRAIN_COUNT = 40

#: One tape spans a few months, so each month letter is seen often enough to cluster.
MONTHS = ("JUN", "JUL", "AUG")


def date_texts(count: int, seed: int = 1) -> list[str]:
    """Date lines in `MMM DD YYYY` style with a space-padded day, all one length."""
    rng = np.random.default_rng(seed)
    return [
        f"{MONTHS[int(rng.integers(len(MONTHS)))]} {int(rng.integers(1, 29)):>2} {int(rng.integers(1990, 2000))}"
        for _ in range(count)
    ]


def time_texts(count: int, seed: int = 2) -> list[str]:
    """Clock lines, `HH:MM:SS`, zero padded so every position is always a digit or colon."""
    rng = np.random.default_rng(seed)
    return [
        f"{int(rng.integers(24)):02d}:{int(rng.integers(60)):02d}:{int(rng.integers(60)):02d}"
        for _ in range(count)
    ]


def _glyph_x(k: int, width: int, shift: int, pitch: float | None) -> int:
    """The left edge of glyph k, `width` px wide, centered in its cell.

    `pitch` None keeps the whole-pixel grid the crisp suites were built on; a fractional
    pitch rounds each glyph's own position, the way a fixed-pitch generator sampled at
    another resolution lands on pixels.
    """
    if pitch is None:
        return MARGIN + shift + k * PITCH + (PITCH - width) // 2
    return int(round(MARGIN + shift + k * pitch + (pitch - width) / 2))


def _draw_char(
    img: np.ndarray,
    ch: str,
    k: int,
    y0: int,
    level: int,
    grid: tuple[int, float | None],
) -> None:
    """Glyph k centered in its cell, outline first, then the stroke over it."""
    (tw, _th), _ = cv2.getTextSize(ch, _FONT, _SCALE, _STROKE)
    org = (_glyph_x(k, tw, *grid), y0 + _BASELINE)
    cv2.putText(img, ch, org, _FONT, _SCALE, OUTLINE, _OUTLINE_STROKE, cv2.LINE_8)
    cv2.putText(img, ch, org, _FONT, _SCALE, level, _STROKE, cv2.LINE_8)


def render(
    lines: Sequence[str],
    *,
    shift: int = 0,
    background: int = BRIGHT,
    level: int = LEVEL,
    width_cells: int | None = None,
    pitch: float | None = None,
    blur: float = 0.0,
) -> np.ndarray:
    """A gray stamp box holding `lines` top to bottom, the text moved `shift` px right.

    `pitch` draws at a pitch other than the whole-pixel PITCH, and `blur` (a Gaussian
    sigma in px, 0 for none) softens the finished picture.
    """
    cells = width_cells or max(len(line) for line in lines)
    height = len(lines) * LINE_ROWS + (len(lines) - 1) * LINE_GAP + 2 * LINE_GAP
    width = int(np.ceil(cells * (pitch or PITCH))) + 2 * MARGIN + 16
    img = np.full((height, width), background, np.uint8)
    for row, line in enumerate(lines):
        y0 = LINE_GAP + row * (LINE_ROWS + LINE_GAP)
        for k, ch in enumerate(line):
            if ch != " ":
                _draw_char(img, ch, k, y0, level, (shift, pitch))
    return cv2.GaussianBlur(img, (0, 0), blur) if blur > 0 else img


def render_soft(lines: Sequence[str]) -> np.ndarray:
    """A stamp drawn at SOFT_PITCH and blurred by SOFT_BLUR: the non-whole-pixel variant."""
    return render(lines, pitch=SOFT_PITCH, blur=SOFT_BLUR)


def stroke_pixels(lines: Sequence[str], **kwargs: int) -> np.ndarray:
    """The pixels the stamp's own stroke covers: drawn at a unique luma and found again."""
    marker = 1
    img = render(lines, level=marker, background=0, **kwargs)
    return np.asarray(img == marker)


def masks_of(images: Sequence[np.ndarray], level: float = LEVEL) -> list[np.ndarray]:
    """Row-blended band masks, the reader's first two steps."""
    return [cs_glyphs.band_mask(cs_glyphs.row_blend(img), level) for img in images]


def line_cells_of(masks: Sequence[np.ndarray]) -> list[list[np.ndarray]]:
    """Every mask's cells per line: `out[line][mask]` is that line's (cells, h, w) array."""
    spans = cs_glyphs.line_spans(masks)
    pitch = cs_glyphs.joint_pitch(masks, spans)
    out = []
    for span in spans:
        phase = cs_glyphs.line_phase(masks, span, pitch)
        out.append([cs_glyphs.line_cells(m, span, pitch, phase) for m in masks])
    return out


def label_line(cells: np.ndarray, text: str) -> list[str] | None:
    """Bootstrap labels: the text's non-space characters on the inked cells, else blank."""
    chars = [ch for ch in text if ch != " "]
    inked = [j for j, cell in enumerate(cells) if cell.mean() >= cs_glyphs.INK_MIN]
    if len(chars) != len(inked):
        return None
    labels = [" "] * len(cells)
    for ch, j in zip(chars, inked, strict=True):
        labels[j] = ch
    return labels


def training_set(
    per_line_cells: Sequence[Sequence[np.ndarray]],
    per_line_texts: Sequence[Sequence[str]],
) -> tuple[list[np.ndarray], list[str], list[tuple[int, int]]]:
    """Flatten labeled lines into train's three parallel sequences."""
    cells: list[np.ndarray] = []
    labels: list[str] = []
    positions: list[tuple[int, int]] = []
    for line, (rows, texts) in enumerate(
        zip(per_line_cells, per_line_texts, strict=True)
    ):
        for row, text in zip(rows, texts, strict=True):
            found = label_line(row, text)
            assert found is not None, f"cells do not fit {text!r}"
            for j, ch in enumerate(found):
                cells.append(row[j])
                labels.append(ch)
                positions.append((line, j))
    return cells, labels, positions


@cache
def stamp() -> tuple[list[str], list[str], list[list[np.ndarray]]]:
    """TRAIN_COUNT two-line crisp stamps, time over date, and each line's cells per stamp."""
    times = time_texts(TRAIN_COUNT)
    dates = date_texts(TRAIN_COUNT)
    images = [render([t, d]) for t, d in zip(times, dates, strict=True)]
    return times, dates, line_cells_of(masks_of(images))


@cache
def clean_model() -> cs_glyphs.GlyphModel:
    """The model trained on `stamp()` with every label right."""
    times, dates, per_line = stamp()
    return cs_glyphs.train(*training_set(per_line, [times, dates]))
