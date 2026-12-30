"""Tests for cs_poster: representative poster frame selection and MP4 cover-art muxing."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_clean  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_poster  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import ProcessError  # noqa: E402 - same bootstrap

HAS_TOOLS = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
LIVE_TIMEOUT_S = 60.0


def _sharp_frame(mean_level: int = 128) -> np.ndarray:
    """A high-contrast checkerboard BGR image centered around `mean_level`."""
    img = np.full((64, 64, 3), max(0, mean_level - 40), dtype=np.uint8)
    for y in range(0, 64, 4):
        for x in range(0, 64, 4):
            if ((x // 4) + (y // 4)) % 2 == 0:
                img[y : y + 4, x : x + 4] = min(255, mean_level + 40)
    return img


def _solid_frame(bgr: tuple[int, int, int]) -> np.ndarray:
    """A flat solid-color BGR image."""
    img = np.empty((64, 64, 3), dtype=np.uint8)
    img[:, :] = bgr
    return img


class PosterTimestampsTests(unittest.TestCase):
    def test_non_positive_or_non_finite_duration_yields_empty(self) -> None:
        for bad in (0.0, -5.0, float("nan"), float("inf")):
            with self.subTest(duration=bad):
                self.assertEqual(cs_poster.poster_timestamps(bad), ())

    def test_short_clip_uses_midpoint(self) -> None:
        self.assertEqual(cs_poster.poster_timestamps(1.0), (0.5,))
        self.assertEqual(cs_poster.poster_timestamps(2.0), (1.0,))

    def test_medium_and_long_clips_sample_three_points_in_first_quarter_clamped(
        self,
    ) -> None:
        self.assertEqual(cs_poster.poster_timestamps(10.0), (0.5, 1.25, 2.0))
        self.assertEqual(cs_poster.poster_timestamps(60.0), (1.6, 4.0, 6.4))
        self.assertEqual(cs_poster.poster_timestamps(300.0), (1.6, 4.0, 6.4))


class FrameScoringTests(unittest.TestCase):
    def test_empty_frame_scores_zero(self) -> None:
        self.assertEqual(
            cs_poster.score_frame(np.empty((0, 0, 3), dtype=np.uint8)), 0.0
        )

    def test_flat_black_white_and_blue_frames_score_zero(self) -> None:
        for bgr in ((0, 0, 0), (255, 255, 255), (200, 40, 20)):
            with self.subTest(bgr=bgr):
                self.assertEqual(cs_poster.score_frame(_solid_frame(bgr)), 0.0)

    def test_sharp_well_lit_frame_beats_blurry_dark_and_blown_out(self) -> None:
        sharp = _sharp_frame(128)
        blurry = cv2.GaussianBlur(sharp, (15, 15), 5.0)
        dark = _sharp_frame(10)
        mid_dark = _sharp_frame(25)
        blown = _sharp_frame(245)
        mid_bright = _sharp_frame(228)

        sharp_score = cs_poster.score_frame(sharp)
        self.assertGreater(sharp_score, cs_poster.score_frame(blurry))
        self.assertGreater(sharp_score, cs_poster.score_frame(dark))
        self.assertGreater(sharp_score, cs_poster.score_frame(mid_dark))
        self.assertGreater(sharp_score, cs_poster.score_frame(blown))
        self.assertGreater(sharp_score, cs_poster.score_frame(mid_bright))

    def test_grayscale_frame_is_scored_directly(self) -> None:
        gray = cv2.cvtColor(_sharp_frame(128), cv2.COLOR_BGR2GRAY)
        self.assertGreater(cs_poster.score_frame(gray), 0.0)


class PosterArgvTests(unittest.TestCase):
    def test_extract_frame_argv_uses_mp4_demuxer_and_maps_first_video(self) -> None:
        argv = cs_poster.extract_frame_argv(
            "ffmpeg", Path("clip.mp4"), 1.25, Path("p.jpg")
        )
        self.assertIn("-ss", argv)
        self.assertEqual(argv[argv.index("-ss") + 1], "1.250")
        self.assertIn("-f", argv)
        self.assertEqual(argv[argv.index("-i") - 1], "mp4")
        self.assertEqual(argv[argv.index("-map") + 1], "0:v:0")
        self.assertEqual(argv[-1], "file:p.jpg")

    def test_mux_poster_argv_copies_video_and_audio_and_sets_attached_pic(self) -> None:
        argv = cs_poster.mux_poster_argv(
            "ffmpeg", Path("clip.mp4"), Path("p.jpg"), Path("out.mp4")
        )
        joined = " ".join(argv)
        for piece in (
            "-map 0:v:0 -map 0:a? -map 1:v:0",
            "-c:v:0 copy -c:a copy -c:v:1 mjpeg",
            "-disposition:v:1 attached_pic",
            "-movflags +faststart",
        ):
            self.assertIn(piece, joined)
        self.assertEqual(argv[-1], "file:out.mp4")


class AttachPosterUnitTests(unittest.TestCase):
    def test_pick_best_poster_selects_highest_scoring_frame(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            clip = scratch / "clip.mp4"
            clip.write_bytes(b"mp4")
            frames = [_solid_frame((0, 0, 0)), _sharp_frame(128), _sharp_frame(10)]
            call_idx = 0

            def fake_runner(
                argv: Sequence[str], _timeout: float
            ) -> subprocess.CompletedProcess[str]:
                nonlocal call_idx
                out = Path(argv[-1].removeprefix("file:"))
                cv2.imwrite(str(out), frames[call_idx])
                call_idx += 1
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            best = cs_poster.pick_best_poster(
                "ffmpeg", clip, 10.0, scratch, runner=fake_runner
            )
            self.assertEqual(best, scratch / "poster_1.jpg")

    def test_pick_best_poster_skips_errors_missing_and_corrupt_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            clip = scratch / "clip.mp4"
            clip.write_bytes(b"mp4")
            step = 0

            def fake_runner(
                argv: Sequence[str], _timeout: float
            ) -> subprocess.CompletedProcess[str]:
                nonlocal step
                out = Path(argv[-1].removeprefix("file:"))
                step += 1
                if step == 1:
                    raise ProcessError("extract failed")
                if step == 2:
                    # Does not write file
                    return subprocess.CompletedProcess(list(argv), 0, "", "")
                # Writes corrupt non-image bytes
                out.write_bytes(b"not a jpeg")
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            best = cs_poster.pick_best_poster(
                "ffmpeg", clip, 10.0, scratch, runner=fake_runner
            )
            self.assertIsNone(best)

    def test_attach_poster_replaces_clip_atomically_on_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            clip.write_bytes(b"original")

            def fake_runner(
                argv: Sequence[str], _timeout: float
            ) -> subprocess.CompletedProcess[str]:
                out = Path(argv[-1].removeprefix("file:"))
                if out.suffix == ".jpg":
                    cv2.imwrite(str(out), _sharp_frame(128))
                else:
                    out.write_bytes(b"tagged-mp4")
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            ok = cs_poster.attach_poster("ffmpeg", clip, 1.0, runner=fake_runner)
            self.assertTrue(ok)
            self.assertEqual(clip.read_bytes(), b"tagged-mp4")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["clip.mp4"])

    def test_attach_poster_returns_false_gracefully_on_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            clip.write_bytes(b"original")

            # Zero duration -> no candidates
            self.assertFalse(
                cs_poster.attach_poster(
                    "ffmpeg",
                    clip,
                    0.0,
                    runner=lambda a, _t: subprocess.CompletedProcess(
                        list(a), 0, "", ""
                    ),
                )
            )
            self.assertEqual(clip.read_bytes(), b"original")

            # Mux raises ProcessError -> returns False, leaves clip intact
            def fail_mux(
                argv: Sequence[str], _timeout: float
            ) -> subprocess.CompletedProcess[str]:
                out = Path(argv[-1].removeprefix("file:"))
                if out.suffix == ".jpg":
                    cv2.imwrite(str(out), _sharp_frame(128))
                    return subprocess.CompletedProcess(list(argv), 0, "", "")
                raise ProcessError("mux failed")

            self.assertFalse(
                cs_poster.attach_poster("ffmpeg", clip, 1.0, runner=fail_mux)
            )
            self.assertEqual(clip.read_bytes(), b"original")

            # Mux writes empty file -> returns False, leaves clip intact
            def empty_mux(
                argv: Sequence[str], _timeout: float
            ) -> subprocess.CompletedProcess[str]:
                out = Path(argv[-1].removeprefix("file:"))
                if out.suffix == ".jpg":
                    cv2.imwrite(str(out), _sharp_frame(128))
                else:
                    out.write_bytes(b"")
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            self.assertFalse(
                cs_poster.attach_poster("ffmpeg", clip, 1.0, runner=empty_mux)
            )
            self.assertEqual(clip.read_bytes(), b"original")


@unittest.skipUnless(HAS_TOOLS, "ffmpeg and ffprobe are needed for live poster tests")
class PosterLiveTests(unittest.TestCase):
    def test_clean_attaches_poster_and_reclean_ignores_attached_pic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            clips = root / "run-01" / "clips"
            clips.mkdir(parents=True)
            src = clips / "clip01.mp4"
            cs_proc.run(
                [
                    "ffmpeg", "-v", "error", "-nostdin", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k",
                    cs_proc.ffmpeg_file(src),
                ],
                LIVE_TIMEOUT_S,
            )  # fmt: skip

            # First clean: attaches poster
            first_dir, first_run = cs_clean_run.clean_clips(
                clips, cs_clean.CleanSettings(), tool_version="1.0.0"
            )
            self.assertEqual([r.ok for r in first_run.results], [True])
            cleaned = first_dir / "clip01.mp4"

            # Verify ffprobe sees exactly one attached_pic mjpeg stream
            probe_out = cs_proc.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries",
                    "stream=codec_type,codec_name:stream_disposition=attached_pic",
                    "-of", "json", cs_proc.ffmpeg_file(cleaned),
                ],
                LIVE_TIMEOUT_S,
            ).stdout  # fmt: skip
            streams = json.loads(probe_out)["streams"]
            attached = [
                s for s in streams if s.get("disposition", {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(attached), 1)
            self.assertEqual(attached[0]["codec_name"], "mjpeg")

            # cs_probe ignores attached_pic and returns the real video geometry
            facts = cs_probe.probe(cleaned)
            self.assertEqual((facts.width, facts.height), (160, 120))
            self.assertTrue(facts.has_audio)

            # Re-clean the already-tagged clip: must succeed cleanly with 1 attached_pic
            reclean_clips = root / "run-02" / "clips"
            reclean_clips.mkdir(parents=True)
            shutil.copy2(cleaned, reclean_clips / "clip01.mp4")
            reclean_dir, reclean_run = cs_clean_run.clean_clips(
                reclean_clips, cs_clean.CleanSettings(audio=False), tool_version="1.0.0"
            )
            self.assertEqual([r.ok for r in reclean_run.results], [True])
            recleaned = reclean_dir / "clip01.mp4"
            re_out = cs_proc.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries",
                    "stream=codec_type,codec_name:stream_disposition=attached_pic",
                    "-of", "json", cs_proc.ffmpeg_file(recleaned),
                ],
                LIVE_TIMEOUT_S,
            ).stdout  # fmt: skip
            re_streams = json.loads(re_out)["streams"]
            re_attached = [
                s
                for s in re_streams
                if s.get("disposition", {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(re_attached), 1)


if __name__ == "__main__":
    unittest.main()
