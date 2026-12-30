"""Tests for cs_categorize_reread: targeted extra-frame OCR re-read for borderline votes."""

from __future__ import annotations

import math
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_categorize_reread  # noqa: E402 - import follows the sys.path bootstrap above
from cs_categorize_types import ClipSource, DateVote  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap


def _clip(
    path: Path,
    *,
    start: float = 10.0,
    end: float = 22.0,
    stamp_box: tuple[int, int, int, int] | None = (10, 20, 40, 20),
) -> ClipSource:
    """Build a synthetic ClipSource for re-read unit tests."""
    return ClipSource(
        path=path,
        tape_slug="family",
        tape_name="tape.mp4",
        index=1,
        start=start,
        end=end,
        stamp_box=stamp_box,
    )


class NeedsRereadTests(unittest.TestCase):
    """needs_reread targets small-sample or borderline-confidence non-override votes."""

    def test_triggers_for_few_voters_and_borderline_share(self) -> None:
        d = date(2001, 12, 25)
        # 0 voters (bright background / missed stamp)
        self.assertTrue(
            cs_categorize_reread.needs_reread(
                DateVote(None, None, 0.0, 0, 0, ""), min_confidence=0.8
            )
        )
        # 2 voters (< 3)
        self.assertTrue(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 1.0, 2, 2, ""), min_confidence=0.8
            )
        )
        # 3/4 voters (0.5 <= share < 0.8, voters <= 6)
        self.assertTrue(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 0.75, 4, 3, ""), min_confidence=0.8
            )
        )

    def test_skips_confident_large_override_or_below_half_share(self) -> None:
        d = date(2001, 12, 25)
        # Already confident
        self.assertFalse(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 1.0, 4, 4, ""), min_confidence=0.8
            )
        )
        # Too many voters already (> 6)
        self.assertFalse(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 0.7, 10, 7, ""), min_confidence=0.8
            )
        )
        # Share below 0.5 with >= 3 voters
        self.assertFalse(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 0.4, 5, 2, ""), min_confidence=0.8
            )
        )
        # Override is never re-read
        self.assertFalse(
            cs_categorize_reread.needs_reread(
                DateVote(d, None, 1.0, 1, 1, "override", override=True),
                min_confidence=0.8,
            )
        )


class RereadTimesTests(unittest.TestCase):
    """reread_times spreads up to REREAD_SAMPLES points inside the clip."""

    def test_invalid_or_empty_duration_returns_empty(self) -> None:
        self.assertEqual(cs_categorize_reread.reread_times(0.0), ())
        self.assertEqual(cs_categorize_reread.reread_times(-1.0), ())
        self.assertEqual(cs_categorize_reread.reread_times(math.nan), ())
        self.assertEqual(cs_categorize_reread.reread_times(math.inf), ())

    def test_long_clip_leaves_tail_margin_and_short_clip_uses_full_span(self) -> None:
        long_times = cs_categorize_reread.reread_times(12.0)
        self.assertEqual(len(long_times), cs_categorize_reread.REREAD_SAMPLES)
        self.assertTrue(all(0.0 <= t < 11.5 for t in long_times))
        short_times = cs_categorize_reread.reread_times(0.8)
        self.assertEqual(len(short_times), cs_categorize_reread.REREAD_SAMPLES)
        self.assertTrue(all(0.0 <= t < 0.8 for t in short_times))


