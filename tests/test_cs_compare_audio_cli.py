"""Tests for cs_compare_audio_cli: an audio run, its refusals, and its failure routes.

The fakes are _compare_audio_case's: ffmpeg, ffprobe and the clock, so no real program
runs. The command line's half is test_cs_compare_audio_main.
"""

from __future__ import annotations

import dataclasses
import errno
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

from _compare_audio_case import (  # noqa: E402 - import follows the bootstrap above
    CHANNELS,
    RATE,
    REAL_COMPARE_AUDIO_CLIP,
    SETTINGS,
    AudioCase,
)
from _compare_case import FakeProber, folder_files  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
from cs_compare_audio import (  # noqa: E402 - same bootstrap
    WAV_MARGIN_BYTES,
    Levels,
)
from cs_compare_variants import Variant  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    ProcessError,
    UsageError,
)

ALL_FILES = [
    "audio/hiss.wav", "audio/hp.wav", "audio/original.wav",
    "compare.html", "compare.json",
]  # fmt: skip


def _kind(argv: list[str]) -> str:
    """What one call the fake saw was: a probe, a level pass, a timing pass, a render."""
    if argv[0] == "ffprobe":
        return "streams" if "stream=index,sample_rate,channels" in argv else "length"
    if "volumedetect" in argv:
        return "levels"
    return "time" if "null" in argv else "render"


class AudioRunTests(AudioCase):
    def test_a_run_writes_every_file_and_both_pages(self) -> None:
        folder, results = self._run()
        self.assertEqual(folder, self.folder)
        self.assertEqual(folder_files(folder), ALL_FILES)
        self.assertEqual([r.ok for r in results], [True, True])
        self.assertEqual(self.reported, list(results))
        first = results[0]
        self.assertEqual((first.filter_seconds, first.realtime), (0.5, 4.0))
        self.assertEqual(first.audio, "audio/hp.wav")
        self.assertEqual(first.levels, Levels(-30.5, -20.0))

    def test_a_sound_ending_inside_the_excerpt_sets_the_span_and_speed(self) -> None:
        # The 2 s excerpt holds 1.5 s of sound: a half-second pass is 3x, not 4x.
        self.ffmpeg.durations = {"original": "1.500000", "hp": "1.5", "hiss": "1.5"}
        folder, results = self._run()
        self.assertEqual([r.realtime for r in results], [3.0, 3.0])
        page = (folder / "compare.html").read_text(encoding="utf-8")
        self.assertIn("1.500 s from 1.000 s", page)
        self.assertNotIn("2.000 s from", page)

    def test_every_passing_result_has_its_speed_and_file(self) -> None:
        # The page reads all three off every OK result.
        _, results = self._run()
        for result in results:
            with self.subTest(name=result.variant.name):
                self.assertTrue(result.ok)
                self.assertIsNotNone(result.filter_seconds)
                self.assertIsNotNone(result.realtime)
                self.assertIsNotNone(result.audio)

    def test_the_json_records_the_run(self) -> None:
        doc = self._doc(self._run()[0])
        self.assertEqual((doc["mode"], doc["clip"]), ("audio", "Tape One.mp4"))
        self.assertEqual((doc["sample_rate"], doc["channels"]), (RATE, CHANNELS))
        self.assertEqual((doc["start"], doc["seconds"], doc["streams"]), (1.0, 2.0, 1))
        self.assertEqual(
            doc["original"],
            {"audio": "audio/original.wav", "seconds": 2.0,
             "mean_db": -30.5, "peak_db": -20.0},
        )  # fmt: skip
        page = (self.folder / "compare.html").read_text(encoding="utf-8")
        self.assertIn('src="audio/hp.wav"', page)

    def test_the_calls_are_the_probe_the_original_then_each_variant(self) -> None:
        self._run()
        variant = ["time", "render", "length", "levels"]
        self.assertEqual(
            [_kind(c) for c in self.ffmpeg.calls],
            ["streams", "render", "length", "levels", *variant, *variant],
        )

    def test_every_render_is_at_the_clips_rate_and_channels(self) -> None:
        self._run()
        renders = [c for c in self.ffmpeg.calls if _kind(c) == "render"]
        self.assertEqual(len(renders), 3)
        for argv in renders:
            with self.subTest(out=argv[-1]):
                at = argv.index("-ar")
                self.assertEqual(
                    argv[at : at + 4], ["-ar", str(RATE), "-ac", str(CHANNELS)]
                )

    def test_every_render_is_bounded_and_no_other_pass_is(self) -> None:
        self._run()
        # 2 s of 16-bit PCM at the clip's rate and channels, plus the margin.
        bound = str(RATE * CHANNELS * 2 * 2 + WAV_MARGIN_BYTES)
        for argv in self.ffmpeg.calls:
            with self.subTest(kind=_kind(argv), out=argv[-1]):
                if _kind(argv) == "render":
                    self.assertEqual(argv[argv.index("-fs") + 1], bound)
                else:
                    self.assertNotIn("-fs", argv)

    def test_nothing_is_written_outside_the_claimed_folder(self) -> None:
        # Resolved, as the folder is: a temp folder may sit behind a link.
        tmp = self.tmp.resolve()
        before = {p for p in tmp.rglob("*") if p.is_file()}
        folder, _ = self._run()
        after = {p for p in tmp.rglob("*") if p.is_file()}
        self.assertEqual(len(after - before), len(ALL_FILES))
        for path in after - before:
            with self.subTest(path=path.name):
                self.assertTrue(path.is_relative_to(folder))
        self.assertEqual(self.clip.read_bytes(), b"clip")

    def test_a_baseline_runs_under_the_original_and_each_variant(self) -> None:
        settings = dataclasses.replace(SETTINGS, baseline="highpass=f=50")
        self._run(settings)
        original = self.ffmpeg.calls[1]
        self.assertEqual(original[original.index("-af") + 1], "highpass=f=50")
        timing = self.ffmpeg.calls[4]
        self.assertEqual(timing[timing.index("-af") + 1], "highpass=f=50,highpass=f=80")
        self.assertEqual(self._doc(self.folder)["baseline"], "highpass=f=50")

    def test_a_clip_with_two_streams_says_so(self) -> None:
        self.ffmpeg.streams = f"1,{RATE},2\n2,8000,1\n"
        self.assertEqual(self._doc(self._run()[0])["streams"], 2)

    def test_a_second_run_takes_the_next_free_folder(self) -> None:
        self._run()
        folder, _ = self._run()
        self.assertEqual(folder.name, "compare-2")

    def test_the_default_report_prints_nothing(self) -> None:
        folder, _ = REAL_COMPARE_AUDIO_CLIP(
            self.clip, None, SETTINGS, tool_version="9.9.9",
            runner=self.ffmpeg, prober=FakeProber(), clock=self._clock(),
        )  # fmt: skip
        self.assertEqual(folder_files(folder), ALL_FILES)


