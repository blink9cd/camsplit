"""Tests for cs_synth: frame rendering, the stamp, the ground truth, and the audio."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_synth  # noqa: E402 - import follows the sys.path bootstrap above
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above

W, H, FPS = 160, 120, 30000 / 1001


def _rng() -> np.random.Generator:
    return np.random.default_rng(1)


class StampTests(unittest.TestCase):
    def test_morning_stamp(self) -> None:
        self.assertEqual(
            cs_synth.stamp_lines(datetime(1997, 6, 14, 15, 41, 7)),
            ("3:41:07PM", "JUN 14 1997"),
        )

    def test_noon_is_twelve_pm(self) -> None:
        self.assertEqual(
            cs_synth.stamp_lines(datetime(2001, 6, 2, 12, 0, 0)),
            ("12:00:00PM", "JUN 2 2001"),
        )

    def test_midnight_is_twelve_am(self) -> None:
        self.assertEqual(
            cs_synth.stamp_lines(datetime(2002, 9, 2, 0, 0, 0))[0], "12:00:00AM"
        )

    def test_evening_stamp(self) -> None:
        self.assertEqual(
            cs_synth.stamp_lines(datetime(2001, 12, 12, 19, 25, 40))[0], "7:25:40PM"
        )


def _stamp_centers(lines: tuple[str, str], height: int = 480) -> list[list[float]]:
    """Per stamp line, the x centers of its white glyphs, on a black 4:3 frame."""
    width = height * 4 // 3
    frame = np.zeros((height, width, 3), np.uint8)
    cs_synth._draw_stamp(frame, lines)
    white = (frame == 255).all(axis=-1)
    rows = np.flatnonzero(white.any(axis=1))
    split = int(np.flatnonzero(np.diff(rows) > 1)[0]) + 1  # the gap between the lines
    out = []
    for band in (rows[:split], rows[split:]):
        cols = np.flatnonzero(white[band[0] : band[-1] + 1].any(axis=0))
        runs = np.split(cols, np.flatnonzero(np.diff(cols) > 1) + 1)
        out.append([float(r.mean()) for r in runs])
    return out


class FixedPitchStampTests(unittest.TestCase):
    def test_pitch_is_about_the_glyph_height(self) -> None:
        pitch = cs_synth.stamp_pitch(480)
        self.assertEqual(pitch, 20)
        self.assertLess(cs_synth.stamp_pitch(240), pitch)

    def test_glyph_centers_are_one_pitch_apart(self) -> None:
        pitch = cs_synth.stamp_pitch(480)
        for centers in _stamp_centers(("8888888", "8888888888")):
            gaps = np.diff(centers)
            np.testing.assert_allclose(gaps, pitch, atol=1.0)

    def test_narrow_and_wide_glyphs_share_the_grid(self) -> None:
        # "1" is narrow and "M" wide in a proportional font; both sit in one cell.
        pitch = cs_synth.stamp_pitch(480)
        time_centers, date_centers = _stamp_centers(("1M1M1M1", "M1M1M1M"))
        np.testing.assert_allclose(np.diff(time_centers), pitch, atol=1.0)
        np.testing.assert_allclose(np.diff(date_centers), pitch, atol=1.0)

    def test_a_space_takes_a_whole_cell(self) -> None:
        pitch = cs_synth.stamp_pitch(480)
        time_centers, date_centers = _stamp_centers(("8  8", "8 8"))
        self.assertAlmostEqual(time_centers[1] - time_centers[0], 3 * pitch, delta=1.0)
        self.assertAlmostEqual(date_centers[1] - date_centers[0], 2 * pitch, delta=1.0)

    def test_both_lines_share_one_grid(self) -> None:
        # Different glyph widths per column, so a proportional layout would misalign them.
        time_centers, date_centers = _stamp_centers(("8888", "1M18"))
        np.testing.assert_allclose(time_centers, date_centers, atol=2.0)


class RenderTests(unittest.TestCase):
    def test_every_kind_is_hxwx3_uint8(self) -> None:
        for seg in (*cs_synth.DEFAULT_RECIPE, Segment("black", 1.0)):
            frame = cs_synth.render_frame(seg, 3, FPS, W, H, _rng())
            self.assertEqual((frame.shape, frame.dtype), ((H, W, 3), np.uint8))

    def test_blue_frame_is_blue(self) -> None:
        frame = cs_synth.render_frame(Segment("blue", 1.0), 0, FPS, W, H, _rng())
        mean = frame[: H // 2].reshape(-1, 3).mean(axis=0)
        np.testing.assert_allclose(mean, (0, 0, 255), atol=1)

    def test_black_frame_is_dark_gray(self) -> None:
        frame = cs_synth.render_frame(Segment("black", 1.0), 0, FPS, W, H, _rng())
        self.assertTrue((frame == 16).all())

    def test_two_snow_frames_from_one_generator_differ(self) -> None:
        rng = _rng()
        snow = Segment("snow", 1.0)
        first = cs_synth.render_frame(snow, 0, FPS, W, H, rng)
        second = cs_synth.render_frame(snow, 1, FPS, W, H, rng)
        self.assertFalse(np.array_equal(first, second))
        self.assertTrue((first[..., 0] == first[..., 2]).all())

    def test_patterns_differ_strongly(self) -> None:
        epoch = datetime(2000, 1, 1)
        a = cs_synth.render_frame(Segment("rec", 1, epoch, 0), 5, FPS, W, H, _rng())
        b = cs_synth.render_frame(Segment("rec", 1, epoch, 1), 5, FPS, W, H, _rng())
        diff = np.abs(a.astype(int) - b.astype(int)).mean()
        self.assertGreater(diff, 40)

    def test_rec_frames_move(self) -> None:
        seg = Segment("rec", 1, datetime(2000, 1, 1), 2)
        a = cs_synth.render_frame(seg, 0, FPS, W, H, _rng())
        b = cs_synth.render_frame(seg, 10, FPS, W, H, _rng())
        self.assertFalse(np.array_equal(a, b))

    def test_stamp_is_drawn_only_with_an_epoch(self) -> None:
        stamped = Segment("rec", 1, datetime(2000, 1, 1), 0)
        bare = Segment("rec", 1, None, 0)
        a = cs_synth.render_frame(stamped, 0, FPS, W, H, _rng())
        b = cs_synth.render_frame(bare, 0, FPS, W, H, _rng())
        bottom = slice(H // 2, H)
        self.assertFalse(np.array_equal(a[bottom], b[bottom]))
        self.assertTrue((a[bottom] == 255).all(axis=-1).any())


class TruthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = cs_synth.truth_of(cs_synth.DEFAULT_RECIPE)

    def test_segments_tile_the_tape(self) -> None:
        segs = self.truth["segments"]
        assert isinstance(segs, list)
        self.assertEqual(segs[0]["start"], 0.0)
        for before, after in zip(segs, segs[1:], strict=False):
            self.assertEqual(before["end"], after["start"])
        total = sum(s["end"] - s["start"] for s in segs)
        self.assertAlmostEqual(total, 26.7, places=6)
        self.assertEqual(self.truth["duration"], 26.7)
        self.assertEqual(segs[1]["epoch"], "1997-06-14T15:41:07")
        self.assertIsNone(segs[0]["epoch"])

    def test_four_clips_with_their_spans_and_one_short(self) -> None:
        self.assertEqual(
            self.truth["clips"],
            [
                {"index": 1, "start": 1.5, "end": 7.5, "flags": []},
                {"index": 2, "start": 7.5, "end": 12.5, "flags": []},
                {"index": 3, "start": 14.5, "end": 23.5, "flags": []},
                {"index": 4, "start": 23.5, "end": 24.7, "flags": ["short"]},
            ],
        )

    def test_three_boundaries_in_tape_order(self) -> None:
        self.assertEqual(
            self.truth["boundaries"],
            [
                {"kind": "cut+clock", "at": 7.5},
                {"kind": "gap", "start": 12.5, "end": 14.5},
                {"kind": "cut+clock", "at": 23.5},
            ],
        )

    def test_one_rejection(self) -> None:
        self.assertEqual(
            self.truth["rejected"], [{"at": 19.5, "reason": "clock continuous"}]
        )

    def test_junk_at_both_ends_is_trimmed(self) -> None:
        self.assertEqual(
            self.truth["trimmed"],
            [{"start": 0.0, "end": 1.5}, {"start": 24.7, "end": 26.7}],
        )

    def test_truth_is_json_serializable(self) -> None:
        json.dumps(self.truth)

    def test_adjacent_junk_merges_into_one_gap(self) -> None:
        epoch = datetime(2000, 1, 1)
        recipe = (
            Segment("rec", 3, epoch),
            Segment("blue", 1),
            Segment("black", 1),
            Segment("rec", 3, epoch),
        )
        truth = cs_synth.truth_of(recipe)
        self.assertEqual(
            truth["boundaries"], [{"kind": "gap", "start": 3.0, "end": 5.0}]
        )
        self.assertEqual(truth["trimmed"], [])

    def test_rec_without_epoch_is_a_plain_cut(self) -> None:
        # With no stamp on one side, only the picture cut is there to see.
        epoch = datetime(2000, 1, 1)
        for first, second in ((None, None), (epoch, None), (None, epoch)):
            recipe = (Segment("rec", 3, first), Segment("rec", 3, second))
            truth = cs_synth.truth_of(recipe)
            self.assertEqual(truth["boundaries"], [{"kind": "cut", "at": 3.0}])
            self.assertEqual(truth["rejected"], [])

    def _junction(self, jump_s: float) -> dict[str, object]:
        """The truth of two 3 s recs whose second stamp is `jump_s` off continuity."""
        epoch = datetime(2000, 1, 1, 12)
        after = epoch + timedelta(seconds=3 + jump_s)
        return cs_synth.truth_of((Segment("rec", 3, epoch), Segment("rec", 3, after)))

    def test_small_forward_jump_is_rejected(self) -> None:
        truth = self._junction(1.0)
        self.assertEqual(truth["boundaries"], [])
        self.assertEqual(truth["rejected"], [{"at": 3.0, "reason": "clock continuous"}])
        self.assertEqual(len(truth["clips"]), 1)  # type: ignore[arg-type]

    def test_forward_jump_at_the_threshold_is_rejected(self) -> None:
        self.assertEqual(self._junction(cs_synth.JUMP_FORWARD_S)["boundaries"], [])

    def test_large_forward_jump_is_cut_and_clock(self) -> None:
        truth = self._junction(5.0)
        self.assertEqual(truth["boundaries"], [{"kind": "cut+clock", "at": 3.0}])
        self.assertEqual(truth["rejected"], [])

    def test_backward_jump_past_the_threshold_is_cut_and_clock(self) -> None:
        for jump in (-1.5, -3.0, -3600.0):
            with self.subTest(jump=jump):
                self.assertEqual(
                    self._junction(jump)["boundaries"],
                    [{"kind": "cut+clock", "at": 3.0}],
                )

    def test_small_backward_jump_is_rejected(self) -> None:
        self.assertEqual(self._junction(-cs_synth.JUMP_BACKWARD_S)["boundaries"], [])

    def test_jump_thresholds_mirror_decide_defaults(self) -> None:
        self.assertEqual(
            (cs_synth.JUMP_FORWARD_S, cs_synth.JUMP_BACKWARD_S), (2.0, 1.0)
        )

    def test_two_second_clip_is_never_short_after_any_lead(self) -> None:
        # Rounded float times subtracted could put a 2.0 s clip at 1.9999999.
        epoch = datetime(2000, 1, 1)
        for tenths in range(1, 400):
            lead = tenths / 10
            with self.subTest(lead=lead):
                truth = cs_synth.truth_of(
                    (Segment("snow", lead), Segment("rec", 2.0, epoch))
                )
                clips = truth["clips"]
                assert isinstance(clips, list)
                self.assertEqual(clips[0]["flags"], [])

    def test_segments_carry_their_frame_grid(self) -> None:
        segs = self.truth["segments"]
        assert isinstance(segs, list)
        counts = cs_synth.frame_counts(cs_synth.DEFAULT_RECIPE, FPS)
        self.assertEqual([s["frames"] for s in segs], counts)
        self.assertEqual(segs[0]["first_frame"], 0)
        for before, after in zip(segs, segs[1:], strict=False):
            self.assertEqual(
                before["first_frame"] + before["frames"], after["first_frame"]
            )

    def test_frame_grid_follows_the_given_rate(self) -> None:
        truth = cs_synth.truth_of((Segment("snow", 2.0),), fps=25.0)
        segs = truth["segments"]
        assert isinstance(segs, list)
        self.assertEqual(segs[0]["frames"], 50)

    def test_all_junk_has_no_clips(self) -> None:
        truth = cs_synth.truth_of((Segment("snow", 2), Segment("blue", 1)))
        self.assertEqual((truth["clips"], truth["boundaries"]), ([], []))
        self.assertEqual(truth["trimmed"], [{"start": 0.0, "end": 3.0}])


class FrameCountTests(unittest.TestCase):
    def test_counts_follow_cumulative_time(self) -> None:
        counts = cs_synth.frame_counts(cs_synth.DEFAULT_RECIPE, FPS)
        self.assertEqual(sum(counts), round(26.7 * FPS))
        self.assertEqual(len(counts), len(cs_synth.DEFAULT_RECIPE))


class AudioTests(unittest.TestCase):
    def test_each_kind_has_its_sound(self) -> None:
        recipe = (
            Segment("rec", 0.5, None, 1),
            Segment("snow", 0.5),
            Segment("blue", 0.5),
            Segment("black", 0.5),
        )
        # 25 fps puts every 0.5 s edge on a frame, so each segment is half a second.
        audio = cs_synth.render_audio(recipe, _rng(), 25.0)
        half = cs_synth.AUDIO_RATE // 2
        self.assertEqual((audio.dtype, audio.size), (np.int16, 4 * half))
        rec, snow, blue, black = (audio[i * half : (i + 1) * half] for i in range(4))
        self.assertGreater(int(np.abs(rec).max()), 9000)
        self.assertFalse(np.array_equal(rec, snow))
        self.assertGreater(int(np.abs(snow).max()), 9000)
        self.assertFalse(blue.any() or black.any())

    def test_audio_cuts_on_the_frame_grid(self) -> None:
        # 1.5 s at 29.97 fps is 45 frames, 1.5015 s: the audio must match the frames.
        recipe = (Segment("rec", 1.0, None, 0), Segment("snow", 0.5))
        counts = cs_synth.sample_counts(recipe, FPS)
        frames = cs_synth.frame_counts(recipe, FPS)
        self.assertEqual(frames, [30, 15])
        self.assertEqual(
            counts,
            [
                round(30 / FPS * 48000),
                round(45 / FPS * 48000) - round(30 / FPS * 48000),
            ],
        )
        self.assertEqual(cs_synth.render_audio(recipe, _rng(), FPS).size, sum(counts))


if __name__ == "__main__":
    unittest.main()
