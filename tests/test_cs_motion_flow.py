"""Tests for cs_motion_flow: the flow-compensated step residual.

The pictures are smooth random textures, which dense optical flow can follow: a pan
moves the same texture a few pixels, so the warped frame before explains the frame after
and the residual is small, while a cut swaps in another texture the flow cannot explain.
The streamed series is checked against the same measure taken offline over whole lists.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_motion_flow  # noqa: E402 - import follows the sys.path bootstrap above
import cs_pair_rule  # noqa: E402 - import follows the sys.path bootstrap above
from cs_pair_rule import PairRule  # noqa: E402 - import follows the sys.path bootstrap above

# The pictures' size, and the seed every texture draws from.
SHAPE = (48, 64)
SEED = 13
# The texture's blur, so the flow has gradients to follow, and a pan's step in pixels.
BLUR_SIGMA = 3.0
PAN_PX = 2
# The stream's length in frames, its quiet background score, and a real cut's skip score.
N = 40
BG = 4.0
CUT_SKIP = 60.0


def texture(rng: np.random.Generator) -> np.ndarray:
    """A smooth random gray texture on 0-255, as float32, as `half_gray` gives."""
    noise = rng.uniform(0.0, 255.0, (SHAPE[0] + 16, SHAPE[1] + 16)).astype(np.float32)
    smooth = cv2.GaussianBlur(noise, (0, 0), BLUR_SIGMA)
    spread = (smooth - smooth.mean()) * 6.0 + 128.0
    return np.clip(spread, 0.0, 255.0).astype(np.float32)


def view(big: np.ndarray, dx: int) -> np.ndarray:
    """The SHAPE window of `big` starting `dx` pixels in: one frame of a pan across it."""
    return np.ascontiguousarray(big[8 : 8 + SHAPE[0], 8 + dx : 8 + dx + SHAPE[1]])


class MeasureTests(unittest.TestCase):
    def test_a_pan_is_explained_by_the_flow(self) -> None:
        big = texture(np.random.default_rng(SEED))
        residual = cs_motion_flow.step_residual(view(big, 0), view(big, PAN_PX))
        self.assertLess(residual, 0.5)

    def test_a_cut_to_another_picture_is_not(self) -> None:
        rng = np.random.default_rng(SEED)
        first, second = view(texture(rng), 0), view(texture(rng), 0)
        self.assertGreater(cs_motion_flow.step_residual(first, second), 0.8)

    def test_no_change_has_an_unknown_residual(self) -> None:
        still = view(texture(np.random.default_rng(SEED)), 0)
        found = cs_motion_flow.step_residual(still, still.copy())
        self.assertIs(found, math.nan)

    def test_warping_a_picture_onto_itself_leaves_it(self) -> None:
        still = view(texture(np.random.default_rng(SEED)), 0)
        warped = cs_motion_flow.flow_warp(still, still)
        self.assertLess(float(np.abs(warped - still).mean()), 0.5)

    def test_the_flow_parameters_are_the_calibrated_farneback_values(self) -> None:
        self.assertEqual(cs_motion_flow.FARNEBACK, (0.5, 4, 21, 3, 5, 1.1, 0))

    def test_a_color_frame_becomes_a_half_size_gray_float32_picture(self) -> None:
        frame = np.zeros((480, 720, 3), dtype=np.uint8)
        frame[:, 360:] = (0, 0, 255)
        half = cs_motion_flow.half_gray(frame)
        self.assertEqual((half.shape, half.dtype), ((240, 360), np.float32))
        self.assertLess(float(half[:, 0].max()), 1.0)
        self.assertGreater(float(half[:, -1].min()), 50.0)


def stream_scores() -> tuple[list[float], list[float]]:
    """Scores with single candidates (10, 11, and N - 3, the last a single can be), a pair
    candidate at 21, a pair at 25 and 26 whose earlier half is larger and neither half a
    single, so only a ring that waits for score 28 finds it, a flash-guarded pair at 30
    and 31, and skips that guard only it."""
    scores = [BG] * N
    scores[0] = 0.0
    for t, value in {
        10: 60.0,
        11: 60.0,
        20: 27.0,
        21: 29.0,
        25: 14.0,
        26: 12.0,
        N - 3: 60.0,
    }.items():
        scores[t] = value
    scores[30] = scores[31] = 30.0
    skips = [CUT_SKIP] * N
    skips[30] = 2.0
    skips[0] = skips[-1] = math.nan
    return scores, skips


def stream_pictures() -> list[np.ndarray]:
    """One picture a frame: a pan, cut to a new texture at each candidate frame."""
    rng = np.random.default_rng(SEED)
    pictures: list[np.ndarray] = []
    big = texture(rng)
    for t in range(N):
        if t in (10, 11, 21, 25, 30, N - 3):
            big = texture(rng)
        pictures.append(view(big, t % 4))
    return pictures


def streamed(
    pictures: list[np.ndarray], scores: list[float], skips: list[float], rule: PairRule
) -> cs_motion_flow.MotionRing:
    """A ring fed as `_run_frame_scores` feeds it: each frame's score and the skips known."""
    ring = cs_motion_flow.MotionRing(rule)
    seen_scores: list[float] = []
    seen_skips: list[float] = [math.nan]
    for n, picture in enumerate(pictures):
        seen_scores.append(scores[n])
        if n >= 2:
            seen_skips.append(skips[n - 1])
        ring.push(picture, seen_scores, seen_skips)
    final = [*seen_skips, math.nan][: len(seen_scores)]
    ring.finish(seen_scores, final)
    return ring