class RefusalTests(AudioCase):
    def test_a_clip_with_no_audio_stream_is_refused_before_any_write(self) -> None:
        self.ffmpeg.streams = ""
        with self.assertRaisesRegex(UsageError, "no audio stream"):
            self._run()
        self.assertFalse(self.work.exists())

    def test_a_start_at_the_clips_end_is_refused_before_any_write(self) -> None:
        with self.assertRaisesRegex(UsageError, "past the clip's end"):
            self._run(dataclasses.replace(SETTINGS, start=20.0))
        self.assertFalse(self.work.exists())

    def test_an_excerpt_holding_no_audio_is_refused_and_leaves_no_file(self) -> None:
        self.ffmpeg.durations = {"original": "N/A"}
        with self.assertRaisesRegex(UsageError, "holds no audio"):
            self._run()
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.folder.parent.is_dir())

    def test_an_original_longer_than_the_excerpt_is_refused_and_leaves_no_file(
        self,
    ) -> None:
        # A clip whose audio timestamps are squashed decodes past the excerpt it cut.
        self.ffmpeg.durations = {"original": "2.100001"}
        with self.assertRaisesRegex(UsageError, "timestamps do not match"):
            self._run()
        self.assertFalse(self.folder.exists())
        self.assertEqual([p for p in self.work.rglob("*") if p.is_file()], [])

    def test_an_original_that_reached_its_size_cap_is_refused(self) -> None:
        # At a high byte rate, -fs cuts a squashed original inside the length tolerance.
        self.ffmpeg.from_cap = {"original": 0}
        with self.assertRaisesRegex(UsageError, "reached its size cap"):
            self._run()
        self.assertFalse(self.folder.exists())
        self.assertEqual([p for p in self.work.rglob("*") if p.is_file()], [])
        self.assertNotIn("length", [_kind(c) for c in self.ffmpeg.calls])

    def test_an_original_the_tolerance_past_the_excerpt_runs(self) -> None:
        self.ffmpeg.durations = {"original": "2.100000"}
        folder, results = self._run()
        self.assertEqual(folder_files(folder), ALL_FILES)
        self.assertEqual([r.ok for r in results], [True, True])

    def test_no_audio_leaves_a_folder_holding_another_file_in_place(self) -> None:
        # rmdir never deletes a file: a folder another program wrote into stays.
        other = self.folder / "audio" / "other.txt"
        self.ffmpeg.durations = {"original": "N/A"}
        self.ffmpeg.also_write = other
        with self.assertRaisesRegex(UsageError, "holds no audio"):
            self._run()
        self.assertEqual(other.read_bytes(), b"another program's")

    def test_a_run_that_would_write_past_the_cap_is_refused_before_any_write(
        self,
    ) -> None:
        # 768 kHz, 64 channels: about 197 MB a file over 2 s, so twelve files pass 2 GiB.
        self.ffmpeg.streams = "1,768000,64\n"
        many = tuple(Variant(f"v{n}", "anull") for n in range(11))
        with self.assertRaisesRegex(UsageError, "768000 Hz, 64 channels"):
            self._run(dataclasses.replace(SETTINGS, variants=many))
        self.assertFalse(self.work.exists())

    def test_a_failing_original_stops_the_run_and_leaves_no_part(self) -> None:
        self.ffmpeg.fail_render = {"original"}
        with self.assertRaisesRegex(ProcessError, "Invalid argument"):
            self._run()
        self.assertEqual(folder_files(self.folder), [])
        self.assertNotIn("time", [_kind(c) for c in self.ffmpeg.calls])

    def test_an_empty_original_stops_the_run(self) -> None:
        self.ffmpeg.empty = {"original"}
        with self.assertRaisesRegex(ProcessError, "ffmpeg wrote no original audio"):
            self._run()
        self.assertEqual(folder_files(self.folder), [])

    def test_unread_original_levels_are_none_and_the_run_goes_on(self) -> None:
        for field in ("fail_levels", "unread_levels"):
            with self.subTest(field=field):
                setattr(self.ffmpeg, field, {"original"})
                folder, results = self._run()
                original = self._doc(folder)["original"]
                assert isinstance(original, dict)
                self.assertEqual(
                    (original["mean_db"], original["peak_db"]), (None, None)
                )
                self.assertEqual([r.ok for r in results], [True, True])
                setattr(self.ffmpeg, field, set())

    def test_a_page_name_another_program_claims_is_never_overwritten(self) -> None:
        taken = self.folder / "compare.json"
        self.ffmpeg.also_write = taken
        with self.assertRaisesRegex(UsageError, "never overwritten"):
            self._run()
        self.assertEqual(taken.read_bytes(), b"another program's")


