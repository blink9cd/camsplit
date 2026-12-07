"""Tests for cs_audio: loudness and spectral flatness per window, and the ffmpeg stream."""

from __future__ import annotations

import math
import shutil
import statistics
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from pathlib import Path
from unittest import mock

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_audio  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - import follows the sys.path bootstrap above
import cs_synth_write  # noqa: E402 - import follows the sys.path bootstrap above
from cs_junk import JunkConfig  # noqa: E402 - import follows the sys.path bootstrap above
from cs_synth import Segment  # noqa: E402 - import follows the sys.path bootstrap above

N = cs_audio.WINDOW_SAMPLES
SEED = 11
#: Every hiss window must clear this: the default for
#: JunkConfig.hiss_flatness_min, read from cs_junk so the two cannot drift.
HISS_FLATNESS_FLOOR = JunkConfig().hiss_flatness_min


def sine(hz: float, amplitude: float = 0.3) -> np.ndarray:
    """One window of a sine at `hz`, at AUDIO_RATE, as int16."""
    t = np.arange(N) / cs_audio.AUDIO_RATE
    return (amplitude * 32767 * np.sin(2 * math.pi * hz * t)).round().astype(np.int16)


class SamplesOfTests(unittest.TestCase):
    def test_zeros_are_at_the_floor_with_zero_flatness(self) -> None:
        got = cs_audio.samples_of(np.zeros(N, dtype=np.int16), 1.5)
        self.assertEqual(got.t, 1.5)
        self.assertEqual(got.rms_db, cs_audio.SILENCE_DB)
        self.assertEqual(got.flatness, 0.0)

    def test_silence_floor_is_minus_120(self) -> None:
        self.assertEqual(cs_audio.SILENCE_DB, -120.0)

    def test_pure_sine_is_tonal(self) -> None:
        self.assertLess(cs_audio.samples_of(sine(440.0), 0.0).flatness, 0.1)

    def test_white_noise_is_flat(self) -> None:
        rng = np.random.default_rng(SEED)
        noise = (0.4 * 32767 * rng.uniform(-1.0, 1.0, N)).astype(np.int16)
        self.assertGreater(cs_audio.samples_of(noise, 0.0).flatness, 0.5)

    def test_full_scale_square_is_near_zero_db(self) -> None:
        square = np.where(np.arange(N) % 20 < 10, 32767, -32768).astype(np.int16)
        self.assertAlmostEqual(cs_audio.samples_of(square, 0.0).rms_db, 0.0, places=3)

    def test_a_quiet_window_is_floored_not_below(self) -> None:
        one = np.zeros(N, dtype=np.int16)
        one[0] = 1
        got = cs_audio.samples_of(one, 0.0)
        self.assertGreaterEqual(got.rms_db, cs_audio.SILENCE_DB)
        self.assertLess(got.rms_db, -100.0)

    def test_empty_window_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "empty"):
            cs_audio.samples_of(np.zeros(0, dtype=np.int16), 0.0)

    def test_two_dimensional_window_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "mono"):
            cs_audio.samples_of(np.zeros((2, N), dtype=np.int16), 0.0)

    @settings(max_examples=200, deadline=None)
    @given(
        pcm=hnp.arrays(np.int16, st.integers(1, 2 * N)),
        start=st.floats(0.0, 1e6, allow_nan=False),
    )
    def test_fuzz_samples_of(self, pcm: np.ndarray, start: float) -> None:
        got = cs_audio.samples_of(pcm, start)
        self.assertEqual(got.t, start)
        self.assertTrue(cs_audio.SILENCE_DB <= got.rms_db <= 0.01)
        self.assertTrue(0.0 <= got.flatness <= 1.0 + 1e-9)


def frames_of(pcm: np.ndarray) -> Iterator[bytes]:
    """Split int16 samples into the little-endian frames stream_raw would yield."""
    raw = pcm.astype("<i2").tobytes()
    for i in range(0, len(raw), cs_audio.FRAME_BYTES):
        yield raw[i : i + cs_audio.FRAME_BYTES]


