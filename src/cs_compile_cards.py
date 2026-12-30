"""Pure date-card rendering, corner-date overlays, and FFMETADATA1 chapter generation.

Cards and corner overlays are rendered locally with OpenCV and NumPy so they never
depend on ffmpeg's drawtext filter or system fontconfig state.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import cv2
import numpy as np
import numpy.typing as npt

from cs_errors import ProcessError

#: Duration of each inserted date title card in seconds.
CARD_DURATION_S: Final = 2.0
#: Duration that the subtle corner-date overlay remains visible on each clip.
CORNER_DURATION_S: Final = 3.0
#: Maximum width or height in pixels accepted for rendered cards and overlays (8K UHD).
MAX_CARD_DIMENSION: Final = 7680
# Dark slate background (RGB) and crisp off-white / muted accent text colors.
_BG_RGB: Final = (20, 24, 32)
_PRIMARY_RGB: Final = (242, 245, 248)
_SECONDARY_RGB: Final = (168, 178, 194)
_ACCENT_RGB: Final = (94, 140, 204)
_CORNER_BG_RGBA: Final = (16, 20, 28, 176)
_CORNER_FG_RGBA: Final = (245, 247, 250, 245)
_FONT: Final = cv2.FONT_HERSHEY_DUPLEX
_SUB_FONT: Final = cv2.FONT_HERSHEY_SIMPLEX
_FFMETA_HEADER: Final = ";FFMETADATA1\n"
_ESCAPE_CHARS: Final[dict[str, str]] = {
    "\\": "\\\\",
    "=": "\\=",
    ";": "\\;",
    "#": "\\#",
    "\n": "\\\n",
    "\r": r"\r",
}


@dataclass(frozen=True)
class ChapterSpec:
    """One chapter interval in milliseconds with its display title."""

    start_ms: int
    end_ms: int
    title: str


def format_day_label(day: str) -> str:
    """Format an ISO calendar date ``YYYY-MM-DD`` as ``Month D, YYYY``."""
    parsed = dt.date.fromisoformat(day)
    return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"


def _check_dimensions(width: int, height: int) -> None:
    """Raise ValueError unless `width` and `height` are within 1..MAX_CARD_DIMENSION."""
    if width <= 0 or height <= 0:
        raise ValueError(f"dimensions must be positive, got {width}x{height}")
    if width > MAX_CARD_DIMENSION or height > MAX_CARD_DIMENSION:
        raise ValueError(
            f"dimensions exceed maximum {MAX_CARD_DIMENSION}px, got {width}x{height}"
        )


def _fit_scale(
    text: str, font: int, max_width: int, base_scale: float, thickness: int
) -> float:
    """Scale `base_scale` down if `text` exceeds `max_width` pixels."""
    (tw, _), _ = cv2.getTextSize(text, font, base_scale, thickness)
    if tw <= max_width or tw == 0:
        return base_scale
    return max(0.25, base_scale * (max_width / tw))


def render_date_card_rgb(day: str, width: int, height: int) -> npt.NDArray[np.uint8]:
    """Render a centered dark date title card for `day` as an RGB ``uint8`` array."""
    _check_dimensions(width, height)
    primary = format_day_label(day)
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:, :] = _BG_RGB

    max_text_w = max(16, int(width * 0.84))
    p_thick = max(1, round(height / 240))
    s_thick = max(1, round(height / 360))
    p_scale = _fit_scale(primary, _FONT, max_text_w, height / 360.0, p_thick)
    s_scale = _fit_scale(day, _SUB_FONT, max_text_w, height / 620.0, s_thick)

    (pw, ph), p_base = cv2.getTextSize(primary, _FONT, p_scale, p_thick)
    (sw, sh), s_base = cv2.getTextSize(day, _SUB_FONT, s_scale, s_thick)

    gap = max(8, height // 24)
    rule_pad = max(4, gap // 2)
    total_h = ph + p_base + rule_pad * 2 + sh + s_base
    p_x = max(0, (width - pw) // 2)
    p_y = max(ph, (height - total_h) // 2 + ph)
    rule_y = min(height - 2, p_y + p_base + rule_pad)
    s_x = max(0, (width - sw) // 2)
    s_y = min(height - s_base - 2, rule_y + rule_pad + sh)

    rule_half = min(width // 4, max(pw // 3, 24))
    cx = width // 2
    cv2.line(
        canvas,
        (max(0, cx - rule_half), rule_y),
        (min(width - 1, cx + rule_half), rule_y),
        _ACCENT_RGB,
        max(1, height // 240),
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas, primary, (p_x, p_y), _FONT, p_scale, _PRIMARY_RGB, p_thick, cv2.LINE_AA
    )
    cv2.putText(
        canvas,
        day,
        (s_x, s_y),
        _SUB_FONT,
        s_scale,
        _SECONDARY_RGB,
        s_thick,
        cv2.LINE_AA,
    )
    return canvas


def render_date_card_png(day: str, width: int, height: int) -> bytes:
    """Render a date title card for `day` and encode it as PNG bytes."""
    rgb = render_date_card_rgb(day, width, height)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, encoded = cv2.imencode(".png", bgr)
    if not ok:  # pragma: no cover - OpenCV PNG encode failure on valid uint8 BGR
        raise ProcessError("failed to encode date card PNG")
    return encoded.tobytes()


def render_corner_date_rgba(day: str, width: int, height: int) -> npt.NDArray[np.uint8]:
    """Render a subtle bottom-left date pill as a transparent RGBA ``uint8`` array."""
    _check_dimensions(width, height)
    label = format_day_label(day)
    canvas = np.zeros((height, width, 4), dtype=np.uint8)

    margin_x = max(6, int(width * 0.03))
    margin_y = max(6, int(height * 0.04))
    pad_x = max(6, int(width * 0.018))
    pad_y = max(4, int(height * 0.015))
    thick = max(1, round(height / 360))
    max_text_w = max(16, int(width * 0.55))
    scale = _fit_scale(label, _SUB_FONT, max_text_w, height / 680.0, thick)

    (tw, th), baseline = cv2.getTextSize(label, _SUB_FONT, scale, thick)
    box_left = margin_x
    box_bottom = max(th + baseline + pad_y * 2, height - margin_y)
    box_top = max(0, box_bottom - th - baseline - pad_y * 2)
    box_right = min(width - 1, box_left + tw + pad_x * 2)

    cv2.rectangle(
        canvas,
        (box_left, box_top),
        (box_right, min(height - 1, box_bottom)),
        _CORNER_BG_RGBA,
        thickness=-1,
    )
    text_org = (box_left + pad_x, min(height - 1, box_bottom - pad_y - baseline))
    cv2.putText(
        canvas,
        label,
        text_org,
        _SUB_FONT,
        scale,
        _CORNER_FG_RGBA,
        thick,
        cv2.LINE_AA,
    )
    return canvas


def render_corner_date_png(day: str, width: int, height: int) -> bytes:
    """Render a transparent bottom-left corner date overlay and encode it as PNG bytes."""
    rgba = render_corner_date_rgba(day, width, height)
    bgra = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)
    ok, encoded = cv2.imencode(".png", bgra)
    if not ok:  # pragma: no cover - OpenCV PNG encode failure on valid uint8 BGRA
        raise ProcessError("failed to encode corner date PNG")
    return encoded.tobytes()


def build_chapters(
    entries: Sequence[tuple[str, float]],
) -> tuple[ChapterSpec, ...]:
    """Build drift-free cumulative millisecond chapters from ``(title, duration_s)`` pairs."""
    chapters: list[ChapterSpec] = []
    cumulative_s = 0.0
    prev_ms = 0
    for title, duration_s in entries:
        if not math.isfinite(duration_s) or duration_s < 0:
            raise ValueError(f"invalid chapter duration: {duration_s}")
        cumulative_s += duration_s
        end_ms = max(prev_ms + 1, round(cumulative_s * 1000.0))
        chapters.append(ChapterSpec(prev_ms, end_ms, title))
        prev_ms = end_ms
    return tuple(chapters)


def _escape_ffmeta(text: str) -> str:
    """Escape characters with special meaning in ffmpeg's FFMETADATA1 format."""
    out = text
    for ch, repl in _ESCAPE_CHARS.items():
        out = out.replace(ch, repl)
    return out


def ffmetadata_text(chapters: Sequence[ChapterSpec]) -> str:
    """Serialize `chapters` into ffmpeg's ``FFMETADATA1`` text format."""
    lines = [_FFMETA_HEADER]
    for chapter in chapters:
        lines.append(
            "[CHAPTER]\n"
            "TIMEBASE=1/1000\n"
            f"START={chapter.start_ms}\n"
            f"END={chapter.end_ms}\n"
            f"title={_escape_ffmeta(chapter.title)}\n"
        )
    return "".join(lines)
