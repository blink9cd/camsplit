"""Tests for cs_frames: the per-frame feature math, the ffmpeg argv, plane decoding
through a fake ffmpeg, and the features of a live synthetic tape's junk and picture."""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _fakes  # noqa: E402 - import follows the sys.path bootstrap above
import cs_frames  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth_write  # noqa: E402 - import follows the sys.path bootstrap above
from cs_errors import (  # noqa: E402 - import follows the sys.path bootstrap above
    MissingToolError,
    UsageError,
)
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above
from cs_types import FrameFeatures  # noqa: E402 - same bootstrap

# A small plane for the pure tests: big enough for neighbor differences in both axes.
PLANE_SHAPE = (8, 12)
RNG_SEED = 11
TAPE = Path("tape.mp4")


def _plane(value: int) -> np.ndarray:
    """A uniform uint8 plane of PLANE_SHAPE holding `value` everywhere."""
    return np.full(PLANE_SHAPE, value, dtype=np.uint8)


class FeaturesOfTests(unittest.TestCase):
    def test_a_uniform_plane_has_no_spread_and_no_noise(self) -> None:
        f = cs_frames.features_of(_plane(90), _plane(128), _plane(128), None, 0.5)
        self.assertEqual(f.y_std, 0.0)
        self.assertEqual(f.noise, 0.0)
        self.assertEqual(f.v_noise, 0.0)
        self.assertEqual(f.row_jump, 0.0)
        self.assertEqual(f.y_mean, 90.0)
        self.assertEqual(f.t, 0.5)

    def test_a_random_plane_is_noisy(self) -> None:
        rng = np.random.default_rng(RNG_SEED)
        y = rng.integers(0, 256, size=(64, 96), dtype=np.uint8)
        f = cs_frames.features_of(y, _plane(128), _plane(128), None, 0.0)
        self.assertGreater(f.noise, 60)
        self.assertGreater(f.v_noise, 60)

    def test_noise_is_the_horizontal_neighbor_difference_without_wrapping(self) -> None:
        # Columns alternate 0 and 200: every horizontal step is 200, every vertical one 0.
        # In uint8, 0 - 200 would wrap to 56, so this also proves the math is signed.
        y = np.tile(np.array([0, 200], dtype=np.uint8), (4, 3))
        f = cs_frames.features_of(y, y, y, None, 0.0)
        self.assertEqual(f.noise, 200.0)
        self.assertEqual(f.v_noise, 0.0)
        self.assertEqual(f.row_jump, 0.0)

    def test_v_noise_and_row_jump_measure_vertical_steps_without_wrapping(self) -> None:
        # Rows alternate 0 and 200: horizontal diff is 0, vertical diff and row jump are 200.
        y = np.tile(np.array([[0], [200]], dtype=np.uint8), (3, 4))
        f = cs_frames.features_of(y, _plane(128), _plane(128), None, 0.0)
        self.assertEqual(f.noise, 0.0)
        self.assertEqual(f.v_noise, 200.0)
        self.assertEqual(f.row_jump, 200.0)

    def test_motion_is_zero_without_a_previous_plane(self) -> None:
        f = cs_frames.features_of(_plane(10), _plane(128), _plane(128), None, 0.0)
        self.assertEqual(f.motion, 0.0)

    def test_motion_is_the_mean_absolute_difference(self) -> None:
        previous = _plane(100)
        y = _plane(100)
        # Half the plane falls by 60, which would wrap in uint8 arithmetic.
        y[:, : PLANE_SHAPE[1] // 2] = 40
        f = cs_frames.features_of(y, _plane(128), _plane(128), previous, 0.0)
        self.assertEqual(f.motion, 30.0)

    def test_chroma_means(self) -> None:
        f = cs_frames.features_of(_plane(16), _plane(240), _plane(110), None, 0.0)
        self.assertEqual(f.u_mean, 240.0)
        self.assertEqual(f.v_mean, 110.0)

    def test_every_feature_is_a_plain_float(self) -> None:
        f = cs_frames.features_of(_plane(1), _plane(2), _plane(3), _plane(4), 0.1)
        for value in (
            f.y_mean,
            f.y_std,
            f.u_mean,
            f.v_mean,
            f.noise,
            f.motion,
            f.v_noise,
            f.row_jump,
        ):
            self.assertIs(type(value), float)


class FrameArgvTests(unittest.TestCase):
    def _argv(self, **kw: object) -> list[str]:
        return cs_frames.frame_argv(
            "ffmpeg", TAPE, fps=10.0, width=96, height=64, pix_fmt="yuv444p",
            scale_flags="neighbor", **kw,  # type: ignore[arg-type]
        )  # fmt: skip

    def _filter(self, argv: list[str]) -> str:
        return argv[argv.index("-vf") + 1]

    def test_the_filter_samples_scales_and_formats(self) -> None:
        self.assertEqual(
            self._filter(self._argv()),
            "fps=10.0:round=up,scale=96:64:flags=neighbor,format=yuv444p",
        )

    def test_a_crop_comes_before_the_scale(self) -> None:
        vf = self._filter(self._argv(crop=(640, 400, 0, 40)))
        self.assertEqual(
            vf,
            "fps=10.0:round=up,crop=640:400:0:40,scale=96:64:flags=neighbor,format=yuv444p",
        )
        self.assertLess(vf.index("crop="), vf.index("scale="))

    def test_quiet_input_then_raw_output_to_the_pipe(self) -> None:
        argv = self._argv()
        self.assertEqual(
            argv[:9],
            [
                "ffmpeg",
                "-v",
                "error",
                "-format_whitelist",
                cs_probe.FORMAT_WHITELIST,
                "-f",
                "mp4",
                "-i",
                f"file:{TAPE}",
            ],
        )
        self.assertEqual(argv[-5:], ["-f", "rawvideo", "-pix_fmt", "yuv444p", "pipe:1"])


def _frames_body(nbytes: int, count: int, tail: int = 0) -> str:
    """A fake ffmpeg writing `count` frames of `nbytes`, frame i filled with byte i.

    `tail` extra bytes after them stand for a cut-short last frame.
    """
    return (
        "import sys\n"
        f"for i in range({count}):\n"
        f"    sys.stdout.buffer.write(bytes([i]) * {nbytes})\n"
        f"sys.stdout.buffer.write(b'x' * {tail})\n"
    )


class FakeFfmpegCase(unittest.TestCase):
    """A temporary folder whose bin/ is the whole PATH, so no host ffmpeg can run."""

    def setUp(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"PATH": str(self.bin)}))
        self.enterContext(mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()))
        _fakes.patch_windows_memory_limit(self)

    def _fake(self, body: str) -> None:
        _fakes.write_fake_tool(self.bin, "ffmpeg", body)


