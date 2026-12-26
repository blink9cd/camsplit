"""Tests for cs_locate: the stroke map, the stroke-persistence box, its level, the
sample times, and locating the stamp through a fake ffmpeg.

Every picture is generated here: a smooth texture that moves from frame to frame, with
text drawn over it by cv2.putText.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_glyphs  # noqa: E402 - import follows the sys.path bootstrap above
import cs_locate  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import (  # noqa: E402 - import follows the sys.path bootstrap above
    MissingToolError,
)
from cs_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    ProbeFacts,
    StampBox,
)

# A registered profile, never an @settings decorator: a fuzzing campaign that re-applies
# its own settings to each property is refused by Hypothesis on a decorated one.
settings.register_profile(
    "cs_locate_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_locate_properties")

TAPE = Path("tape.mp4")
FRAME_W, FRAME_H = 320, 240
FACTS = ProbeFacts(
    duration=10.0, fps=29.97, width=FRAME_W, height=FRAME_H, has_audio=True
)
FRAMES = 30
SEED = 7

# The drawn stamp: Hershey simplex, a dark outline under the ink, no antialiasing so
# the ink is one gray. The camcorders' stamps run from gray (~165-175) to white (~230).
FONT = cv2.FONT_HERSHEY_SIMPLEX
SCALE = 0.7
INK_THICK, OUTLINE_THICK = 2, 4
OUTLINE_GRAY = 10
WHITE, GRAY = 230, 175
STAMP_ORIGIN = (40, 210)
STAMP_TEXT = "JUN 14 1997"
LEVEL_TOLERANCE = 8.0

# The texture: dark, smooth noise, shifted a few pixels every frame.
TEXTURE_LOW, TEXTURE_HIGH = 40, 110
TEXTURE_SIGMA = 3.0
TEXTURE_STEP_PX = 5


def _texture(index: int) -> np.ndarray:
    """Frame `index`'s background: a smooth dark texture moved TEXTURE_STEP_PX a frame."""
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


def _stamp_frames(ink: int = WHITE, shown: int = FRAMES) -> list[np.ndarray]:
    """FRAMES textured frames, the stamp drawn in `ink` on the first `shown` of them."""
    frames = []
    for i in range(FRAMES):
        frame = _texture(i)
        if i < shown:
            _draw(frame, STAMP_TEXT, STAMP_ORIGIN, ink)
        frames.append(frame)
    return frames


# A soft-rimmed stamp: upright bars of WHITE ink, each side an inner and an outer rim
# that grade toward a dark outline, shown in the first SOFT_SHOWN frames; every third
# frame's picture is lifted bright, which leaves the outer rim too faint to light.
RIM_INNER, RIM_OUTER = 210, 185
# One bar's columns, left to right, as grays; the bars repeat every SOFT_PITCH px.
SOFT_BAR = (
    [OUTLINE_GRAY] * 2 + [RIM_OUTER, RIM_INNER] + [WHITE] * 3 + [RIM_INNER, RIM_OUTER]
    + [OUTLINE_GRAY] * 2
)  # fmt: skip
SOFT_PITCH, SOFT_BARS = 16, 12
SOFT_ROWS = (190, 210)
SOFT_SHOWN = 20
BRIGHT_EVERY, BRIGHT_LIFT = 3, 130


def _soft_rim_frames() -> list[np.ndarray]:
    """FRAMES textured frames, every BRIGHT_EVERY-th lifted, the soft stamp on the first."""
    frames = []
    for i in range(FRAMES):
        lift = BRIGHT_LIFT if i % BRIGHT_EVERY == BRIGHT_EVERY - 1 else 0
        frame = np.clip(_texture(i).astype(np.int32) + lift, 0, 255).astype(np.uint8)
        if i < SOFT_SHOWN:
            top, bottom = SOFT_ROWS
            for bar in range(SOFT_BARS):
                left = STAMP_ORIGIN[0] + bar * SOFT_PITCH
                frame[top:bottom, left : left + len(SOFT_BAR)] = SOFT_BAR
        frames.append(frame)
    return frames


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


