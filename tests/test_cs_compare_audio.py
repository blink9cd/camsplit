"""Tests for cs_compare_audio: the excerpt, every argv, and the length and level parsers.

The stream probe's tests are in test_cs_compare_audio_probe.py.
"""

from __future__ import annotations

import dataclasses
import math
import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_compare  # noqa: E402 - import follows the sys.path bootstrap above
import cs_compare_audio  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_compare_audio import (  # noqa: E402 - same bootstrap
    AudioExcerpt,
    AudioFacts,
    AudioResult,
    AudioRun,
    Levels,
)
from cs_compare_variants import MAX_VARIANTS, Variant  # noqa: E402 - same bootstrap
from cs_errors import ProcessError, UsageError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

FACTS = ProbeFacts(
    duration=20.0, fps=30000 / 1001, width=720, height=480, has_audio=True
)
AUDIO = AudioFacts(sample_rate=48000, channels=2, streams=1)
EXCERPT = AudioExcerpt(start=1.0, seconds=2.0, sample_rate=48000, channels=2)
BASED = dataclasses.replace(EXCERPT, baseline="highpass=f=80")
CLIP = Path("c.mp4")
PART = Path("audio") / "a.part.wav"
VARIANT = Variant("a", "afftdn=nr=12")
#: The opening every pass shares: the excerpt, sought on the input side.
#: A clip named `.mp4` is read as MP4 whatever it holds (cs_probe.demuxer_for).
INPUT = ["-ss", "1.000", "-t", "2.000", "-f", "mp4", "-i", "file:c.mp4"]
#: The stream every pass takes: the clip's first audio stream, and nothing else.
STREAM = ["-vn", "-sn", "-dn", "-map", "0:a:0"]
#: How a WAV part is written: the clip's own rate and channels, as 16-bit PCM, its size
#: bounded by -fs at its samples (48000 Hz, 2 channels, 2 bytes, 2 s) plus 512 KiB.
WAV = ["-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
       "-fs", str(48000 * 2 * 2 * 2 + 512 * 1024), "-f", "wav", f"file:{PART}"]  # fmt: skip


class ConstantTests(unittest.TestCase):
    def test_the_names_and_the_codec(self) -> None:
        self.assertEqual(cs_compare_audio.AUDIO_DIR, "audio")
        self.assertEqual(cs_compare_audio.AUDIO_SUFFIX, ".wav")
        self.assertEqual(cs_compare_audio.AUDIO_CODEC, "pcm_s16le")
        self.assertEqual(cs_compare_audio.DURATION_TOLERANCE_S, 0.1)
        self.assertEqual(cs_compare_audio.audio_name("hum"), "hum.wav")
        self.assertEqual(cs_compare_audio.WAV_MARGIN_BYTES, 512 * 1024)

    def test_a_result_is_ok_when_it_has_no_reason(self) -> None:
        passed = AudioResult(
            VARIANT, None, 0.5, 4.0, "audio/a.wav", Levels(-24.1, -21.1)
        )
        failed = AudioResult(VARIANT, "ffmpeg exited 1", None, None, None, None)
        self.assertTrue(passed.ok)
        self.assertFalse(failed.ok)

    def test_a_run_holds_the_original_and_every_result(self) -> None:
        result = AudioResult(VARIANT, None, 0.5, 4.0, "audio/a.wav", None)
        run = AudioRun(
            tool_version="1",
            clip="c.mp4",
            excerpt=EXCERPT,
            streams=2,
            original_audio="audio/original.wav",
            original_seconds=2.0,
            original_levels=Levels(-24.1, -21.1),
            results=(result,),
        )
        self.assertEqual(run.results[0].audio, "audio/a.wav")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            run.streams = 1  # type: ignore[misc] # the write a frozen run must refuse