class StreamAudioTests(unittest.TestCase):
    def test_no_audio_returns_empty_without_ffmpeg(self) -> None:
        with (
            mock.patch.object(cs_audio.cs_proc, "require_tool") as req,
            mock.patch.object(cs_audio.cs_proc, "stream_raw") as raw,
        ):
            self.assertEqual(cs_audio.stream_audio(Path("x.mp4"), 10.0, False), ())
        req.assert_not_called()
        raw.assert_not_called()

    def test_streams_the_brief_argv_frames_and_timeout(self) -> None:
        pcm = np.concatenate([np.zeros(N, dtype=np.int16), sine(440.0)])
        calls: list[tuple[Sequence[str], int, float]] = []

        def fake(
            argv: Sequence[str], frame_bytes: int, timeout: float
        ) -> Iterator[bytes]:
            calls.append((argv, frame_bytes, timeout))
            return frames_of(pcm)

        with (
            mock.patch.object(cs_audio.cs_proc, "require_tool", return_value="/x/ff"),
            mock.patch.object(cs_audio.cs_proc, "stream_raw", side_effect=fake),
        ):
            got = cs_audio.stream_audio(Path("in.mp4"), 30.0, True)
        argv, frame_bytes, timeout = calls[0]
        self.assertEqual(
            list(argv),
            ["/x/ff", "-v", "error", "-format_whitelist", cs_probe.FORMAT_WHITELIST, "-f", "mp4",
             "-i", "file:in.mp4", "-vn", "-ac", "1", "-ar", "8000",
             "-f", "s16le", "pipe:1"],
        )  # fmt: skip
        self.assertEqual(frame_bytes, 1600)
        self.assertEqual(timeout, 120)
        self.assertEqual([s.t for s in got], [0.0, 0.1])
        self.assertEqual(got[0].rms_db, cs_audio.SILENCE_DB)
        self.assertLess(got[1].flatness, 0.1)

    def test_a_long_tape_gets_twice_its_duration(self) -> None:
        with (
            mock.patch.object(cs_audio.cs_proc, "require_tool", return_value="ff"),
            mock.patch.object(
                cs_audio.cs_proc, "stream_raw", return_value=iter(())
            ) as r,
        ):
            self.assertEqual(cs_audio.stream_audio(Path("a"), 3600.0, True), ())
        self.assertEqual(r.call_args.args[2], 7200.0)

    def test_window_constants(self) -> None:
        self.assertEqual((cs_audio.AUDIO_RATE, cs_audio.WINDOW_S), (8000, 0.1))
        self.assertEqual((cs_audio.WINDOW_SAMPLES, cs_audio.FRAME_BYTES), (800, 1600))


@unittest.skipIf(shutil.which("ffmpeg") is None, "ffmpeg is needed for a live tape")
class StreamAudioLiveTests(unittest.TestCase):
    def test_rec_is_tonal_and_snow_is_flat(self) -> None:
        recipe = (Segment("rec", 2.0), Segment("snow", 2.0))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tape.mp4"
            cs_synth_write.write_tape(out, recipe, width=160, height=120)
            got = cs_audio.stream_audio(out, 4.0, True)
        rec = [s.flatness for s in got if s.t < 2.0]
        snow = [s.flatness for s in got if s.t >= 2.0]
        self.assertEqual((len(rec), len(snow)), (20, 20))
        self.assertLess(max(rec), 0.1)
        # Every snow window clears the hiss floor. White noise's flatness per window
        # scatters around exp(-0.5772), about 0.56 (each bin's power is exponentially
        # distributed), and AAC plus the resample pull it to about 0.53, so a single
        # 0.1 s window can dip below 0.5; the half's median still sits above it.
        self.assertGreater(min(snow), HISS_FLATNESS_FLOOR)
        self.assertGreater(statistics.median(snow), 0.5)


if __name__ == "__main__":
    unittest.main()