class StrokeMapTests(unittest.TestCase):
    def test_a_bright_stroke_on_dark_lights_and_a_flat_field_does_not(self) -> None:
        gray = np.full((20, 20), 60, dtype=np.uint8)
        # A line lifts its own 9x9 mean by up to 9/81 of its step, so the step is
        # well past the contrast.
        gray[10, 5:15] = 60 + 2 * cs_locate.STROKE_CONTRAST
        strokes = cs_locate.stroke_map(gray)
        self.assertTrue(strokes[10, 5:15].all())
        self.assertEqual(int(strokes.sum()), 10)

    def test_a_step_just_at_the_contrast_does_not_light(self) -> None:
        # One bright pixel in a 9x9 window lifts the mean by 1/81 of its step; a step of
        # exactly the contrast plus that share sits on the threshold, which is strict.
        gray = np.zeros((9, 9), dtype=np.float64)
        window = (2 * cs_locate.STROKE_RADIUS + 1) ** 2
        gray[4, 4] = cs_locate.STROKE_CONTRAST * window / (window - 1)
        self.assertFalse(cs_locate.stroke_map(gray)[4, 4])

    def test_the_box_mean_repeats_the_edge(self) -> None:
        # A frame that is bright to its border: replicated edges keep the border dark.
        gray = np.full((12, 12), 200, dtype=np.uint8)
        self.assertFalse(cs_locate.stroke_map(gray).any())


