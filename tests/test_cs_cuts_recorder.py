"""Tests for cs_cuts' frame recorder: the pair detector's per-frame bookkeeping.

The recorder is driven here without PySceneDetect: synthetic numpy frames, a fake scorer
that returns a scripted sequence and, like the library's, leaves the last frame at the
frame it just scored, and a dict standing in for the library's record of the frame before.
The hold and motion series come from the real rings, checked against rings fed directly.
"""

from __future__ import annotations

import math
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_cuts  # noqa: E402 - import follows the sys.path bootstrap above
import cs_hold  # noqa: E402 - import follows the sys.path bootstrap above
import cs_motion_flow  # noqa: E402 - import follows the sys.path bootstrap above

# A full frame's size, as OpenCV hands it over (rows, columns, BGR), and the seed.
H, W = 240, 320
SEED = 17
# The rule the recorder's motion ring judges candidates by: the shipped defaults.
RULE = cs_cuts.DEFAULT_RULE
# A quiet background score, and a lone spike far past the single-frame rule's ratio.
QUIET = 2.0
SPIKE = 120.0
# The stream long enough for the spike's candidate to be judged and measured.
LONG = 24
SPIKE_AT = 12


def present(series: tuple[float, ...] | None) -> tuple[float, ...]:
    """`series`, which a recorder always fills; fails the test if it is None."""
    if series is None:
        raise AssertionError("the recorder left a series out")
    return series


def halve(frame: Any) -> Any:
    """Every second row and column of `frame`: a stand-in for the library's downscale."""
    return frame[::2, ::2]


class Timecode(NamedTuple):
    """The one attribute of PySceneDetect's FrameTimecode the recorder reads."""

    seconds: float


def frames(count: int, shape: tuple[int, ...] = (H, W, 3)) -> list[Any]:
    """`count` random uint8 color frames of `shape`."""
    rng = np.random.default_rng(SEED)
    return [rng.integers(0, 256, shape, dtype=np.uint8) for _ in range(count)]


def stamps(count: int) -> list[Timecode]:
    """One timecode a frame, at 30 frames a second."""
    return [Timecode(i / 30.0) for i in range(count)]


class Harness:
    """A recorder wired to a fake scorer and a dict-backed last frame, and its call log."""

    def __init__(self, values: list[float], shrink: Any = None) -> None:
        self.state: dict[str, Any] = {"last": None}
        # Each scorer call: (the last frame when called, the frame scored, its timecode).
        self.calls: list[tuple[Any, Any, Any]] = []
        self._values: Iterator[float] = iter(values)
        self.recorder = cs_cuts.FrameRecorder(
            RULE,
            score=self.score,
            get_last=lambda: self.state["last"],
            set_last=self.set_last,
            shrink=shrink or (lambda frame: frame),
        )

    def score(self, timecode: Any, frame: Any) -> float:
        """The next scripted value; leaves the last frame at `frame`, as the library does."""
        self.calls.append((self.state["last"], frame, timecode))
        self.state["last"] = frame
        return next(self._values)

    def set_last(self, frame: Any) -> None:
        """Swap the last frame, as the recorder does for a skip score."""
        self.state["last"] = frame

    def feed(self, pictures: list[Any]) -> None:
        """Process each frame in order, at its own timecode."""
        for stamp, frame in zip(stamps(len(pictures)), pictures, strict=True):
            self.recorder.process(stamp, frame)


class DownscaledTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sizes: list[int] = []
        self.resized: list[tuple[Any, tuple[int, int]]] = []

    def run_with(self, frame: Any, factor: float) -> Any:
        def factor_fn(size: int) -> float:
            self.sizes.append(size)
            return factor

        def resize_fn(img: Any, size: tuple[int, int]) -> Any:
            self.resized.append((img, size))
            return "resized"

        return cs_cuts.downscaled(frame, factor_fn, resize_fn)

    def test_a_factor_of_at_most_one_returns_the_frame_itself(self) -> None:
        frame = frames(1)[0]
        for factor in (1.0, 0.5):
            self.assertIs(self.run_with(frame, factor), frame)
        self.assertEqual(self.resized, [])

    def test_the_factor_is_asked_for_the_larger_side(self) -> None:
        self.run_with(frames(1)[0], 1.0)
        self.run_with(frames(1, (W, H, 3))[0], 1.0)
        self.assertEqual(self.sizes, [W, W])

    def test_a_larger_factor_resizes_to_the_rounded_size(self) -> None:
        frame = frames(1)[0]
        self.assertEqual(self.run_with(frame, 3.0), "resized")
        self.assertEqual(len(self.resized), 1)
        self.assertIs(self.resized[0][0], frame)
        self.assertEqual(
            self.resized[0][1], (max(1, round(W / 3.0)), max(1, round(H / 3.0)))
        )

    def test_a_tiny_frame_keeps_at_least_one_pixel_each_way(self) -> None:
        self.run_with(frames(1, (1, 1, 3))[0], 4.0)
        self.assertEqual(self.resized[0][1], (1, 1))


