"""Edge-case tests for cs_locate: sparse-tape windowed persistence and left-edge expansion.

Complements test_cs_locate.py (which stays under the file-length cap) by exercising
low-duty-cycle stamped tapes and rare leading digits such as 2-digit months (10/11/12)
that appear in fewer than RECUR_MIN of sampled frames.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import cs_locate  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import StampBox  # noqa: E402 - import follows the sys.path bootstrap above

FRAME_W, FRAME_H = 320, 240
FRAMES = 30
SEED = 11

FONT = cv2.FONT_HERSHEY_SIMPLEX
SCALE = 0.7
INK_THICK, OUTLINE_THICK = 2, 4
OUTLINE_GRAY = 10
WHITE = 230
STAMP_ORIGIN = (60, 210)
STAMP_TEXT = "JUN 14 1997"
LEVEL_TOLERANCE = 8.0

TEXTURE_LOW, TEXTURE_HIGH = 40, 110
TEXTURE_SIGMA = 3.0
TEXTURE_STEP_PX = 5


def _texture(index: int) -> np.ndarray:
    """Frame `index`'s background: smooth dark noise shifted TEXTURE_STEP_PX per frame."""
    rng = np.random.default_rng(SEED)
    noise = rng.uniform(TEXTURE_LOW, TEXTURE_HIGH, (FRAME_H, FRAME_W))
    smooth = cv2.GaussianBlur(noise.astype(np.float32), (0, 0), TEXTURE_SIGMA)
    moved = np.roll(smooth, index * TEXTURE_STEP_PX, axis=(0, 1))
    return np.asarray(moved, dtype=np.uint8)


def _draw(frame: np.ndarray, text: str, origin: tuple[int, int], ink: int) -> None:
    """Burn `text` at `origin`: a dark outline, then the ink over it."""
    for gray, thick in ((OUTLINE_GRAY, OUTLINE_THICK), (ink, INK_THICK)):
        cv2.putText(frame, text, origin, FONT, SCALE, gray, thick, cv2.LINE_8)


def _text_rect(text: str, origin: tuple[int, int]) -> tuple[int, int, int, int]:
    """The (x0, y0, x1, y1) cv2 reports `text` drawn at `origin` covers, ink only."""
    (w, h), base = cv2.getTextSize(text, FONT, SCALE, INK_THICK)
    x, y = origin
    return x, y - h, x + w, y + base


