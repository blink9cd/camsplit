"""How far the picture holds through each frame: the measure behind the flash rule.

A one- or two-frame flash, or an exposure jump, scores as a hard cut on the `pairs`
detector's single-frame rule, yet the picture through it is the same picture: brighter,
darker or briefly torn, but the same shapes in the same places. A real cut puts other
shapes there. So `hold[t]` is the lowest Pearson correlation of frame t-3, the last frame
surely before the change, against each of frames t-2 to t+2, on a small gray thumbnail.
Pearson's correlation ignores a change of brightness or contrast, which is what a flash
and an exposure jump are, and stays high only while the picture's shapes stay put.

`HoldRing` computes the series while the frames stream past, keeping the last six
thumbnails and never the tape. A frame with no window (the first three and the last two)
and a window holding a flat frame (black, say: a correlation needs some variation) are
unknown, `math.nan` itself, so the signals file reads them back equal.
"""

from __future__ import annotations

import math
from collections import deque

import cv2
import numpy as np
import numpy.typing as npt

import cs_frames

#: The thumbnail the correlation is taken on: the junk features' frame size, which is
#: already known to keep a tape's picture recognizable at a low cost.
HOLD_W, HOLD_H = cs_frames.FEATURE_W, cs_frames.FEATURE_H
#: Frames before the one judged whose picture the window is held against: frame t-3.
BEFORE = 3
#: Frames after the one judged that the window reaches: frame t+2.
AFTER = 2
#: Frames in one window, t-3 through t+2.
SPAN = BEFORE + 1 + AFTER

Picture = npt.NDArray[np.float64]


def gray_thumb(frame_bgr: npt.NDArray[np.uint8]) -> Picture:
    """`frame_bgr`, an OpenCV color frame, as a HOLD_W by HOLD_H gray picture, area-scaled."""
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (HOLD_W, HOLD_H), interpolation=cv2.INTER_AREA)
    return small.astype(np.float64)


def _unit(picture: Picture) -> Picture | None:
    """`picture` flattened, centered on its mean and scaled to length 1; None when flat."""
    centered = picture.ravel() - picture.mean()
    norm = float(np.linalg.norm(centered))
    return None if norm == 0.0 else centered / norm


def _dot(a: Picture | None, b: Picture | None) -> float:
    """The correlation of two unit pictures: their dot product, NaN when either is flat."""
    if a is None or b is None:
        return math.nan
    return float(np.dot(a, b))


def correlation(a: Picture, b: Picture) -> float:
    """Pearson's correlation of two same-sized pictures; NaN when either is flat."""
    return _dot(_unit(a), _unit(b))


class HoldRing:
    """The hold series of a stream of pictures, from the last SPAN of them alone."""

    def __init__(self) -> None:
        """Start with no picture seen."""
        self._window: deque[Picture | None] = deque(maxlen=SPAN)
        self._holds: list[float] = []
        self._count = 0

    def push(self, picture: Picture) -> None:
        """Take the next picture; once a window is full, its middle frame's hold is known."""
        self._window.append(_unit(picture))
        self._count += 1
        if len(self._window) == SPAN:
            first, *rest = self._window
            values = [_dot(first, other) for other in rest]
            # Any unknown value leaves the hold unknown: math.nan, never a lower number.
            known = not any(math.isnan(v) for v in values)
            self._holds.append(min(values) if known else math.nan)

    def series(self) -> tuple[float, ...]:
        """One hold a picture pushed, in order: NaN where no window reached it."""
        padded = [math.nan] * BEFORE + self._holds + [math.nan] * AFTER
        return tuple(padded[: self._count])
