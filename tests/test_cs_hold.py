"""Tests for cs_hold: how far the picture holds through each frame, for the flash rule.

Each sequence is built from small random gray pictures: a flash or an exposure jump keeps
the picture's shape, so the frame three back still correlates with every frame through it,
while a cut swaps the picture for another and the correlation falls.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_hold  # noqa: E402 - import follows the sys.path bootstrap above

# The pictures' size, and the seed every sequence draws from.
SHAPE = (16, 24)
SEED = 12
# The noise added to each frame of a held picture: the tape's own grain.
GRAIN = 4.0


def picture(rng: np.random.Generator) -> np.ndarray:
    """A random gray picture: a smooth gradient with texture, on 0-255."""
    return rng.uniform(0.0, 255.0, SHAPE)


def grain(base: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """`base` with fresh grain, as each frame of one held shot differs a little."""
    return base + rng.normal(0.0, GRAIN, SHAPE)


def holds(frames: list[np.ndarray]) -> tuple[float, ...]:
    """The hold series a ring fed `frames` in order gives."""
    ring = cs_hold.HoldRing()
    for frame in frames:
        ring.push(frame)
    return ring.series()


class CorrelationTests(unittest.TestCase):
    def test_an_affine_change_of_brightness_correlates_fully(self) -> None:
        a = picture(np.random.default_rng(SEED))
        self.assertAlmostEqual(cs_hold.correlation(a, 1.6 * a + 30.0), 1.0)

    def test_a_flat_frame_has_no_correlation(self) -> None:
        a = picture(np.random.default_rng(SEED))
        self.assertTrue(math.isnan(cs_hold.correlation(a, np.full(SHAPE, 9.0))))

    def test_an_inverted_picture_correlates_at_minus_one(self) -> None:
        a = picture(np.random.default_rng(SEED))
        self.assertAlmostEqual(cs_hold.correlation(a, 255.0 - a), -1.0)


class HoldSeriesTests(unittest.TestCase):
    def test_one_value_a_frame_unknown_three_at_the_start_and_two_at_the_end(
        self,
    ) -> None:
        rng = np.random.default_rng(SEED)
        base = picture(rng)
        found = holds([grain(base, rng) for _ in range(10)])
        self.assertEqual(len(found), 10)
        self.assertTrue(all(math.isnan(v) for v in found[:3] + found[-2:]))
        self.assertTrue(all(v > 0.95 for v in found[3:-2]), found)

    def test_a_flash_that_returns_holds(self) -> None:
        rng = np.random.default_rng(SEED)
        base = picture(rng)
        frames = [grain(base, rng) for _ in range(12)]
        frames[6] = 1.8 * frames[6] + 40.0
        self.assertGreater(holds(frames)[6], 0.9)

    def test_an_exposure_jump_holds(self) -> None:
        rng = np.random.default_rng(SEED)
        base = picture(rng)
        frames = [grain(base, rng) for _ in range(6)]
        frames += [grain(0.6 * base + 20.0, rng) for _ in range(6)]
        self.assertGreater(holds(frames)[6], 0.9)

    def test_a_cut_to_another_picture_does_not_hold(self) -> None:
        rng = np.random.default_rng(SEED)
        first, second = picture(rng), picture(rng)
        frames = [grain(first, rng) for _ in range(6)]
        frames += [grain(second, rng) for _ in range(6)]
        self.assertLess(holds(frames)[6], 0.2)

    def test_a_flat_frame_in_the_window_makes_the_hold_unknown(self) -> None:
        rng = np.random.default_rng(SEED)
        base = picture(rng)
        frames = [grain(base, rng) for _ in range(12)]
        frames[6] = np.zeros(SHAPE)
        found = holds(frames)
        # Frames 4 to 9 each hold frame 6 in their window, frame 3 does not.
        self.assertTrue(all(math.isnan(v) for v in found[4:10]), found)
        self.assertGreater(found[3], 0.95)

    def test_a_short_sequence_is_unknown_throughout(self) -> None:
        rng = np.random.default_rng(SEED)
        for n in range(6):
            with self.subTest(n=n):
                found = holds([picture(rng) for _ in range(n)])
                self.assertEqual(len(found), n)
                self.assertTrue(all(math.isnan(v) for v in found))

    def test_every_unknown_value_is_the_one_nan_object(self) -> None:
        # The signals file reads a null back as math.nan, so a round trip compares equal.
        found = holds([np.zeros(SHAPE)] * 8)
        self.assertTrue(all(v is math.nan for v in found))


class ThumbTests(unittest.TestCase):
    def test_a_color_frame_becomes_a_small_gray_picture(self) -> None:
        frame = np.zeros((480, 720, 3), dtype=np.uint8)
        frame[:, 360:] = (0, 0, 255)
        thumb = cs_hold.gray_thumb(frame)
        self.assertEqual(thumb.shape, (cs_hold.HOLD_H, cs_hold.HOLD_W))
        self.assertLess(thumb[:, 0].max(), 1.0)
        self.assertGreater(thumb[:, -1].min(), 50.0)


if __name__ == "__main__":
    unittest.main()
