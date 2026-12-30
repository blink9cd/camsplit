"""Unit tests for cs_compile_poster: representative poster-frame extraction and scoring."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile_poster  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import ProcessError  # noqa: E402 - same bootstrap


def _write_jpeg(path: Path, image: np.ndarray) -> None:
    """Write a BGR uint8 numpy array to `path` as JPEG."""
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    path.write_bytes(encoded.tobytes())


class PosterTests(unittest.TestCase):
    def test_poster_timestamps_sample_three_points_in_first_quarter(self) -> None:
        self.assertEqual(cs_compile_poster.poster_timestamps(20.0), (1.0, 3.0, 5.0))
        self.assertEqual(cs_compile_poster.poster_timestamps(0.0), (0.0,))
        self.assertEqual(cs_compile_poster.poster_timestamps(-2.0), (0.0,))

    def test_score_poster_image_prefers_sharp_well_lit_over_blurry_or_black(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Black frame with sharp white edge (dark luma should be penalized).
            dark = np.zeros((120, 160, 3), dtype=np.uint8)
            dark[55:65, 75:85] = 200
            dark_path = root / "dark.jpg"
            _write_jpeg(dark_path, dark)

            # Uniform gray frame (zero sharpness).
            flat = np.full((120, 160, 3), 128, dtype=np.uint8)
            flat_path = root / "flat.jpg"
            _write_jpeg(flat_path, flat)

            # Sharp mid-luma checkerboard frame.
            sharp = np.full((120, 160, 3), 90, dtype=np.uint8)
            sharp[::4, ::4] = 190
            sharp[2::4, 2::4] = 40
            sharp_path = root / "sharp.jpg"
            _write_jpeg(sharp_path, sharp)

            # Missing / corrupt file returns None.
            bad_path = root / "bad.jpg"
            bad_path.write_bytes(b"not-a-jpeg")

            s_dark = cs_compile_poster.score_poster_image(dark_path)
            s_flat = cs_compile_poster.score_poster_image(flat_path)
            s_sharp = cs_compile_poster.score_poster_image(sharp_path)
            self.assertIsNotNone(s_dark)
            self.assertIsNotNone(s_flat)
            self.assertIsNotNone(s_sharp)
            assert s_dark is not None and s_flat is not None and s_sharp is not None
            self.assertGreater(s_sharp, s_flat)
            self.assertGreater(s_sharp, s_dark)
            self.assertIsNone(cs_compile_poster.score_poster_image(bad_path))
            self.assertIsNone(
                cs_compile_poster.score_poster_image(root / "missing.jpg")
            )

    def test_extract_poster_frame_picks_sharpest_candidate_and_handles_failures(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            flat = np.full((120, 160, 3), 120, dtype=np.uint8)
            sharp = np.full((120, 160, 3), 100, dtype=np.uint8)
            sharp[::4, ::4] = 200
            calls = 0

            def fake_run(
                argv: Sequence[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                nonlocal calls
                del timeout
                out_jpg = Path(str(argv[-1]).removeprefix("file:"))
                calls += 1
                if calls == 1:
                    _write_jpeg(out_jpg, flat)
                elif calls == 2:
                    _write_jpeg(out_jpg, sharp)
                else:
                    raise ProcessError("seek past EOF")
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            chosen = cs_compile_poster.extract_poster_frame(
                "ffmpeg", Path("clip.mp4"), 10.0, work, runner=fake_run
            )
            self.assertEqual(chosen, work / "poster_1.jpg")
            self.assertEqual(calls, 3)

            # When every candidate fails, extract_poster_frame returns None cleanly.
            def always_fail(
                argv: Sequence[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                del argv, timeout
                raise ProcessError("decode failed")

            self.assertIsNone(
                cs_compile_poster.extract_poster_frame(
                    "ffmpeg", Path("clip.mp4"), 10.0, work, runner=always_fail
                )
            )


if __name__ == "__main__":
    unittest.main()