class AudioExcerptTests(unittest.TestCase):
    def test_an_excerpt_inside_the_clip_takes_the_streams_rate_and_channels(
        self,
    ) -> None:
        self.assertEqual(
            cs_compare_audio.audio_excerpt_of(FACTS, AUDIO, 1.0, 2.0, None), EXCERPT
        )
        self.assertEqual(
            cs_compare_audio.audio_excerpt_of(FACTS, AUDIO, 1.0, 2.0, "highpass=f=80"),
            BASED,
        )

    def test_an_excerpt_past_the_end_is_clamped_to_it(self) -> None:
        ex = cs_compare_audio.audio_excerpt_of(FACTS, AUDIO, 15.0, 10.0, None)
        self.assertEqual((ex.start, ex.seconds), (15.0, 5.0))

    def test_a_start_at_or_past_the_end_is_refused(self) -> None:
        for start in (20.0, 25.0):
            with (
                self.subTest(start=start),
                self.assertRaisesRegex(
                    UsageError,
                    rf"--start {start:g} is at or past the clip's end \(20\.000 s\)",
                ),
            ):
                cs_compare_audio.audio_excerpt_of(FACTS, AUDIO, start, 2.0, None)


class ArgvTests(unittest.TestCase):
    def test_the_original_is_the_excerpt_unfiltered_as_pcm(self) -> None:
        self.assertEqual(
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, EXCERPT, PART),
            ["ffmpeg", "-v", "error", "-nostdin", "-y", *INPUT, *STREAM, *WAV],
        )

    def test_the_original_with_a_baseline_is_the_baseline_alone(self) -> None:
        self.assertEqual(
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, BASED, PART),
            ["ffmpeg", "-v", "error", "-nostdin", "-y", *INPUT, *STREAM,
             "-af", "highpass=f=80", *WAV],
        )  # fmt: skip

    def test_the_render_is_the_filter_as_pcm(self) -> None:
        self.assertEqual(
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, EXCERPT, VARIANT, PART),
            ["ffmpeg", "-v", "error", "-nostdin", "-y", *INPUT, *STREAM,
             "-af", "afftdn=nr=12", *WAV],
        )  # fmt: skip

    def test_the_render_with_a_baseline_runs_the_filter_after_it(self) -> None:
        self.assertEqual(
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, BASED, VARIANT, PART),
            ["ffmpeg", "-v", "error", "-nostdin", "-y", *INPUT, *STREAM,
             "-af", "highpass=f=80,afftdn=nr=12", *WAV],
        )  # fmt: skip

    def test_the_timing_pass_is_the_filter_alone_into_null(self) -> None:
        argv = cs_compare_audio.audio_timing_argv("ffmpeg", CLIP, EXCERPT, VARIANT)
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-nostdin", *INPUT, *STREAM,
             "-af", "afftdn=nr=12", "-f", "null", "-"],
        )  # fmt: skip
        # It writes no file, so it has nothing to be let write over, or to bound.
        self.assertNotIn("-y", argv)
        self.assertNotIn("-fs", argv)

    def test_the_timing_pass_with_a_baseline_runs_the_filter_after_it(self) -> None:
        argv = cs_compare_audio.audio_timing_argv("ffmpeg", CLIP, BASED, VARIANT)
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-nostdin", *INPUT, *STREAM,
             "-af", "highpass=f=80,afftdn=nr=12", "-f", "null", "-"],
        )  # fmt: skip
        self.assertNotIn("-y", argv)

    def test_every_pass_seeks_on_the_input_side_to_the_millisecond(self) -> None:
        ex = dataclasses.replace(EXCERPT, start=1.23456, seconds=0.5)
        seek = ["-ss", "1.235", "-t", "0.500", "-f", "mp4", "-i", "file:c.mp4"]
        for argv in (
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, ex, PART),
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, ex, VARIANT, PART),
            cs_compare_audio.audio_timing_argv("ffmpeg", CLIP, ex, VARIANT),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(argv[argv.index("-ss") :][: len(seek)], seek)

    def test_every_file_written_is_bounded_by_its_estimate_and_the_margin(
        self,
    ) -> None:
        ex = dataclasses.replace(EXCERPT, sample_rate=44100, channels=1, seconds=0.5)
        # 44100 Hz mono over 0.5 s at 2 bytes a sample is 44100 bytes.
        bound = str(44100 + cs_compare_audio.WAV_MARGIN_BYTES)
        for argv in (
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, ex, PART),
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, ex, VARIANT, PART),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(argv[argv.index("-fs") :][:2], ["-fs", bound])
        self.assertNotIn("-fs", cs_compare_audio.levels_argv("ffmpeg", PART))

    def test_the_rate_and_channels_written_are_the_excerpts(self) -> None:
        ex = dataclasses.replace(EXCERPT, sample_rate=44100, channels=1)
        for argv in (
            cs_compare_audio.original_audio_argv("ffmpeg", CLIP, ex, PART),
            cs_compare_audio.audio_render_argv("ffmpeg", CLIP, ex, VARIANT, PART),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(
                    argv[argv.index("-ar") :][:4], ["-ar", "44100", "-ac", "1"]
                )

    def test_a_name_starting_with_a_dash_is_never_read_as_an_option(self) -> None:
        clip, part = Path("-c.mp4"), Path("-a.part.wav")
        self.assertEqual(cs_proc.ffmpeg_file(clip), "file:-c.mp4")
        calls = (
            cs_compare_audio.audio_probe_argv("ffprobe", clip),
            cs_compare_audio.original_audio_argv("ffmpeg", clip, EXCERPT, part),
            cs_compare_audio.audio_render_argv("ffmpeg", clip, EXCERPT, VARIANT, part),
            cs_compare_audio.audio_timing_argv("ffmpeg", clip, EXCERPT, VARIANT),
            cs_compare_audio.duration_probe_argv("ffprobe", clip),
            cs_compare_audio.levels_argv("ffmpeg", clip),
        )
        for argv in calls:
            with self.subTest(argv=argv):
                self.assertIn("file:-c.mp4", argv)
                self.assertNotIn("-c.mp4", argv)
                self.assertNotIn("-a.part.wav", argv)
        self.assertEqual(calls[1][-1], "file:-a.part.wav")
        self.assertEqual(calls[2][-1], "file:-a.part.wav")


class DurationTests(unittest.TestCase):
    def test_the_probe_reads_the_first_audio_streams_length(self) -> None:
        self.assertEqual(
            cs_compare_audio.duration_probe_argv("ffprobe", Path("a.wav")),
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=duration", "-of", "csv=p=0", "file:a.wav"],
        )  # fmt: skip

    def test_a_length_is_read(self) -> None:
        self.assertEqual(cs_compare_audio.parse_duration("2.000000\n"), 2.0)
        self.assertEqual(cs_compare_audio.parse_duration("\n\n1.5\n9\n"), 1.5)

    def test_zero_is_a_length_and_not_a_missing_one(self) -> None:
        zero = cs_compare_audio.parse_duration("0.000000\n")
        self.assertIsNotNone(zero)
        self.assertEqual(zero, 0.0)

    def test_anything_else_gives_none(self) -> None:
        for out in ["", "\n \n", "N/A\n", "garbage\n", "nan\n", "inf\n", "-inf\n",
                    "-0.5\n", "N/A\n2.0\n", "2.0,\n"]:  # fmt: skip
            with self.subTest(out=out):
                self.assertIsNone(cs_compare_audio.parse_duration(out))

    @given(st.text(max_size=300))
    def test_fuzz_parse_duration(self, text: str) -> None:
        # Any text gives None or a finite length of at least 0.
        value = cs_compare_audio.parse_duration(text)
        if value is not None:
            self.assertTrue(math.isfinite(value))
            self.assertGreaterEqual(value, 0.0)

    @given(st.integers(0, 10**12))
    def test_a_written_length_is_read_back(self, micros: int) -> None:
        text = f"{micros / 1_000_000:.6f}"
        self.assertEqual(cs_compare_audio.parse_duration(f"\n{text}\n"), float(text))

    def test_an_excerpt_with_no_audio_in_it_is_refused(self) -> None:
        for duration in (None, 0.0, -1.0, math.nan):
            with (
                self.subTest(duration=duration),
                self.assertRaisesRegex(
                    UsageError, "^the excerpt from --start 1 holds no audio$"
                ),
            ):
                cs_compare_audio.original_seconds(duration, EXCERPT)

    def test_the_originals_length_is_what_was_probed(self) -> None:
        self.assertEqual(cs_compare_audio.original_seconds(1.98, EXCERPT), 1.98)
        # Exactly the tolerance past the excerpt passes.
        self.assertEqual(cs_compare_audio.original_seconds(2.1, EXCERPT), 2.1)

    def test_an_original_longer_than_the_excerpt_is_refused(self) -> None:
        for duration, shown in ((2.100001, "2.100"), (45.3, "45.300")):
            with (
                self.subTest(duration=duration),
                self.assertRaisesRegex(
                    UsageError,
                    rf"^the excerpt from --start 1 decoded to {shown} s of audio, "
                    r"past its 2\.000 s: the clip's audio timestamps do not match its "
                    r"decoded length, so the excerpt cannot be cut safely$",
                ),
            ):
                cs_compare_audio.original_seconds(duration, EXCERPT)

    def test_a_filtered_length_within_the_tolerance_passes(self) -> None:
        for duration in (2.0, 2.05, 1.95, 2.1, 1.9):
            with self.subTest(duration=duration):
                cs_compare_audio.check_duration(duration, 2.0)

    def test_a_filtered_length_outside_the_tolerance_is_refused(self) -> None:
        for duration, shown in (
            (2.100001, "2.100"),
            (1.899999, "1.900"),
            (4.0, "4.000"),
        ):
            with (
                self.subTest(duration=duration),
                self.assertRaisesRegex(
                    ProcessError,
                    "^the filter changed the audio's length: "
                    rf"{shown} s where the original is 2\.000 s$",
                ),
            ):
                cs_compare_audio.check_duration(duration, 2.0)

    def test_a_length_that_is_not_a_number_is_refused(self) -> None:
        with self.assertRaisesRegex(ProcessError, "changed the audio's length"):
            cs_compare_audio.check_duration(math.nan, 2.0)

    def test_no_filtered_length_is_refused(self) -> None:
        with self.assertRaisesRegex(
            ProcessError, "^ffprobe gave no length for the filtered audio$"
        ):
            cs_compare_audio.check_duration(None, 2.0)


# Captured from ffmpeg's volumedetect over two seconds of a 440 Hz sine, 48 kHz stereo.
LEVELS_STDERR = """\
[aist#0:0/pcm_s16le @ 0x7706c08180] Guessed Channel Layout: stereo
Input #0, wav, from 'sine.wav':
  Metadata:
    encoder         : Lavf63.1.102
  Duration: 00:00:02.00, bitrate: 1536 kb/s
  Stream #0:0: Audio: pcm_s16le ([1][0][0][0] / 0x0001), 48000 Hz, stereo, s16, 1536 kb/s
[Parsed_volumedetect_0 @ 0x7707404480] n_samples: 0
Stream mapping:
  Stream #0:0 -> #0:0 (pcm_s16le (native) -> pcm_s16le (native))
Output #0, null, to 'pipe:':
  Metadata:
    encoder         : Lavf63.1.102
  Stream #0:0: Audio: pcm_s16le, 48000 Hz, stereo, s16, 1536 kb/s
    Metadata:
      encoder         : Lavc63.1.102 pcm_s16le
[Parsed_volumedetect_0 @ 0x7707404900] n_samples: 192000
[Parsed_volumedetect_0 @ 0x7707404900] mean_volume: -24.1 dB
[Parsed_volumedetect_0 @ 0x7707404900] max_volume: -21.1 dB
[Parsed_volumedetect_0 @ 0x7707404900] histogram_21db: 55360
[out#0/null @ 0x7707404180] video:0KiB audio:375KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
"""  # noqa: E501 - ffmpeg's own lines, verbatim
MEAN_LINE = "[Parsed_volumedetect_0 @ 0x2] mean_volume: -30.5 dB\n"
MAX_LINE = "[Parsed_volumedetect_0 @ 0x2] max_volume: -3.0 dB\n"


class LevelsTests(unittest.TestCase):
    def test_the_measure_logs_at_info_level_into_null(self) -> None:
        self.assertEqual(
            cs_compare_audio.levels_argv("ffmpeg", Path("a.wav")),
            ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", "file:a.wav",
             "-af", "volumedetect", "-f", "null", "-"],
        )  # fmt: skip

    def test_ffmpegs_own_log_gives_the_levels(self) -> None:
        # The first instance, of the graph ffmpeg configured and dropped, saw no sample.
        self.assertEqual(
            cs_compare_audio.parse_levels(LEVELS_STDERR), Levels(-24.1, -21.1)
        )

    def test_the_last_instance_is_the_one_read(self) -> None:
        log = (
            "[Parsed_volumedetect_0 @ 0x1] n_samples: 0\n"
            "[Parsed_volumedetect_0 @ 0x1] mean_volume: -91.0 dB\n"
            "[Parsed_volumedetect_0 @ 0x1] max_volume: -91.0 dB\n"
            "[Parsed_volumedetect_0 @ 0x2] n_samples: 96000\n" + MEAN_LINE + MAX_LINE
        )
        self.assertEqual(cs_compare_audio.parse_levels(log), Levels(-30.5, -3.0))

    def test_a_line_from_anything_but_volumedetect_is_not_read(self) -> None:
        # A file name ffmpeg echoes can hold the words, but not at a line's start.
        spoof = (
            "Input #0, wav, from 'file:mean_volume: 0.0 dB max_volume: 0.0 dB':\n"
            " [Parsed_volumedetect_0 @ 0x9] mean_volume: 0.0 dB\n"
            "[Parsed_other_0 @ 0x9] max_volume: 0.0 dB\n"
        )
        self.assertIsNone(cs_compare_audio.parse_levels(spoof))
        self.assertEqual(
            cs_compare_audio.parse_levels(LEVELS_STDERR + spoof), Levels(-24.1, -21.1)
        )

    def test_a_name_spoofing_a_whole_line_loses_to_the_later_real_one(self) -> None:
        name = "x\n[Parsed_volumedetect_0 @ 0x9] mean_volume: 0.0 dB\n.wav"
        log = LEVELS_STDERR.replace("sine.wav", name)
        self.assertEqual(cs_compare_audio.parse_levels(log), Levels(-24.1, -21.1))

    def test_one_value_alone_gives_none(self) -> None:
        self.assertIsNone(cs_compare_audio.parse_levels(MEAN_LINE))
        self.assertIsNone(cs_compare_audio.parse_levels(MAX_LINE))

    def test_a_level_that_is_no_finite_number_gives_none(self) -> None:
        for bad in ("-inf", "inf", "nan", "loud", "--3"):
            for log in (
                MEAN_LINE + f"[Parsed_volumedetect_0 @ 0x2] max_volume: {bad} dB\n",
                f"[Parsed_volumedetect_0 @ 0x2] mean_volume: {bad} dB\n" + MAX_LINE,
                # The last line is the one read, so an earlier good one does not stand in.
                MEAN_LINE
                + MAX_LINE
                + f"[Parsed_volumedetect_0 @ 0x3] max_volume: {bad} dB\n",
            ):
                with self.subTest(log=log):
                    self.assertIsNone(cs_compare_audio.parse_levels(log))

    def test_an_empty_log_gives_none(self) -> None:
        self.assertIsNone(cs_compare_audio.parse_levels(""))

    @given(
        st.text(max_size=300),
        st.integers(-2000, 0),
        st.integers(-2000, 0),
        st.text(max_size=300),
    )
    def test_fuzz_parse_levels(
        self, before: str, mean: int, peak: int, after: str
    ) -> None:
        # Any text gives None or finite levels; lines written into it are read back.
        levels = cs_compare_audio.parse_levels(before + after)
        if levels is not None:
            self.assertTrue(math.isfinite(levels.mean_db))
            self.assertTrue(math.isfinite(levels.peak_db))
        lines = (
            f"\n[Parsed_volumedetect_0 @ 0x1] mean_volume: {mean / 10:.1f} dB\n"
            f"[Parsed_volumedetect_0 @ 0x1] max_volume: {peak / 10:.1f} dB\n"
        )
        clean_after = after
        while "Parsed_volumedetect_" in clean_after:
            clean_after = clean_after.replace("Parsed_volumedetect_", "")
        self.assertEqual(
            cs_compare_audio.parse_levels(before + lines + clean_after),
            Levels(float(f"{mean / 10:.1f}"), float(f"{peak / 10:.1f}")),
        )