class IterPlanesTests(FakeFfmpegCase):
    def test_gray_frames_are_height_by_width_stamped_by_index(self) -> None:
        self._fake(_frames_body(4 * 6, 3, tail=5))
        got = list(
            cs_frames.iter_planes(
                TAPE, fps=4.0, width=6, height=4, pix_fmt="gray", timeout=30
            )
        )
        self.assertEqual([t for t, _ in got], [0.0, 0.25, 0.5])
        self.assertEqual([a.shape for _, a in got], [(4, 6)] * 3)
        self.assertEqual([int(a[0, 0]) for _, a in got], [0, 1, 2])

    def test_yuv444p_frames_are_three_planes(self) -> None:
        self._fake(_frames_body(3 * 2 * 4, 2))
        got = list(
            cs_frames.iter_planes(
                TAPE, fps=10.0, width=4, height=2, pix_fmt="yuv444p", timeout=30
            )
        )
        self.assertEqual([a.shape for _, a in got], [(3, 2, 4)] * 2)
        self.assertEqual(got[1][0], 0.1)

    def test_an_unknown_pixel_format_is_refused(self) -> None:
        with self.assertRaisesRegex(UsageError, "rgb24"):
            next(
                cs_frames.iter_planes(
                    TAPE, fps=1.0, width=2, height=2,
                    pix_fmt="rgb24",  # type: ignore[arg-type]
                    timeout=30,
                )
            )  # fmt: skip

    def test_missing_ffmpeg_is_named(self) -> None:
        with self.assertRaisesRegex(MissingToolError, "ffmpeg"):
            next(cs_frames.stream_features(TAPE, 1.0))


class StreamFeaturesTests(FakeFfmpegCase):
    def test_features_carry_time_and_the_previous_planes_motion(self) -> None:
        frame = 3 * cs_frames.FEATURE_W * cs_frames.FEATURE_H
        self._fake(_frames_body(frame, 3))
        got = list(cs_frames.stream_features(TAPE, 0.3))
        self.assertEqual([f.t for f in got], [0.0, 0.1, 0.2])
        self.assertEqual([f.motion for f in got], [0.0, 1.0, 1.0])
        self.assertEqual([f.y_mean for f in got], [0.0, 1.0, 2.0])

    def test_the_timeout_is_two_minutes_or_twice_the_duration(self) -> None:
        for duration, expected in ((10.0, 120.0), (600.0, 1200.0)):
            with mock.patch.object(
                cs_frames, "iter_planes", return_value=iter(())
            ) as planes:
                list(cs_frames.stream_features(TAPE, duration))
            self.assertEqual(planes.call_args.kwargs["timeout"], expected)

    def test_it_asks_for_neighbor_scaled_yuv444p_at_the_feature_size(self) -> None:
        with mock.patch.object(
            cs_frames, "iter_planes", return_value=iter(())
        ) as planes:
            list(cs_frames.stream_features(TAPE, 1.0))
        kw = planes.call_args.kwargs
        self.assertEqual(
            (kw["fps"], kw["width"], kw["height"], kw["pix_fmt"]),
            (cs_frames.SAMPLE_FPS, cs_frames.FEATURE_W, cs_frames.FEATURE_H, "yuv444p"),
        )
        self.assertEqual(kw.get("scale_flags", "neighbor"), "neighbor")