class RereadStampTests(unittest.TestCase):
    """reread_stamp crops stamp_box (or full frame), runs tesseract, and parses dates."""

    def test_reads_cropped_stamp_and_parses_date_and_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip_path = root / "clip.mp4"
            clip_path.write_bytes(b"mp4")
            scratch = root / "scratch"
            src = _clip(clip_path, start=100.0, end=112.0, stamp_box=(10, 20, 40, 20))
            frame = np.zeros((100, 120, 3), dtype=np.uint8)
            crop_shapes: list[tuple[int, int]] = []

            def fake_ocr(
                argv: list[str], *_a: object, **_kw: object
            ) -> subprocess.CompletedProcess[str]:
                img = cv2.imread(argv[1])
                assert img is not None
                crop_shapes.append((img.shape[0], img.shape[1]))
                return subprocess.CompletedProcess(argv, 0, "DEC 25 2001\n8:15AM\n", "")

            with (
                mock.patch("cs_titles.grab_frame", return_value=frame),
                mock.patch("cs_proc.run_bounded", side_effect=fake_ocr),
            ):
                got = cs_categorize_reread.reread_stamp(
                    src, ffmpeg="ffmpeg", tesseract="tesseract", scratch=scratch
                )
        self.assertEqual(len(got), cs_categorize_reread.REREAD_SAMPLES)
        self.assertEqual(set(crop_shapes), {(20, 40)})
        self.assertEqual(got[0].day, date(2001, 12, 25))
        self.assertEqual(got[0].stamp, datetime(2001, 12, 25, 8, 15, 0))
        self.assertGreaterEqual(got[0].t, 100.0)
        self.assertLess(got[0].t, 112.0)

    def test_full_frame_used_when_no_stamp_box_or_box_outside_frame(self) -> None:
        frame = np.zeros((60, 80, 3), dtype=np.uint8)
        for box in (None, (200, 200, 20, 20)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = _clip(root / "c.mp4", start=0.0, end=6.0, stamp_box=box)
                shapes: list[tuple[int, int]] = []

                def fake_ocr(
                    argv: list[str],
                    *_a: object,
                    _shapes: list[tuple[int, int]] = shapes,
                    **_kw: object,
                ) -> subprocess.CompletedProcess[str]:
                    img = cv2.imread(argv[1])
                    assert img is not None
                    _shapes.append((img.shape[0], img.shape[1]))
                    return subprocess.CompletedProcess(argv, 0, "AUG 11 2000\n", "")

                with (
                    mock.patch("cs_titles.grab_frame", return_value=frame),
                    mock.patch("cs_proc.run_bounded", side_effect=fake_ocr),
                ):
                    got = cs_categorize_reread.reread_stamp(
                        src,
                        ffmpeg="ffmpeg",
                        tesseract="tesseract",
                        scratch=root / "s",
                    )
            self.assertEqual(len(got), cs_categorize_reread.REREAD_SAMPLES)
            self.assertEqual(set(shapes), {(60, 80)})

    def test_skips_failed_or_undated_frames_and_handles_zero_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zero = _clip(root / "z.mp4", start=5.0, end=5.0)
            self.assertEqual(
                cs_categorize_reread.reread_stamp(
                    zero, ffmpeg="ffmpeg", tesseract="tesseract", scratch=root / "s0"
                ),
                (),
            )
            src = _clip(root / "c.mp4", start=0.0, end=6.0, stamp_box=None)
            frame = np.zeros((40, 40, 3), dtype=np.uint8)
            calls = 0

            def flaky_grab(*_a: object, **_kw: object) -> np.ndarray:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise ProcessError("ffmpeg failed")
                return frame

            ocr_outputs = iter(["garbage", "DEC 25 2001", "noise", "DEC 25 2001", ""])

            with (
                mock.patch("cs_titles.grab_frame", side_effect=flaky_grab),
                mock.patch(
                    "cs_proc.run_bounded",
                    side_effect=lambda argv, *_a, **_kw: subprocess.CompletedProcess(
                        argv, 0, next(ocr_outputs), ""
                    ),
                ),
            ):
                got = cs_categorize_reread.reread_stamp(
                    src, ffmpeg="ffmpeg", tesseract="tesseract", scratch=root / "s1"
                )
        self.assertEqual(len(got), 2)
        self.assertTrue(all(r.day == date(2001, 12, 25) for r in got))


if __name__ == "__main__":
    unittest.main()