# 1024 Hz mono is 2048 bytes a second, so 1024 s over 1024 files is the cap exactly.
_CAP_RATE, _CAP_SECONDS, _CAP_FILES = 1024, 1024.0, 1024


def _cap_excerpt(
    seconds: float, rate: int = _CAP_RATE, channels: int = 1
) -> AudioExcerpt:
    """An excerpt `seconds` long at `rate` and `channels`, for the output-size cap."""
    return AudioExcerpt(start=0.0, seconds=seconds, sample_rate=rate, channels=channels)


class OutputSizeTests(unittest.TestCase):
    def test_the_cap_is_two_gibibytes(self) -> None:
        self.assertEqual(cs_compare_audio.MAX_AUDIO_BYTES, 2 * 1024**3)

    def test_one_wav_is_its_samples_as_16_bit_pcm(self) -> None:
        self.assertEqual(cs_compare_audio.wav_bytes(EXCERPT), 384000)
        self.assertEqual(cs_compare_audio.wav_bytes(_cap_excerpt(1.0)), 2048)
        # 44100 Hz mono over 0.5005 s is 44144.1 bytes of samples, rounded up.
        ex = _cap_excerpt(0.5005, 44100)
        self.assertEqual(cs_compare_audio.wav_bytes(ex), 44145)
        self.assertEqual(cs_compare_audio.audio_bytes(ex, 2), 44145 * 3)

    def test_the_estimate_is_16_bit_pcm_for_the_original_and_each_variant(self) -> None:
        # 48000 Hz, 2 channels, 2 bytes, 2 s, and the original plus 2 variants.
        self.assertEqual(
            cs_compare_audio.audio_bytes(EXCERPT, 2), 48000 * 2 * 2 * 2 * 3
        )

    def test_a_run_at_the_cap_passes(self) -> None:
        ex = _cap_excerpt(_CAP_SECONDS)
        self.assertEqual(
            cs_compare_audio.audio_bytes(ex, _CAP_FILES - 1),
            cs_compare_audio.MAX_AUDIO_BYTES,
        )
        cs_compare_audio.check_audio_bytes(ex, _CAP_FILES - 1)

    def test_a_run_just_under_the_cap_passes(self) -> None:
        cs_compare_audio.check_audio_bytes(_cap_excerpt(_CAP_SECONDS), _CAP_FILES - 2)

    def test_a_run_just_over_the_cap_is_refused_saying_how_to_shrink_it(self) -> None:
        ex = _cap_excerpt(_CAP_SECONDS + 0.001)
        with self.assertRaises(UsageError) as caught:
            cs_compare_audio.check_audio_bytes(ex, _CAP_FILES - 1)
        message = str(caught.exception)
        for part in ["2147 MB", "1024 Hz", "1 channel", "--seconds", "--variants"]:
            with self.subTest(part=part):
                self.assertIn(part, message)

    def test_a_crafted_clip_at_the_probe_bounds_is_refused(self) -> None:
        ex = _cap_excerpt(
            2.0, cs_compare_audio.MAX_SAMPLE_RATE, cs_compare_audio.MAX_CHANNELS
        )
        # About 197 MB a file over 2 s, so eleven files pass the cap.
        with self.assertRaisesRegex(UsageError, "768000 Hz, 64 channels"):
            cs_compare_audio.check_audio_bytes(ex, 10)

    def test_48_khz_stereo_at_the_longest_excerpt_and_most_variants_passes(
        self,
    ) -> None:
        ex = _cap_excerpt(cs_compare.MAX_SECONDS, 48000, 2)
        self.assertLess(
            cs_compare_audio.audio_bytes(ex, MAX_VARIANTS),
            cs_compare_audio.MAX_AUDIO_BYTES,
        )
        cs_compare_audio.check_audio_bytes(ex, MAX_VARIANTS)


if __name__ == "__main__":
    unittest.main()