class FailingVariantTests(AudioCase):
    def _assert_failed_alone(self, reason: str) -> None:
        """Run; the first variant failed for `reason` and left no file; the next passed."""
        folder, results = self._run()
        self.assertEqual([r.ok for r in results], [False, True])
        failed = results[0]
        self.assertEqual(failed.reason, reason)
        self.assertEqual(
            (failed.filter_seconds, failed.realtime, failed.audio, failed.levels),
            (None, None, None, None),
        )
        self.assertFalse([f for f in folder_files(folder) if "hp" in f])
        self.assertIn("audio/hiss.wav", folder_files(folder))

    def test_a_failing_timing_pass_fails_the_variant_and_skips_its_render(self) -> None:
        self.ffmpeg.fail_timing = {"highpass=f=80"}
        self._assert_failed_alone("ffmpeg exited 1: No such filter 'highpass=f=80'")
        self.assertEqual([_kind(c) for c in self.ffmpeg.calls].count("render"), 2)

    def test_a_failing_render_fails_the_variant_and_removes_its_part(self) -> None:
        self.ffmpeg.fail_render = {"hp"}
        self._assert_failed_alone("ffmpeg exited 1: Invalid argument")

    def test_an_empty_file_fails_the_variant(self) -> None:
        self.ffmpeg.empty = {"hp"}
        self._assert_failed_alone("ffmpeg wrote no filtered audio")

    def test_a_changed_length_fails_the_variant(self) -> None:
        self.ffmpeg.durations = {"hp": "1.5"}
        self._assert_failed_alone(
            "the filter changed the audio's length: 1.500 s where the original is "
            "2.000 s"
        )

    def test_a_file_that_reached_its_size_cap_fails_the_variant(self) -> None:
        bound = RATE * CHANNELS * 2 * 2 + WAV_MARGIN_BYTES
        self.ffmpeg.from_cap = {"hp": 0}
        self._assert_failed_alone(
            f"the filtered audio reached the size cap of {bound} bytes: ffmpeg cut it "
            "short"
        )

    def test_a_file_one_byte_under_its_size_cap_passes(self) -> None:
        self.ffmpeg.from_cap = {"original": -1, "hp": -1, "hiss": -1}
        folder, results = self._run()
        self.assertEqual([r.ok for r in results], [True, True])
        self.assertEqual(folder_files(folder), ALL_FILES)

    def test_an_unreadable_length_fails_the_variant(self) -> None:
        self.ffmpeg.durations = {"hp": "N/A"}
        self._assert_failed_alone("ffprobe gave no length for the filtered audio")

    def test_a_failed_or_unread_level_pass_leaves_the_variant_ok(self) -> None:
        for field in ("fail_levels", "unread_levels"):
            with self.subTest(field=field):
                setattr(self.ffmpeg, field, {"hp"})
                folder, results = self._run()
                self.assertTrue(results[0].ok)
                self.assertIsNone(results[0].levels)
                self.assertEqual(results[1].levels, Levels(-30.5, -20.0))
                page = (folder / "compare.html").read_text(encoding="utf-8")
                self.assertIn("levels not read", page)
                setattr(self.ffmpeg, field, set())

    def test_a_part_name_another_program_holds_fails_the_variant_and_stays(
        self,
    ) -> None:
        held = self.folder / "audio" / "hp.part.wav"
        self.ffmpeg.on_timing = [held]
        folder, results = self._run()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertEqual(
            results[0].reason,
            f"{Path('audio/hp.part.wav')} is taken by another program; it is left as it is",
        )
        self.assertEqual(held.read_bytes(), b"changed")
        self.assertEqual(
            [f for f in folder_files(folder) if "hp" in f], ["audio/hp.part.wav"]
        )

    def test_a_published_name_another_program_takes_fails_the_variant(self) -> None:
        taken = self.folder / "audio" / "hp.wav"
        self.ffmpeg.also_write = taken
        _, results = self._run()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertIn("never overwritten", results[0].reason or "")
        self.assertEqual(taken.read_bytes(), b"another program's")

    def test_no_reason_names_the_clips_folder(self) -> None:
        real_timing = self.ffmpeg._timing

        def timing(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "highpass=f=80" in argv:
                raise ProcessError(f"ffmpeg exited 1: file:{self.clip}: Invalid data")
            return real_timing(argv)

        self.ffmpeg._timing = timing  # type: ignore[method-assign]
        _, results = self._run()
        self.assertEqual(
            results[0].reason, "ffmpeg exited 1: Tape One.mp4: Invalid data"
        )


class FingerprintTests(AudioCase):
    def test_a_clip_changed_mid_run_raises_after_the_pages(self) -> None:
        self.ffmpeg.on_timing = [self.clip]
        with self.assertRaises(InputChangedError):
            self._run()
        self.assertTrue((self.folder / "compare.html").is_file())
        self.assertTrue((self.folder / "compare.json").is_file())

    def test_a_failing_original_with_a_changed_clip_raises_the_change(self) -> None:
        self.ffmpeg.fail_render = {"original"}
        self.ffmpeg.also_write = self.clip
        with self.assertRaises(InputChangedError) as caught:
            self._run()
        self.assertIsInstance(caught.exception.__cause__, ProcessError)

    def test_a_failure_with_the_clip_unchanged_is_raised_as_it_is(self) -> None:
        self.ffmpeg.fail_render = {"original"}
        with self.assertRaises(ProcessError) as caught:
            self._run()
        self.assertNotIsInstance(caught.exception, InputChangedError)


class DiskErrorTests(AudioCase):
    def test_a_disk_error_fails_that_variant_and_keeps_the_report(self) -> None:
        # A full disk or a refused permission while one variant's file is made fails
        # that variant only, as in a picture run: compare.json is still written.
        real = cs_compare_parts.make_parts

        def full_once(finals: Sequence[Path]) -> list[Path]:
            if finals[-1].name == "hp.wav":
                raise OSError(errno.ENOSPC, "No space left on device", str(finals[-1]))
            return real(finals)

        with mock.patch.object(cs_compare_parts, "make_parts", full_once):
            folder, results = self._run()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertEqual(
            results[0].reason,
            f"[Errno 28] No space left on device: '{Path('audio/hp.wav')}'",
        )
        self.assertIn("compare.json", folder_files(folder))


if __name__ == "__main__":
    unittest.main()
