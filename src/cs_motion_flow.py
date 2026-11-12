"""How far motion explains each candidate frame's change: the measure behind the motion rule.

A fast pan, a zoom, or a subject crossing close to the lens changes most of the picture in
one frame, so it scores as a hard cut on the `pairs` detector, yet the frame after is the
frame before moved. A real cut puts a picture there that no motion of the old one makes.
So the residual of frame t is how much of the step from frame t-1 to frame t is left once
frame t-1 is warped onto frame t by dense optical flow: the mean absolute difference of
the warped frame from frame t, over the mean absolute difference of the two frames
unwarped. Near 0, the flow explains the change; near or over 1, it does not. The flow
is Farneback's, on a half-size gray picture, the size the rule was calibrated at.

Flow is costly, so `MotionRing` measures only the frames the `pairs` rule makes a
candidate, before min_scene_len spaces them, while the frames stream past: it
keeps the last few pictures and never the tape. Every other frame, and a candidate whose
two frames are alike (no step to explain), is unknown, `math.nan` itself, so the signals
file reads them back equal.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence

import cv2
import numpy as np
import numpy.typing as npt

import cs_pair_rule
from cs_pair_rule import PairRule

#: The scale the gray picture is measured at, each way: half size, as calibrated.
HALF = 0.5
#: `cv2.calcOpticalFlowFarneback`'s pyr_scale, levels, winsize, iterations, poly_n,
#: poly_sigma and flags: the values the calibration was measured with, so they are kept
#: as they are rather than tuned here.
FARNEBACK = (0.5, 4, 21, 3, 5, 1.1, 0)
#: How many frames behind the newest a frame is judged. `is_candidate` reads the scores
#: through WINDOW + 1 frames past the one judged (a pair at t takes WINDOW scores past its
#: second frame, t + 1) and the skip scores only through it, which the recorder has one
#: frame later; so a frame WINDOW + 1 behind has every number it reads.
LAG = cs_pair_rule.WINDOW + 1
#: Pictures kept: the frame judged, the one before it, and the LAG frames after it.
KEEP = LAG + 2

Picture = npt.NDArray[np.float32]


def half_gray(frame_bgr: npt.NDArray[np.uint8]) -> Picture:
    """`frame_bgr`, an OpenCV color frame, gray, area-scaled to half size, as float32."""
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, None, fx=HALF, fy=HALF, interpolation=cv2.INTER_AREA)
    return small.astype(np.float32)


def _as_bytes(picture: Picture) -> npt.NDArray[np.uint8]:
    """`picture` clipped to 0-255 as 8-bit gray, the form Farneback takes."""
    return np.clip(picture, 0, 255).astype(np.uint8)


def flow_warp(src: Picture, dst: Picture) -> Picture:
    """`src` warped onto `dst` by the dense flow from `dst` to `src`."""
    # OpenCV's own stub types the flow argument as an array, but the binding takes None,
    # which asks it to allocate the output, and this call passes None: so only
    # the overload check is waived, for this one call.
    flow = cv2.calcOpticalFlowFarneback(  # type: ignore[call-overload]
        _as_bytes(dst), _as_bytes(src), None, *FARNEBACK
    )
    h, w = dst.shape
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    warped = cv2.remap(src, gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR)
    # remap keeps the source's float32, so this only narrows the stub's union type.
    return np.asarray(warped, dtype=np.float32)


def step_residual(prev: Picture, cur: Picture) -> float:
    """The share of the step from `prev` to `cur` that warping `prev` onto `cur` leaves.

    A zero step is unknown, `math.nan`, rather than a division by a small floor: with no
    change there is nothing for the flow to explain, and an unknown residual keeps its cut.
    """
    step = float(np.mean(np.abs(prev - cur)))
    if step == 0.0:
        return math.nan
    left = float(np.mean(np.abs(flow_warp(prev, cur) - cur)))
    return left / step


class MotionRing:
    """The motion series of a stream of pictures, measured at the rule's candidates alone.

    The caller pushes each frame's picture after recording that frame's score, passing
    the score and skip lists so far (the skips known through the frame before it), then
    calls `finish` with the final lists once the stream ends.
    """

    def __init__(self, rule: PairRule) -> None:
        """Start with no picture seen; candidates are judged at `rule`'s thresholds."""
        self._rule = rule
        self._pictures: deque[Picture] = deque(maxlen=KEEP)
        self._values: dict[int, float] = {}
        self._count = 0
        self._next = 0

    def push(
        self, picture: Picture, scores: Sequence[float], skips: Sequence[float]
    ) -> None:
        """Take the next picture; the frame LAG behind it is judged now."""
        self._pictures.append(picture)
        self._count += 1
        if self._count > LAG:
            self._judge(self._count - 1 - LAG, scores, skips)

    def finish(self, scores: Sequence[float], skips: Sequence[float]) -> None:
        """Judge every frame not judged yet, by the stream's final score and skip lists."""
        for t in range(self._next, self._count):
            self._judge(t, scores, skips)

    def series(self) -> tuple[float, ...]:
        """One residual a picture pushed, in order: NaN where none was measured."""
        return tuple(self._values.get(t, math.nan) for t in range(self._count))

    def _picture(self, t: int) -> Picture:
        """Frame t's picture, which the caller keeps among the last KEEP pushed."""
        return self._pictures[t - (self._count - len(self._pictures))]

    def _judge(self, t: int, scores: Sequence[float], skips: Sequence[float]) -> None:
        """Measure frame t's residual when the rule makes it a candidate."""
        self._next = t + 1
        if cs_pair_rule.is_candidate(scores, skips, t, self._rule):
            # A candidate is never one of the first WINDOW frames, so frame t-1 exists.
            residual = step_residual(self._picture(t - 1), self._picture(t))
            self._values[t] = residual