def offline(
    pictures: list[np.ndarray], scores: list[float], skips: list[float], rule: PairRule
) -> tuple[float, ...]:
    """The series over whole lists: the residual at each pre-spacing candidate, else NaN."""
    found = cs_pair_rule.candidate_frames(scores, skips, rule)
    return tuple(
        cs_motion_flow.step_residual(pictures[t - 1], pictures[t])
        if t in found
        else math.nan
        for t in range(len(scores))
    )


class MotionRingTests(unittest.TestCase):
    def test_the_streamed_series_is_the_offline_one(self) -> None:
        scores, skips = stream_scores()
        pictures = stream_pictures()
        rule = PairRule()
        found = cs_pair_rule.candidate_frames(scores, skips, rule)
        # Both singles, both pairs, the last frame a single can be, and no flash.
        self.assertEqual(found, {10, 11, 21, 25, N - 3})
        ring = streamed(pictures, scores, skips, rule)
        series = ring.series()
        self.assertEqual(series, offline(pictures, scores, skips, rule))
        known = [t for t, v in enumerate(series) if not math.isnan(v)]
        self.assertEqual(known, sorted(found))

    def test_the_last_frames_wait_for_finish(self) -> None:
        scores, skips = stream_scores()
        ring = cs_motion_flow.MotionRing(PairRule())
        seen_skips: list[float] = [math.nan]
        for n, picture in enumerate(stream_pictures()):
            if n >= 2:
                seen_skips.append(skips[n - 1])
            ring.push(picture, scores[: n + 1], seen_skips)
        self.assertTrue(math.isnan(ring.series()[N - 3]))
        self.assertFalse(math.isnan(ring.series()[21]))
        ring.finish(scores, skips)
        self.assertFalse(math.isnan(ring.series()[N - 3]))

    def test_the_ring_keeps_only_a_few_pictures(self) -> None:
        ring = streamed(stream_pictures(), *stream_scores(), PairRule())
        self.assertLessEqual(len(ring._pictures), cs_motion_flow.KEEP)

    def test_the_lag_lets_every_score_a_frame_needs_arrive(self) -> None:
        self.assertEqual(cs_motion_flow.LAG, cs_pair_rule.WINDOW + 1)

    def test_a_short_stream_is_unknown_throughout(self) -> None:
        for n in range(4):
            with self.subTest(n=n):
                pictures = stream_pictures()[:n]
                ring = streamed(pictures, [0.0] * n, [math.nan] * n, PairRule())
                self.assertEqual(len(ring.series()), n)
                self.assertTrue(all(v is math.nan for v in ring.series()))


if __name__ == "__main__":
    unittest.main()