def _covers(box: StampBox, rect: tuple[int, int, int, int]) -> bool:
    """Whether `box` holds all of `rect` (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = rect
    return box.x <= x0 and box.y <= y0 and box.x + box.w >= x1 and box.y + box.h >= y1


def _within(box: StampBox, rect: tuple[int, int, int, int], slack: int) -> bool:
    """Whether `box` lies inside `rect` grown by its padding plus `slack` pixels."""
    x0, y0, x1, y1 = rect
    pad_x, pad_y = cs_locate.PAD_X + slack, cs_locate.PAD_Y + slack
    return (
        box.x >= x0 - pad_x
        and box.y >= y0 - pad_y
        and box.x + box.w <= x1 + pad_x
        and box.y + box.h <= y1 + pad_y
    )


class WindowedPersistenceTests(unittest.TestCase):
    def test_sparse_stamp_at_tail_of_tape_is_located(self) -> None:
        # Stamp only on the last 5 of 30 frames (~16.7% of the tape).
        frames = [_texture(i) for i in range(FRAMES)]
        for i in range(FRAMES - 5, FRAMES):
            _draw(frames[i], STAMP_TEXT, STAMP_ORIGIN, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        rect = _text_rect(STAMP_TEXT, STAMP_ORIGIN)
        self.assertTrue(_covers(box, rect), box)
        self.assertTrue(_within(box, rect, OUTLINE_THICK), box)
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_sparse_stamp_in_middle_of_tape_is_located(self) -> None:
        # Stamp on 5 consecutive frames in the middle (straddling naive 10-frame chunks).
        frames = [_texture(i) for i in range(FRAMES)]
        for i in range(8, 13):
            _draw(frames[i], STAMP_TEXT, STAMP_ORIGIN, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        rect = _text_rect(STAMP_TEXT, STAMP_ORIGIN)
        self.assertTrue(_covers(box, rect), box)
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_sparse_stamp_beats_vertical_overscan_strip(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            frame[30 : FRAME_H - 30, FRAME_W - 22 : FRAME_W - 18] = WHITE
            if i >= FRAMES - 5:
                _draw(frame, STAMP_TEXT, STAMP_ORIGIN, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_within(box, _text_rect(STAMP_TEXT, STAMP_ORIGIN), 4), box)

    def test_brief_four_frame_graphic_on_unstamped_tape_returns_none(self) -> None:
        # A brief 4-frame graphic stays below WINDOW_RECUR_MIN (5/8) in an 8-frame window.
        frames = [_texture(i) for i in range(FRAMES)]
        for i in range(10, 14):
            _draw(frames[i], "HAPPY", (90, 90), WHITE)
        self.assertIsNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

    def test_sparse_strokes_inside_edge_margin_never_count(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        margin = cs_locate.EDGE_MARGIN
        for i in range(FRAMES - 5, FRAMES):
            _draw(frames[i], "12", (FRAME_W - margin + 2, FRAME_H - 2), WHITE)
        self.assertIsNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

    def test_short_frame_sequence_under_window_size_uses_global_share(self) -> None:
        # Fewer frames than WINDOW_SIZE falls back to global RECUR_MIN alone.
        frames = [_texture(i) for i in range(5)]
        for i in range(2):
            _draw(frames[i], STAMP_TEXT, STAMP_ORIGIN, WHITE)
        self.assertIsNotNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

        single = [_texture(i) for i in range(5)]
        _draw(single[0], STAMP_TEXT, STAMP_ORIGIN, WHITE)
        self.assertIsNone(cs_locate.persistence_box(single, FRAME_W, FRAME_H))


class LeftEdgeExpansionTests(unittest.TestCase):
    def test_rare_leading_tens_digit_is_not_clipped(self) -> None:
        # 27 frames show single-digit month (" 9. 4.87"), 3 frames (10%) show "10. 4.87".
        # Place the leading '1' 22 px left of the main date body (one character pitch).
        body_origin = (100, 210)
        lead_origin = (body_origin[0] - 22, body_origin[1])
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            _draw(frame, "0. 4.87", body_origin, WHITE)
            if i >= FRAMES - 3:
                _draw(frame, "1", lead_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_covers(box, _text_rect("1", lead_origin)), box)
        self.assertTrue(_covers(box, _text_rect("0. 4.87", body_origin)), box)
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_two_frame_leading_digit_is_included(self) -> None:
        # Even 2 of 30 frames (6.7%) with a leading '1' expands box.x to cover it.
        body_origin = (100, 210)
        lead_origin = (body_origin[0] - 22, body_origin[1])
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            _draw(frame, "1.30.87", body_origin, WHITE)
            if i < 2:
                _draw(frame, "1", lead_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_covers(box, _text_rect("1", lead_origin)), box)
        self.assertTrue(_covers(box, _text_rect("1.30.87", body_origin)), box)

    def test_single_frame_noise_left_of_stamp_does_not_expand_box(self) -> None:
        body_origin = (100, 210)
        lead_origin = (body_origin[0] - 22, body_origin[1])
        frames = [_texture(i) for i in range(FRAMES)]
        for frame in frames:
            _draw(frame, "9. 4.87", body_origin, WHITE)
        _draw(frames[0], "1", lead_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(
            _within(box, _text_rect("9. 4.87", body_origin), OUTLINE_THICK), box
        )

    def test_tiny_speckle_left_of_stamp_does_not_expand_box(self) -> None:
        body_origin = (100, 210)
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            _draw(frame, "9. 4.87", body_origin, WHITE)
            if i in (0, 10, 20):
                # Two isolated bright pixels (< LEFT_MIN_PIXELS) 25 px left of body.
                frame[200, body_origin[0] - 25] = WHITE
                frame[201, body_origin[0] - 25] = WHITE
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(
            _within(box, _text_rect("9. 4.87", body_origin), OUTLINE_THICK), box
        )

    def test_scattered_background_speckles_left_of_stamp_do_not_expand_box(
        self,
    ) -> None:
        # Six isolated speckles across the left strip exceed LEFT_MIN_PIXELS in sum,
        # but none forms a connected stroke component >= LEFT_MIN_PIXELS.
        body_origin = (100, 210)
        frames = [_texture(i) for i in range(FRAMES)]
        speckles = [
            (196, body_origin[0] - 30),
            (196, body_origin[0] - 20),
            (201, body_origin[0] - 26),
            (201, body_origin[0] - 14),
            (206, body_origin[0] - 28),
            (206, body_origin[0] - 18),
        ]
        for i, frame in enumerate(frames):
            _draw(frame, "9. 4.87", body_origin, WHITE)
            if i in (0, 10, 20):
                for y, x in speckles:
                    frame[y, x] = WHITE
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(
            _within(box, _text_rect("9. 4.87", body_origin), OUTLINE_THICK), box
        )

    def test_off_screen_left_strokes_do_not_expand_box(self) -> None:
        # A bright '1' left of the stamp only appears on 3 off-screen frames (below
        # WINDOW_RECUR_MIN, above LEFT_MIN_VOTES), so _expand_left must ignore it.
        body_origin = (100, 210)
        lead_origin = (body_origin[0] - 22, body_origin[1])
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            if i < 20:
                _draw(frame, "9. 4.87", body_origin, WHITE)
            elif i in (22, 24, 26):
                _draw(frame, "1", lead_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(
            _within(box, _text_rect("9. 4.87", body_origin), OUTLINE_THICK), box
        )

    def test_sparse_tail_stamp_with_rare_leading_digit(self) -> None:
        # Both fixes together: stamp only on last 5 frames, leading '1' on last 2.
        body_origin = (100, 210)
        lead_origin = (body_origin[0] - 22, body_origin[1])
        frames = [_texture(i) for i in range(FRAMES)]
        for i in range(FRAMES - 5, FRAMES):
            _draw(frames[i], "0. 4.87", body_origin, WHITE)
        for i in range(FRAMES - 2, FRAMES):
            _draw(frames[i], "1", lead_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_covers(box, _text_rect("1", lead_origin)), box)
        self.assertTrue(_covers(box, _text_rect("0. 4.87", body_origin)), box)
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)


if __name__ == "__main__":
    unittest.main()