class PersistenceBoxTests(unittest.TestCase):
    def test_the_on_screen_share_reaches_the_steady_share(self) -> None:
        # _level relies on it: a shown frame lights ON_SCREEN_SHARE of the pixels, so some
        # pixel is lit in STEADY_MIN of the shown frames and its median never runs empty.
        self.assertGreaterEqual(cs_glyphs.ON_SCREEN_SHARE, cs_locate.STEADY_MIN)

    def test_a_white_stamp_is_boxed_at_its_level(self) -> None:
        # A white 230 stamp; the level measures near 230.
        box = cs_locate.persistence_box(_stamp_frames(WHITE), FRAME_W, FRAME_H)
        assert box is not None
        rect = _text_rect(STAMP_TEXT, STAMP_ORIGIN)
        self.assertTrue(_covers(box, rect), box)
        self.assertTrue(_within(box, rect, OUTLINE_THICK), box)
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_a_gray_stamp_is_boxed_at_its_level(self) -> None:
        box = cs_locate.persistence_box(_stamp_frames(GRAY), FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_covers(box, _text_rect(STAMP_TEXT, STAMP_ORIGIN)), box)
        self.assertAlmostEqual(box.level, GRAY, delta=LEVEL_TOLERANCE)

    def test_the_box_covers_the_stamp_only(self) -> None:
        # Moving texture, a title in 20% of frames, a bright edge line.
        frames = _stamp_frames(WHITE)
        for i in range(0, FRAMES, 5):
            _draw(frames[i], "HAPPY", (90, 90), WHITE)
        for frame in frames:
            frame[4, :] = 250
            frame[:, FRAME_W - 6] = 250
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        rect = _text_rect(STAMP_TEXT, STAMP_ORIGIN)
        self.assertTrue(_covers(box, rect), box)
        self.assertTrue(_within(box, rect, OUTLINE_THICK), box)

    def test_words_a_cell_and_a_half_apart_are_one_box(self) -> None:
        # A stamp's words sit 1.5 cells (~35 px at a 23 px pitch) apart.
        gap = 35
        words = ("JUN", "14", "1997")
        frames = [_texture(i) for i in range(FRAMES)]
        x = STAMP_ORIGIN[0]
        rects = []
        for word in words:
            for frame in frames:
                _draw(frame, word, (x, STAMP_ORIGIN[1]), WHITE)
            rects.append(_text_rect(word, (x, STAMP_ORIGIN[1])))
            x = rects[-1][2] + gap
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        for rect in rects:
            self.assertTrue(_covers(box, rect), (box, rect))

    def test_nothing_recurring_gives_no_box(self) -> None:
        # Moving texture, and a title in a fifth of the frames: nothing reaches 0.3.
        frames = [_texture(i) for i in range(FRAMES)]
        for i in range(0, FRAMES, 5):
            _draw(frames[i], "HAPPY", (90, 90), WHITE)
        self.assertIsNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

    def test_no_frames_give_no_box(self) -> None:
        self.assertIsNone(cs_locate.persistence_box([], FRAME_W, FRAME_H))

    def test_strokes_in_exactly_the_minimum_share_recur(self) -> None:
        # Spread stamps evenly so local windows stay under WINDOW_RECUR_MIN and the
        # global RECUR_MIN boundary is tested in isolation.
        shown = round(FRAMES * cs_locate.RECUR_MIN)
        for count, expect in ((shown, True), (shown - 1, False)):
            picks = {i * FRAMES // count for i in range(count)}
            frames = [_texture(i) for i in range(FRAMES)]
            for i in picks:
                _draw(frames[i], STAMP_TEXT, STAMP_ORIGIN, WHITE)
            box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
            self.assertEqual(box is not None, expect)

    def test_a_stamp_under_the_steady_share_still_measures_its_ink(self) -> None:
        # Shown in 0.4 of frames: no pixel reaches STEADY_MIN, so the level falls back to
        # the stroke-lit samples of the recurring pixels, which are the ink's own.
        frames = _stamp_frames(WHITE, shown=12)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_strokes_inside_the_edge_margin_never_count(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        margin = cs_locate.EDGE_MARGIN
        for frame in frames:
            _draw(frame, "12", (FRAME_W - margin + 2, FRAME_H - 2), WHITE)
        self.assertIsNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

    def test_a_frame_of_another_size_is_left_out_of_the_share(self) -> None:
        # Ninety odd frames vote for nothing and do not count: the thirty stamped ones
        # are the whole share, as a missing grab would leave them.
        frames = _stamp_frames(WHITE)
        odd = [np.zeros((FRAME_H // 2, FRAME_W), dtype=np.uint8)] * (FRAMES * 3)
        box = cs_locate.persistence_box(frames + odd, FRAME_W, FRAME_H)
        self.assertEqual(box, cs_locate.persistence_box(frames, FRAME_W, FRAME_H))

    def test_only_frames_of_another_size_give_no_box(self) -> None:
        odd = [np.zeros((FRAME_H // 2, FRAME_W), dtype=np.uint8)] * FRAMES
        self.assertIsNone(cs_locate.persistence_box(odd, FRAME_W, FRAME_H))

    def test_a_stamp_on_screen_half_the_time_measures_its_ink(self) -> None:
        # Shown in 15 of 30 frames, its strokes reach STEADY_MIN exactly; the level is
        # the ink's, from the frames the stroke lit in, not mid-gray from the others.
        frames = _stamp_frames(WHITE, shown=15)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_a_soft_rimmed_stamp_is_banded_around_its_rim_too(self) -> None:
        # Shown in two thirds of the frames, its outer rim lit as a stroke only over a
        # dark picture: the rim is steady among the frames showing the stamp but not
        # among all of them, so measuring the always-lit core alone sets the band too
        # high to hold the rim.
        box = cs_locate.persistence_box(_soft_rim_frames(), FRAME_W, FRAME_H)
        assert box is not None
        grays = np.array([RIM_OUTER, RIM_INNER, WHITE], dtype=np.float32)
        self.assertTrue(cs_glyphs.band_mask(grays, box.level).all(), box.level)

    def test_a_stamp_whose_parts_never_show_together_measures_its_ink(self) -> None:
        # Each word in its own third of the frames: no frame lights half the recurring
        # strokes, so the level is read from the frames each stroke lit in.
        frames = [_texture(i) for i in range(FRAMES)]
        x = STAMP_ORIGIN[0]
        for part, word in enumerate(("JUN", "14", "1997")):
            for i in range(part * FRAMES // 3, (part + 1) * FRAMES // 3):
                _draw(frames[i], word, (x, STAMP_ORIGIN[1]), WHITE)
            x = _text_rect(word, (x, STAMP_ORIGIN[1]))[2] + 12
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertAlmostEqual(box.level, WHITE, delta=LEVEL_TOLERANCE)

    def test_lines_closer_than_the_growth_are_one_region(self) -> None:
        # A two-line stamp, time over date, a line apart: growing 8 px down joins them.
        frames = _stamp_frames(WHITE)
        time_origin = (STAMP_ORIGIN[0], STAMP_ORIGIN[1] - 30)
        for frame in frames:
            _draw(frame, "3:41:07PM", time_origin, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_covers(box, _text_rect("3:41:07PM", time_origin)), box)
        self.assertTrue(_covers(box, _text_rect(STAMP_TEXT, STAMP_ORIGIN)), box)

    def test_the_strongest_region_wins_over_a_weaker_one(self) -> None:
        # A short word recurring in every frame far from the stamp holds fewer votes.
        frames = _stamp_frames(WHITE)
        for frame in frames:
            _draw(frame, "1", (250, 60), WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_within(box, _text_rect(STAMP_TEXT, STAMP_ORIGIN), 4), box)

    def test_a_weaker_region_found_later_never_replaces_the_stamp(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        high = (STAMP_ORIGIN[0], 100)
        for frame in frames:
            _draw(frame, STAMP_TEXT, high, WHITE)
            _draw(frame, "1", (250, 200), WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_within(box, _text_rect(STAMP_TEXT, high), 4), box)

    def test_equal_regions_keep_the_first_in_reading_order(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        first, second = (200, 60), (40, 180)
        for frame in frames:
            _draw(frame, "12", first, WHITE)
            _draw(frame, "12", second, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_within(box, _text_rect("12", first), 4), box)

    def test_vertical_overscan_strip_is_rejected_for_horizontal_stamp(self) -> None:
        # A tall bright vertical bar just inside EDGE_MARGIN has more raw votes than
        # a stamp shown in half the frames, but its vertical shape disqualifies it.
        frames = [_texture(i) for i in range(FRAMES)]
        for i, frame in enumerate(frames):
            frame[30 : FRAME_H - 30, FRAME_W - 22 : FRAME_W - 18] = WHITE
            if i >= FRAMES // 2:
                _draw(frame, STAMP_TEXT, STAMP_ORIGIN, WHITE)
        box = cs_locate.persistence_box(frames, FRAME_W, FRAME_H)
        assert box is not None
        self.assertTrue(_within(box, _text_rect(STAMP_TEXT, STAMP_ORIGIN), 4), box)

    def test_only_vertical_strip_returns_none(self) -> None:
        frames = [_texture(i) for i in range(FRAMES)]
        for frame in frames:
            frame[30 : FRAME_H - 30, FRAME_W - 22 : FRAME_W - 18] = WHITE
        self.assertIsNone(cs_locate.persistence_box(frames, FRAME_W, FRAME_H))


@st.composite
def _frame_sets(draw: st.DrawFn) -> tuple[list[np.ndarray], int, int]:
    """Up to ten frames of one size, each a copy of one base frame or its own noise."""
    width = draw(st.integers(min_value=1, max_value=48))
    height = draw(st.integers(min_value=1, max_value=48))
    pixels = hnp.arrays(np.uint8, (height, width))
    base = draw(pixels)
    copies = st.one_of(st.just(base), pixels)
    frames = draw(st.lists(copies, max_size=10))
    return frames, width, height


class PersistenceBoxPropertyTests(unittest.TestCase):
    @given(_frame_sets())
    def test_fuzz_persistence_box(
        self, case: tuple[list[np.ndarray], int, int]
    ) -> None:
        frames, width, height = case
        box = cs_locate.persistence_box(frames, width, height)
        if box is None:
            return
        self.assertGreaterEqual(min(box.x, box.y), 0)
        self.assertGreater(min(box.w, box.h), 0)
        self.assertLessEqual(box.x + box.w, width)
        self.assertLessEqual(box.y + box.h, height)
        self.assertTrue(0 <= box.level <= 255)


class SampleTimesTests(unittest.TestCase):
    def test_samples_sit_at_the_middle_of_equal_slices(self) -> None:
        self.assertEqual(cs_locate.sample_times(10.0, 4), [1.25, 3.75, 6.25, 8.75])


# A fake ffmpeg that copies a prepared frame to its last argument (a file: URL),
# refusing to overwrite (as `-n` does), and logs its argv; skipping any sample listed in
# SKIP.
_FFMPEG_GRAB = """\
import json, os, shutil, sys
out = sys.argv[-1].removeprefix("file:")
with open(os.path.join(os.path.dirname(out), "ffmpeg.log"), "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if os.path.basename(out) not in {skip!r}:
    with open({frame!r}, "rb") as src, open(out, "xb") as dst:
        shutil.copyfileobj(src, dst)
"""


class LocateStampTests(_fakes.FakeToolsCase):
    def _tools(self, frame: bytes, skip: tuple[str, ...] = ()) -> None:
        source = self.tmp / "frame.pgm"
        source.write_bytes(frame)
        body = _FFMPEG_GRAB.format(skip=set(skip), frame=str(source))
        self._fake("ffmpeg", body)

    def _log(self) -> list[list[str]]:
        lines = (self.scratch / "ffmpeg.log").read_text().splitlines()
        return [json.loads(line) for line in lines]

    @staticmethod
    def _pgm(gray: np.ndarray) -> bytes:
        """`gray` as binary PGM bytes, the format the grab asks ffmpeg for."""
        height, width = gray.shape
        return f"P5\n{width} {height}\n255\n".encode() + gray.tobytes()

    def test_the_stamp_is_found_from_evenly_spaced_samples(self) -> None:
        frame = _stamp_frames(WHITE)[0]
        self._tools(self._pgm(frame))
        box = cs_locate.locate_stamp(TAPE, FACTS, self.scratch)
        self.assertEqual(box, cs_locate.persistence_box([frame], FRAME_W, FRAME_H))
        calls = self._log()
        self.assertEqual(len(calls), cs_locate.LOCATE_SAMPLES)
        first = calls[0]
        self.assertEqual(first[:4], ["-v", "error", "-n", "-ss"])
        self.assertAlmostEqual(float(first[4]), cs_locate.sample_times(10.0, 30)[0], 3)
        self.assertEqual(
            first[5:],
            ["-format_whitelist", cs_probe.FORMAT_WHITELIST, "-f", "mp4",
             "-i", f"file:{TAPE}", "-frames:v", "1", "-pix_fmt", "gray",
             f"file:{self.scratch / 'locate_01.pgm'}"],
        )  # fmt: skip
        self.assertTrue((self.scratch / "locate_30.pgm").is_file())

    def test_a_sample_with_no_frame_is_left_out_of_the_vote(self) -> None:
        # Six grabbed frames all show the stamp: the share is of frames grabbed.
        frame = _stamp_frames(WHITE)[0]
        skipped = tuple(f"locate_{n:02d}.pgm" for n in range(1, 25))
        self._tools(self._pgm(frame), skip=skipped)
        box = cs_locate.locate_stamp(TAPE, FACTS, self.scratch)
        self.assertEqual(box, cs_locate.persistence_box([frame], FRAME_W, FRAME_H))

    def test_no_frame_grabbed_gives_no_box(self) -> None:
        skipped = tuple(f"locate_{n:02d}.pgm" for n in range(1, 31))
        self._tools(b"", skip=skipped)
        self.assertIsNone(cs_locate.locate_stamp(TAPE, FACTS, self.scratch))

    def test_an_unreadable_grab_is_left_out_of_the_vote(self) -> None:
        self._tools(b"not a picture")
        self.assertIsNone(cs_locate.locate_stamp(TAPE, FACTS, self.scratch))

    def test_every_grab_carries_its_timeout_and_no_ocr_runs(self) -> None:
        def run(
            argv: list[str], timeout: float, *, memory_limit: int = 0
        ) -> subprocess.CompletedProcess[str]:
            del memory_limit
            Path(argv[-1].removeprefix("file:")).write_bytes(b"P5\n1 1\n255\n\x00")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with (
            mock.patch.object(cs_locate.cs_proc, "run_bounded", side_effect=run) as ran,
            mock.patch.object(
                cs_locate.cs_proc, "require_tool", side_effect=lambda name: name
            ) as required,
        ):
            cs_locate.locate_stamp(TAPE, FACTS, self.scratch)
        self.assertEqual(ran.call_count, cs_locate.LOCATE_SAMPLES)
        timeouts = {call.args[1] for call in ran.call_args_list}
        self.assertEqual(timeouts, {cs_locate.LOCATE_TIMEOUT_S})
        tools = {call.args[0][0] for call in ran.call_args_list}
        self.assertEqual(tools, {"ffmpeg"})
        self.assertEqual([c.args[0] for c in required.call_args_list], ["ffmpeg"])

    def test_missing_ffmpeg_is_named(self) -> None:
        with self.assertRaisesRegex(MissingToolError, "ffmpeg"):
            cs_locate.locate_stamp(TAPE, FACTS, self.scratch)


if __name__ == "__main__":
    unittest.main()