class ProcessTests(unittest.TestCase):
    def test_one_frame_records_its_score_and_time_and_no_skip(self) -> None:
        harness = Harness([7.5])
        harness.feed(frames(1))
        recorder = harness.recorder
        self.assertEqual(recorder.scores, [7.5])
        self.assertEqual(len(recorder.skips), 1)
        self.assertTrue(math.isnan(recorder.skips[0]))
        self.assertEqual(recorder.seconds, [0.0])
        self.assertEqual(len(harness.calls), 1)

    def test_the_first_frame_is_scored_against_no_frame(self) -> None:
        harness = Harness([0.0])
        harness.feed(frames(1))
        self.assertIsNone(harness.calls[0][0])

    def test_the_third_frame_scores_the_skip_of_the_second_against_the_first(
        self,
    ) -> None:
        pictures = frames(3)
        harness = Harness([0.0, 1.0, 2.0, 30.0])
        harness.feed(pictures)
        self.assertEqual(len(harness.calls), 4)
        before, scored, stamp = harness.calls[3]
        self.assertIs(before, pictures[0])
        self.assertIs(scored, pictures[2])
        self.assertEqual(stamp, Timecode(2 / 30.0))
        self.assertEqual(harness.recorder.scores, [0.0, 1.0, 2.0])
        self.assertTrue(math.isnan(harness.recorder.skips[0]))
        self.assertEqual(harness.recorder.skips[1:], [30.0])

    def test_after_a_skip_score_the_last_frame_is_the_newest_again(self) -> None:
        pictures = frames(3)
        harness = Harness([0.0, 1.0, 2.0, 30.0])
        harness.feed(pictures)
        self.assertIs(harness.state["last"], pictures[2])

    def test_each_score_is_against_the_frame_before(self) -> None:
        pictures = frames(4)
        harness = Harness([0.0, 1.0, 2.0, 30.0, 3.0, 31.0])
        harness.feed(pictures)
        befores = [call[0] for call in harness.calls]
        self.assertIs(befores[1], pictures[0])
        self.assertIs(befores[2], pictures[1])
        self.assertIs(befores[4], pictures[2])
        self.assertIs(befores[5], pictures[1])
        self.assertEqual(harness.recorder.skips[1:], [30.0, 31.0])

    def test_the_scorer_sees_the_shrunk_frame(self) -> None:
        pictures = frames(2)
        harness = Harness([0.0, 1.0], shrink=halve)
        harness.feed(pictures)
        self.assertEqual(harness.calls[1][1].shape, (H // 2, W // 2, 3))

    def test_seconds_are_floats_from_each_timecode(self) -> None:
        harness = Harness([0.0, 1.0])
        harness.recorder.process(Timecode(1), frames(1)[0])
        self.assertIsInstance(harness.recorder.seconds[0], float)


class ResultTests(unittest.TestCase):
    def test_no_frames_is_empty_throughout(self) -> None:
        result = Harness([]).recorder.result()
        self.assertEqual(result, cs_cuts.FrameScores((), (), (), (), ()))

    def test_one_frame_has_one_unknown_skip(self) -> None:
        harness = Harness([7.5])
        harness.feed(frames(1))
        result = harness.recorder.result()
        self.assertEqual(result.scores, (7.5,))
        self.assertEqual(len(result.skips), 1)
        self.assertTrue(math.isnan(result.skips[0]))
        self.assertEqual(result.seconds, (0.0,))

    def test_the_last_skip_is_padded_as_unknown(self) -> None:
        harness = Harness([0.0, 1.0, 2.0, 30.0])
        harness.feed(frames(3))
        skips = harness.recorder.result().skips
        self.assertEqual(len(skips), 3)
        self.assertEqual(skips[1], 30.0)
        self.assertTrue(math.isnan(skips[0]) and math.isnan(skips[2]))

    def test_the_hold_series_is_the_shrunk_frames_thumbnails(self) -> None:
        pictures = frames(8)
        harness = Harness([1.0] * 15, shrink=halve)
        harness.feed(pictures)
        ring = cs_hold.HoldRing()
        for frame in pictures:
            ring.push(cs_hold.gray_thumb(halve(frame)))
        got = present(harness.recorder.result().hold)
        self.assertEqual(len(got), len(pictures))
        np.testing.assert_array_equal(np.array(got), np.array(ring.series()))
        self.assertFalse(math.isnan(got[cs_hold.BEFORE]))

    def test_the_motion_series_is_measured_on_the_full_frames_at_candidates(
        self,
    ) -> None:
        pictures = frames(LONG)
        scores = [QUIET] * LONG
        scores[SPIKE_AT] = SPIKE
        # Each frame's plain score, then from the third frame on its skip score after it.
        script: list[float] = []
        for t, value in enumerate(scores):
            script.append(value)
            if t >= 2:
                script.append(QUIET)
        harness = Harness(script, shrink=halve)
        harness.feed(pictures)
        result = harness.recorder.result()
        ring = cs_motion_flow.MotionRing(RULE)
        skips_so_far: list[float] = [math.nan]
        for t, frame in enumerate(pictures):
            if t >= 2:
                skips_so_far.append(QUIET)
            ring.push(cs_motion_flow.half_gray(frame), scores[: t + 1], skips_so_far)
        ring.finish(scores, result.skips)
        self.assertEqual(result.scores, tuple(scores))
        motion = present(result.motion)
        self.assertEqual(len(motion), LONG)
        np.testing.assert_array_equal(np.array(motion), np.array(ring.series()))
        self.assertFalse(math.isnan(motion[SPIKE_AT]))


if __name__ == "__main__":
    unittest.main()
