"""Tests for cs_audio_step: 24-band log-STFT cosine distance and ffmpeg decode seam."""

from __future__ import annotations

import math
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import numpy as np
import numpy.typing as npt

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_audio_step  # noqa: E402 - import follows the sys.path bootstrap above
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_types import CutCandidate, FrameScores  # noqa: E402 - same bootstrap

SR = cs_audio_step.SAMPLE_RATE


def _tone(freq_hz: float, duration_s: float = 1.5) -> npt.NDArray[np.float32]:
    """A pure sine wave at `freq_hz` Hz, lasting `duration_s` seconds."""
    n = round(duration_s * SR)
    t = np.arange(n, dtype=np.float64) / SR
    return (0.5 * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)


def _as_chunks(samples: npt.NDArray[np.float32]) -> list[bytes]:
    """Pack `samples` into CHUNK_BYTES little-endian float32 chunks, dropping a partial tail."""
    raw = samples.astype("<f4").tobytes()
    step = cs_audio_step.CHUNK_BYTES
    return [raw[i : i + step] for i in range(0, len(raw) - step + 1, step)]


class SpectralCosineDistanceTests(unittest.TestCase):
    def test_identical_tones_have_near_zero_distance(self) -> None:
        tone = _tone(440.0)
        dist = cs_audio_step.spectral_cosine_distance(tone, tone)
        self.assertGreaterEqual(dist, 0.0)
        self.assertLess(dist, 1e-6)

    def test_volume_scaled_tone_is_volume_invariant(self) -> None:
        loud = _tone(440.0)
        quiet = (loud * 0.1).astype(np.float32)
        dist = cs_audio_step.spectral_cosine_distance(loud, quiet)
        self.assertLess(dist, 0.01)

    def test_different_frequencies_have_large_distance(self) -> None:
        low = _tone(250.0)
        high = _tone(3200.0)
        dist = cs_audio_step.spectral_cosine_distance(low, high)
        self.assertGreater(dist, 0.5)

    def test_short_segments_return_nan(self) -> None:
        short = np.zeros(cs_audio_step.N_FFT - 1, dtype=np.float32)
        full = _tone(440.0)
        self.assertTrue(math.isnan(cs_audio_step.spectral_cosine_distance(short, full)))
        self.assertTrue(math.isnan(cs_audio_step.spectral_cosine_distance(full, short)))


class DecodeAndStepTests(unittest.TestCase):
    def test_segment_argv_includes_input_args_and_seek(self) -> None:
        path = Path("/tapes/a.mp4")
        argv = cs_audio_step.segment_argv("ffmpeg", path, 10.5, 3.4)
        self.assertIn("-ss", argv)
        self.assertIn("10.500", argv)
        self.assertIn("-t", argv)
        self.assertIn("3.400", argv)
        self.assertIn("-format_whitelist", argv)
        self.assertIn(cs_probe.FORMAT_WHITELIST, argv)
        self.assertEqual(argv[argv.index("-i") + 1], cs_proc.ffmpeg_file(path))

    def test_audio_step_at_single_call_interior(self) -> None:
        # 3.4 s combined buffer: low tone before, high tone after.
        buf = np.concatenate([_tone(250.0, 1.7), _tone(3200.0, 1.7)])
        calls: list[list[str]] = []

        def fake_stream(
            argv: list[str], frame_bytes: int, timeout: float
        ) -> Iterator[bytes]:
            self.assertEqual(frame_bytes, cs_audio_step.CHUNK_BYTES)
            self.assertEqual(timeout, cs_audio_step.SEGMENT_TIMEOUT_S)
            calls.append(list(argv))
            yield from _as_chunks(buf)

        with (
            mock.patch.object(cs_proc, "require_tool", return_value="ffmpeg"),
            mock.patch.object(cs_proc, "stream_raw", side_effect=fake_stream),
        ):
            dist = cs_audio_step.audio_step_at(Path("/tapes/a.mp4"), 10.0, 60.0)
        self.assertEqual(len(calls), 1)
        self.assertGreater(dist, 0.5)

    def test_audio_step_at_near_end_uses_two_calls(self) -> None:
        # Near the end of the tape where before_start + 3.6 > duration.
        tones = [_tone(440.0, 1.5), _tone(440.0, 1.0)]
        calls: list[list[str]] = []

        def fake_stream(
            argv: list[str], _frame_bytes: int, _timeout: float
        ) -> Iterator[bytes]:
            calls.append(list(argv))
            yield from _as_chunks(tones[len(calls) - 1])

        with (
            mock.patch.object(cs_proc, "require_tool", return_value="ffmpeg"),
            mock.patch.object(cs_proc, "stream_raw", side_effect=fake_stream),
        ):
            dist = cs_audio_step.audio_step_at(Path("/tapes/a.mp4"), 8.5, 10.0)
        self.assertEqual(len(calls), 2)
        self.assertLess(dist, 1e-4)

    def test_empty_decode_returns_nan(self) -> None:
        with (
            mock.patch.object(cs_proc, "require_tool", return_value="ffmpeg"),
            mock.patch.object(cs_proc, "stream_raw", return_value=iter(())),
        ):
            dist = cs_audio_step.audio_step_at(Path("/tapes/a.mp4"), 10.0, 60.0)
        self.assertTrue(math.isnan(dist))


class MeasureAudioStepsTests(unittest.TestCase):
    def test_returns_none_without_audio_frames_or_cuts(self) -> None:
        frames = FrameScores((0.0, 30.0), (math.nan, math.nan), (0.0, 1.0))
        cuts = (CutCandidate(1.0, "pairs"),)
        self.assertIsNone(
            cs_audio_step.measure_audio_steps(
                Path("/tapes/a.mp4"), 10.0, False, cuts, frames
            )
        )
        self.assertIsNone(
            cs_audio_step.measure_audio_steps(
                Path("/tapes/a.mp4"), 10.0, True, cuts, None
            )
        )
        self.assertIsNone(
            cs_audio_step.measure_audio_steps(
                Path("/tapes/a.mp4"), 10.0, True, (), frames
            )
        )

    def test_places_values_at_candidate_frames_and_deduplicates_times(self) -> None:
        frames = FrameScores(
            (0.0, 10.0, 40.0, 10.0, 40.0),
            (math.nan, 5.0, 35.0, 5.0, math.nan),
            (0.0, 1.0, 5.0, 8.0, 10.0),
        )
        cuts = (
            CutCandidate(5.0, "pairs"),
            CutCandidate(5.0, "other"),
            CutCandidate(10.0, "pairs"),
        )
        seen: list[float] = []

        def fake_step(_tape: Path, t: float, _duration: float) -> float:
            seen.append(t)
            return 0.03 if t == 5.0 else 0.42

        with mock.patch.object(cs_audio_step, "audio_step_at", side_effect=fake_step):
            series = cs_audio_step.measure_audio_steps(
                Path("/tapes/a.mp4"), 20.0, True, cuts, frames
            )
        self.assertEqual(seen, [5.0, 10.0])
        assert series is not None
        self.assertEqual(len(series), 5)
        self.assertTrue(math.isnan(series[0]))
        self.assertTrue(math.isnan(series[1]))
        self.assertEqual(series[2], 0.03)
        self.assertTrue(math.isnan(series[3]))
        self.assertEqual(series[4], 0.42)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