# The live tape: snow 1 s, rec 2 s, blue 1 s, rec 2 s.
LIVE_W, LIVE_H = 160, 120
LIVE_RECIPE = (
    Segment("snow", 1.0),
    Segment("rec", 2.0, datetime(2000, 1, 1, 10, 0, 0), 0),
    Segment("blue", 1.0),
    Segment("rec", 2.0, datetime(2000, 1, 1, 11, 0, 0), 1),
)
LIVE_DURATION = 6.0
# How far from a segment's edges a "middle" sample must sit, past encoder and fps slop.
EDGE_MARGIN_S = 0.25
SAMPLE_COUNT_SLACK = 2


def _middle(
    features: list[FrameFeatures], start: float, end: float
) -> list[FrameFeatures]:
    """The samples strictly inside (start, end) after trimming EDGE_MARGIN_S off each end."""
    return [f for f in features if start + EDGE_MARGIN_S <= f.t <= end - EDGE_MARGIN_S]


@unittest.skipIf(shutil.which("ffmpeg") is None, "ffmpeg is needed for a live tape")
class StreamFeaturesLiveTests(unittest.TestCase):
    # One live tape, decoded once, serves every assertion below.
    features: list[FrameFeatures]

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(out, LIVE_RECIPE, width=LIVE_W, height=LIVE_H)
            cls.features = list(cs_frames.stream_features(out, LIVE_DURATION))

    def test_the_sample_count_matches_the_duration(self) -> None:
        expected = LIVE_DURATION * cs_frames.SAMPLE_FPS
        self.assertLessEqual(abs(len(self.features) - expected), SAMPLE_COUNT_SLACK)

    def test_snow_is_noisy(self) -> None:
        snow = _middle(self.features, 0.0, 1.0)
        self.assertTrue(snow)
        for f in snow:
            self.assertGreater(f.noise, 40, f)

    def test_blue_is_flat_and_high_in_u(self) -> None:
        blue = _middle(self.features, 3.0, 4.0)
        self.assertTrue(blue)
        for f in blue:
            self.assertGreater(f.u_mean, 180, f)
            self.assertLess(f.y_std, 10, f)

    def test_recordings_are_quiet(self) -> None:
        rec = _middle(self.features, 1.0, 3.0) + _middle(self.features, 4.0, 6.0)
        self.assertTrue(rec)
        for f in rec:
            self.assertLess(f.noise, 15, f)


# The step tape: black, then white from source frame STEP_FRAME at NTSC's rate, so the
# step falls at 1.2012 s, between the 2 fps slots at 1.0 and 1.5 s.
STEP_FRAME = 36
STEP_T = STEP_FRAME * 1001 / 30000
STEP_FPS = 2.0
STEP_TAPE_S = 3
WHITE_MIN = 128


@unittest.skipIf(shutil.which("ffmpeg") is None, "ffmpeg is needed for a live tape")
class SlotTimingLiveTests(unittest.TestCase):
    def test_a_slot_never_shows_a_frame_from_after_its_time(self) -> None:
        # round=near would put the white frame in the 1.0 s slot, a reading
        # showing content 0.2 s after its own t.
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "step.mp4"
            cs_proc.run(
                [cs_proc.require_tool("ffmpeg"), "-v", "error", "-f", "lavfi",
                 "-i", f"color=c=black:s=64x48:r=30000/1001:d={STEP_TAPE_S}",
                 "-vf", f"geq=lum='if(gte(N,{STEP_FRAME}),235,16)':cb=128:cr=128",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
                60,
            )  # fmt: skip
            planes = cs_frames.iter_planes(
                out, fps=STEP_FPS, width=16, height=12, pix_fmt="gray", timeout=60
            )
            white = [t for t, y in planes if float(np.mean(y)) >= WHITE_MIN]
        self.assertTrue(white)
        self.assertGreaterEqual(white[0], STEP_T)


# Names ffmpeg would read as an option or a protocol were they handed to it bare.
HOSTILE_NAMES = ("-x.mp4", "concat:x.mp4")
HOSTILE_W, HOSTILE_H, HOSTILE_S = 64, 48, 1.0


@unittest.skipIf(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    "ffmpeg and ffprobe are needed for a live tape",
)
@unittest.skipIf(os.name == "nt", "a colon cannot appear in a Windows file name")
class HostileNameLiveTests(unittest.TestCase):
    def test_a_tape_named_like_an_option_or_a_protocol_is_probed_and_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            made = cs_synth_write.write_tape(
                Path(tmp) / "tape.mp4",
                (Segment("snow", HOSTILE_S),),
                width=HOSTILE_W,
                height=HOSTILE_H,
            )
            # Relative names, as a user in the tape's folder would type them: an
            # absolute path never starts with `-` or a protocol.
            with contextlib.chdir(tmp):
                for name in HOSTILE_NAMES:
                    with self.subTest(name=name):
                        os.replace(made, name)
                        made = Path(name)
                        facts = cs_probe.probe(made)
                        self.assertAlmostEqual(facts.duration, HOSTILE_S, delta=0.1)
                        planes = cs_frames.iter_planes(
                            made, fps=2.0, width=8, height=6, pix_fmt="gray", timeout=60
                        )
                        self.assertTrue(list(planes))


if __name__ == "__main__":
    unittest.main()
