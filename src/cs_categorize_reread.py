"""Targeted extra-frame OCR re-read for borderline date votes in `categorize`.

When a clip's initial vote from `signals.json` has few voters or borderline agreement,
sampling a handful of evenly spaced frames directly from the clip and reading the date
stamp (cropped to the plan's `stamp_box` when known, else the full frame) supplies extra
`ClockReading` voters to merge before finalizing flags.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

import cs_proc
import cs_stamp
import cs_titles
import cs_vote
from cs_categorize_types import ClipSource, DateVote
from cs_errors import ProcessError
from cs_types import ClockReading

#: Maximum initial voters eligible for a targeted extra-frame re-read.
MAX_REREAD_VOTERS = 6
#: Minimum agreement share needed to re-read a clip that already has MIN_VOTERS voters.
MIN_REREAD_SHARE = 0.5
#: Evenly spaced frames sampled directly from the clip during a re-read.
REREAD_SAMPLES = 6


def needs_reread(vote: DateVote, *, min_confidence: float) -> bool:
    """True when `vote` is non-override and small-sample or borderline confidence."""
    if vote.override or vote.voters > MAX_REREAD_VOTERS:
        return False
    return vote.voters < cs_vote.MIN_VOTERS or (
        MIN_REREAD_SHARE <= vote.share < min_confidence
    )


def reread_times(duration: float) -> tuple[float, ...]:
    """Up to `REREAD_SAMPLES` evenly spaced clip-relative times inside `[0, duration)`."""
    if not (math.isfinite(duration) and duration > 0):
        return ()
    end = (
        duration - cs_titles.TAIL_MARGIN_S
        if duration > 2 * cs_titles.TAIL_MARGIN_S
        else duration
    )
    raw = cs_titles.evenly(0.0, end, REREAD_SAMPLES)
    return tuple(
        sorted(
            {
                step
                for t in raw
                if (
                    step := math.floor(t * cs_titles.STEPS_PER_S)
                    / cs_titles.STEPS_PER_S
                )
                < duration
            }
        )
    )


def _crop_stamp(image: np.ndarray, box: tuple[int, int, int, int] | None) -> np.ndarray:
    """Return `image` cropped to `box` when valid and in-bounds, else full `image`."""
    if box is None:
        return image
    x, y, w, h = box
    height, width = image.shape[:2]
    left, top = max(x, 0), max(y, 0)
    right, bottom = min(x + w, width), min(y + h, height)
    if left < right and top < bottom:
        return image[top:bottom, left:right]
    return image


def _write_png(path: Path, image: np.ndarray) -> None:
    """Write `image` as a new PNG file at `path` (refuses to overwrite)."""
    ok, encoded = cv2.imencode(".png", image)
    if not ok:  # pragma: no cover - a decoded uint8 frame always encodes as PNG
        raise ProcessError(f"could not encode {path.name}")
    with open(path, "xb") as handle:
        handle.write(encoded.tobytes())


def reread_ocr_argv(tesseract: str, image: str) -> list[str]:
    """Tesseract command reading a cropped stamp image to stdout in block mode."""
    return [tesseract, image, "stdout", "--psm", "6"]


def reread_stamp(
    source: ClipSource,
    *,
    ffmpeg: str,
    tesseract: str,
    scratch: Path,
    order: cs_stamp.DateOrder = "mdy",
) -> tuple[ClockReading, ...]:
    """Sample extra frames from `source` and return any dated stamp readings found.

    Best-effort: a frame whose ffmpeg grab or tesseract read fails is skipped so a
    supplementary re-read never fails the clip itself.
    """
    times = reread_times(source.duration)
    if not times:
        return ()
    scratch.mkdir(parents=True, exist_ok=True)
    readings: list[ClockReading] = []
    for n, t in enumerate(times):
        try:
            frame = cs_titles.grab_frame(
                ffmpeg, source.path, t, scratch / f"reread_{n:02d}.png"
            )
            crop = _crop_stamp(frame, source.stamp_box)
            crop_path = scratch / f"reread_crop_{n:02d}.png"
            _write_png(crop_path, crop)
            argv = reread_ocr_argv(tesseract, str(crop_path))
            done = cs_proc.run_bounded(
                argv, cs_titles.OCR_TIMEOUT_S, memory_limit=cs_titles.OCR_MEMORY_LIMIT
            )
        except (ProcessError, OSError):
            continue
        parsed = cs_stamp.parse_stamp(done.stdout, order=order)
        if parsed.day is not None:
            text = " ".join(done.stdout.split())
            readings.append(
                ClockReading(
                    t=source.start + t,
                    stamp=cs_stamp.combine(parsed),
                    text=text,
                    day=parsed.day,
                )
            )
    return tuple(readings)
