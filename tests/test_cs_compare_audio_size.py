"""Tests for cs_compare_audio's size cap: each WAV's `-fs` value and the check against it.

A file that reached its `-fs` value was cut by ffmpeg, whatever its length reads, so the
original is refused (UsageError) and a variant fails (ProcessError). The rest of
cs_compare_audio is tested in test_cs_compare_audio.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_compare_audio  # noqa: E402 - import follows the sys.path bootstrap above
from cs_compare_audio import AudioExcerpt  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap

EX = AudioExcerpt(0.5, 2.0, 44100, 2)
# 2 s of 16-bit stereo at 44.1 kHz, plus the margin.
CAP = 44100 * 2 * 2 * 2 + 512 * 1024


class WavCapTests(unittest.TestCase):
    def test_the_cap_is_the_samples_and_the_margin(self) -> None:
        self.assertEqual(cs_compare_audio.wav_cap(EX), CAP)

    def test_the_cap_is_the_fs_every_wav_is_written_with(self) -> None:
        argv = cs_compare_audio.original_audio_argv(
            "ffmpeg", Path("c.mp4"), EX, Path("p")
        )
        self.assertEqual(argv[argv.index("-fs") + 1], str(CAP))


class OriginalSizeTests(unittest.TestCase):
    def test_an_original_under_the_cap_passes(self) -> None:
        for size in (1, CAP - 1):
            with self.subTest(size=size):
                cs_compare_audio.check_original_size(size, CAP, EX)

    def test_an_original_at_or_over_the_cap_is_refused(self) -> None:
        for size in (CAP, CAP + 1, 2 * CAP):
            with (
                self.subTest(size=size),
                self.assertRaisesRegex(
                    UsageError,
                    r"^the excerpt from --start 0\.5 decoded past what its 2\.000 s can "
                    rf"hold: the original audio reached its size cap of {CAP} bytes, as "
                    "the clip's audio timestamps do not match its decoded length, so "
                    "the excerpt cannot be cut safely$",
                ),
            ):
                cs_compare_audio.check_original_size(size, CAP, EX)


class FilteredSizeTests(unittest.TestCase):
    def test_a_filtered_file_under_the_cap_passes(self) -> None:
        for size in (1, CAP - 1):
            with self.subTest(size=size):
                cs_compare_audio.check_filtered_size(size, CAP)

    def test_a_filtered_file_at_or_over_the_cap_fails(self) -> None:
        for size in (CAP, CAP + 1, 2 * CAP):
            with (
                self.subTest(size=size),
                self.assertRaisesRegex(
                    ProcessError,
                    rf"^the filtered audio reached the size cap of {CAP} bytes: ffmpeg "
                    "cut it short$",
                ),
            ):
                cs_compare_audio.check_filtered_size(size, CAP)


if __name__ == "__main__":
    unittest.main()
