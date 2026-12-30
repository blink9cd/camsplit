"""Tests for cs_clean_run: a clean run over a clips folder, its refusals, and its failures.

The fakes are _clean_case's: ffmpeg and ffprobe as seams, so no real program runs.
"""

from __future__ import annotations

import dataclasses
import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_clean  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from _clean_case import (  # noqa: E402 - same bootstrap
    FIRST,
    SECOND,
    CleanCase,
    folder_files,
    record,
)
from cs_clean import CleanSettings  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    InputError,
    UsageError,
)


class CleanRunTests(CleanCase):
    def test_a_run_cleans_every_clip_under_its_own_name_beside_the_clips(self) -> None:
        folder, run = self._clean()
        self.assertEqual(folder, self.run_dir / "clean")
        self.assertEqual(folder_files(folder), ["clean.json", FIRST, SECOND])
        self.assertEqual((folder / FIRST).read_bytes(), b"clean")
        self.assertEqual([r.ok for r in run.results], [True, True])
        self.assertEqual(self.reported, list(run.results))

    def test_each_clip_gets_its_own_deinterlace_choice(self) -> None:
        _, run = self._clean()
        first, second = run.results
        assert first.deinterlace is not None and second.deinterlace is not None
        self.assertEqual((first.deinterlace.applied, first.deinterlace.parity),
                         (True, "bff"))  # fmt: skip
        self.assertFalse(second.deinterlace.applied)
        chains = [c[c.index("-vf") + 1] for c in self._encodes()]
        self.assertTrue(
            chains[0].startswith(
                "bwdif=mode=send_frame:parity=bff:deint=all,fps=30000/1001,"
            )
        )
        self.assertTrue(chains[1].startswith("drawbox="))
        self.assertNotIn("fps=", chains[1])

    def test_each_clip_is_measured_then_encoded_in_name_order(self) -> None:
        self._clean()
        kinds = [
            ("idet" if "idet" in c else "encode", Path(c[c.index("-i") + 1]).name)
            for c in self.ffmpeg.calls
        ]
        self.assertEqual(
            kinds,
            [("idet", FIRST), ("encode", FIRST), ("idet", SECOND), ("encode", SECOND)],
        )

    def test_the_record_names_the_settings_and_each_clips_choice(self) -> None:
        folder, _ = self._clean(CleanSettings(deinterlace="off", denoise="none"))
        doc = record(folder)
        self.assertEqual(doc["source"], "clips")
        self.assertEqual(doc["tool_version"], "9.9.9")
        clips = doc["clips"]
        assert isinstance(clips, list)
        self.assertEqual(
            [(c["file"], c["status"], c["deinterlace"]["applied"]) for c in clips],
            [(FIRST, "OK", False), (SECOND, "OK", False)],
        )
        self.assertEqual(clips[0]["idet"]["verdict"], "interlaced")
        self.assertEqual(
            clips[0]["filter"],
            "drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,chromashift=cbh=-4:crh=-4",
        )

    def test_a_second_run_takes_the_next_free_folder(self) -> None:
        self._clean()
        folder, _ = self._clean()
        self.assertEqual(folder, self.run_dir / "clean-2")

    def test_a_relative_clips_folder_writes_beside_it(self) -> None:
        here = Path.cwd()
        os.chdir(self.clips)
        self.addCleanup(os.chdir, here)
        folder, _ = self._clean(clips=Path("."))
        self.assertEqual(folder.resolve(), self.run_dir / "clean")

    def test_entries_that_are_not_clips_are_skipped_and_recorded(self) -> None:
        (self.clips / "notes.txt").write_bytes(b"x")
        (self.clips / "tape_clip03.part.mp4").write_bytes(b"part")
        folder, run = self._clean()
        self.assertEqual(
            [(s.name, s.reason) for s in run.skipped],
            [("notes.txt", "not a .mp4 clip"),
             ("tape_clip03.part.mp4", "a part file left by an unfinished encode")],
        )  # fmt: skip
        self.assertEqual(len(run.results), 2)
        self.assertEqual(len(record(folder)["skipped"]), 2)  # type: ignore[arg-type]

    def test_the_real_runner_looks_the_programs_up(self) -> None:
        with mock.patch.object(cs_proc, "require_tool", return_value="/x/ff") as req:
            self.assertEqual(cs_clean_run._program("ffmpeg", cs_proc.run), "/x/ff")
        req.assert_called_once_with("ffmpeg")
        self.assertEqual(cs_clean_run._program("ffmpeg", self.ffmpeg), "ffmpeg")

    def test_poster_hook_runs_per_clip_and_selects_real_attacher_for_real_runner(
        self,
    ) -> None:
        import cs_poster

        self.assertIs(
            cs_clean_run._default_poster(cs_clean_run.run_clean),
            cs_poster.attach_poster,
        )
        self.assertIs(
            cs_clean_run._default_poster(self.ffmpeg), cs_clean_run._no_poster
        )
        attached: list[tuple[str, float]] = []

        def fake_poster(
            ffmpeg: str, part: Path, duration: float, *, runner: cs_proc.Runner
        ) -> bool:
            self.assertEqual(ffmpeg, "ffmpeg")
            self.assertIs(runner, self.ffmpeg)
            self.assertTrue(part.is_file())
            attached.append((part.name, duration))
            return False

        folder, run = cs_clean_run.clean_clips(
            self.clips,
            CleanSettings(),
            tool_version="9.9.9",
            runner=self.ffmpeg,
            prober=self.prober,
            report=self.reported.append,
            poster=fake_poster,
        )
        self.assertEqual([r.ok for r in run.results], [True, True])
        self.assertEqual(folder_files(folder), ["clean.json", FIRST, SECOND])
        self.assertEqual(
            attached,
            [("tape_clip01.part.mp4", 12.0), ("tape_clip02.part.mp4", 12.0)],
        )

    def test_clean_or_raise_returns_folder_on_success_and_raises_on_clip_failure(
        self,
    ) -> None:
        with mock.patch.object(
            cs_clean_run,
            "clean_clips",
            side_effect=lambda d, s, **kw: self._clean(s, clips=d),
        ):
            folder = cs_clean_run.clean_or_raise(
                self.clips, CleanSettings(), tool_version="9.9.9"
            )
            self.assertEqual(folder, self.run_dir / "clean")
            self.ffmpeg.fail_encode = {FIRST}
            with self.assertRaisesRegex(
                cs_clean_run.ProcessError, "clean failed on 1 of 2"
            ):
                cs_clean_run.clean_or_raise(
                    self.clips, CleanSettings(), tool_version="9.9.9"
                )


class CleanFailureTests(CleanCase):
    def _assert_first_failed(self, words: str) -> None:
        """Run; the first clip fails with `words` in its reason, the second is cleaned."""
        folder, run = self._clean()
        first, second = run.results
        assert first.reason is not None
        self.assertIn(words, first.reason)
        self.assertTrue(second.ok)
        self.assertEqual(folder_files(folder), ["clean.json", SECOND])
        self.assertEqual(record(folder)["clips"][0]["status"], "FAIL")  # type: ignore[index]

    def test_a_failing_encode_fails_its_clip_removes_its_part_and_goes_on(self) -> None:
        self.ffmpeg.fail_encode = {FIRST}
        self._assert_first_failed("ffmpeg exited 1: Error while filtering")
        _, run = self._clean()
        self.assertIsNotNone(run.results[0].chain)

    def test_a_failing_idet_pass_fails_its_clip_before_the_choice(self) -> None:
        self.ffmpeg.fail_idet = {FIRST}
        self._assert_first_failed("Invalid data found")
        self.assertEqual(len(self._encodes()), 1)
        _, run = self._clean()
        self.assertEqual(
            (run.results[0].idet, run.results[0].deinterlace), (None, None)
        )

    def test_a_clip_ffprobe_cannot_read_fails(self) -> None:
        self.prober.fail = {FIRST}
        self._assert_first_failed("no video stream")

    def test_an_encode_that_wrote_nothing_fails(self) -> None:
        self.ffmpeg.omit = {FIRST}
        self._assert_first_failed("Invalid data found")

    def test_a_result_of_the_wrong_size_sound_or_length_fails(self) -> None:
        for field, words in (("narrow", "is 360x480"), ("silent", "has no audio"),
                             ("short", "lasts 11.000 s")):  # fmt: skip
            with self.subTest(field=field):
                self.setUp()
                setattr(self.prober, field, {FIRST})
                self._assert_first_failed(words)

    def test_under_audio_a_truncated_audio_stream_fails_its_clip(self) -> None:
        self.prober.short_audio = {FIRST}
        folder, run = self._clean(CleanSettings(audio=True))
        first, second = run.results
        assert first.reason is not None
        self.assertIn("audio stream 0", first.reason)
        self.assertTrue(second.ok)
        self.assertEqual(folder_files(folder), ["clean.json", SECOND])

    def test_a_huge_claimed_duration_caps_the_ffmpeg_timeout(self) -> None:
        self.prober.facts = dataclasses.replace(self.prober.facts, duration=1e9)
        _, run = self._clean()
        self.assertEqual([r.ok for r in run.results], [True, True])
        self.assertEqual(set(self.ffmpeg.timeouts), {cs_clean.TIMEOUT_MAX_S})

    def test_a_band_as_tall_as_the_picture_fails_each_clip_before_ffmpeg(self) -> None:
        self.prober.facts = dataclasses.replace(self.prober.facts, width=64, height=64)
        folder, run = self._clean(CleanSettings(band_lines=64))
        self.assertEqual([r.ok for r in run.results], [False, False])
        assert run.results[0].reason is not None
        self.assertIn("--band-lines 64 is not below", run.results[0].reason)
        self.assertEqual(self.ffmpeg.calls, [])
        self.assertEqual(folder_files(folder), ["clean.json"])

    def test_a_clip_changed_mid_encode_fails_and_the_run_raises(self) -> None:
        self.ffmpeg.on_encode = [self.first]
        with self.assertRaises(InputChangedError):
            self._clean()
        folder = self.run_dir / "clean"
        self.assertEqual(folder_files(folder), ["clean.json", SECOND])
        clips = record(folder)["clips"]
        assert isinstance(clips, list)
        self.assertIn("input changed", clips[0]["reason"])
        self.assertEqual(clips[1]["status"], "OK")

    def test_a_part_name_another_program_holds_is_left_and_the_clip_fails(self) -> None:
        folder = self.run_dir / "clean"
        real_mkdir = Path.mkdir

        def mkdir_and_plant(path: Path, *args: object, **kwargs: object) -> None:
            real_mkdir(path, *args, **kwargs)  # type: ignore[arg-type]
            if path == folder:
                (folder / "tape_clip01.part.mp4").write_bytes(b"theirs")

        with mock.patch.object(Path, "mkdir", mkdir_and_plant):
            _, run = self._clean()
        self.assertIn("is taken by another program", run.results[0].reason or "")
        self.assertTrue(run.results[1].ok)
        self.assertEqual((folder / "tape_clip01.part.mp4").read_bytes(), b"theirs")
        self.assertEqual(len(self._encodes()), 1)

    def _disk_full_for_first(self) -> None:
        """Make creating the first clip's part fail as a full disk does."""
        real_make_part = cs_clean_run._make_part

        def make_part(part: Path) -> None:
            if part.name == "tape_clip01.part.mp4":
                raise OSError(errno.ENOSPC, "No space left on device", str(part))
            real_make_part(part)

        self.enterContext(mock.patch.object(cs_clean_run, "_make_part", make_part))

    def test_an_os_error_fails_its_clip_in_one_line_and_the_run_goes_on(self) -> None:
        self._disk_full_for_first()
        self._assert_first_failed("No space left on device")
        _, run = self._clean()
        self.assertEqual(
            run.results[0].reason, "tape_clip01.part.mp4: No space left on device"
        )

    def test_an_os_error_still_confirms_every_clip_at_the_end(self) -> None:
        self._disk_full_for_first()
        self.ffmpeg.on_encode = [self.first]
        with self.assertRaises(InputChangedError):
            self._clean()
        clips = record(self.run_dir / "clean")["clips"]
        assert isinstance(clips, list)
        self.assertEqual([c["status"] for c in clips], ["FAIL", "OK"])

    def test_an_os_error_without_a_file_name_keeps_its_own_words(self) -> None:
        self.ffmpeg.raise_os_error = {SECOND}
        _, run = self._clean()
        self.assertEqual(run.results[1].reason, "Permission denied")
        self.assertTrue(run.results[0].ok)

    def test_os_error_reason_decodes_bytes_filename(self) -> None:
        exc = OSError(errno.EACCES, "Permission denied", b"/tmp/dir/clip.mp4")
        self.assertEqual(
            cs_clean_run.os_error_reason(exc), "clip.mp4: Permission denied"
        )

    def test_a_name_another_program_claims_is_never_overwritten(self) -> None:
        self.ffmpeg.also_write = self.run_dir / "clean" / FIRST
        folder, run = self._clean()
        self.assertEqual((folder / FIRST).read_bytes(), b"another program's")
        assert run.results[0].reason is not None
        self.assertIn("already exists", run.results[0].reason)

    def test_a_record_name_another_program_claims_is_refused(self) -> None:
        self.ffmpeg.also_write = self.run_dir / "clean" / "clean.json"
        with self.assertRaisesRegex(UsageError, "never overwritten"):
            self._clean()

    def test_a_clip_changed_before_a_crash_is_what_the_run_raises(self) -> None:
        self.ffmpeg.also_write = self.run_dir / "clean" / "clean.json"
        self.ffmpeg.on_encode = [self.second]
        with self.assertRaises(InputChangedError) as caught:
            self._clean()
        self.assertIsInstance(caught.exception.__cause__, UsageError)


class CleanRefusalTests(CleanCase):
    def _assert_refused(self, error: type[Exception], words: str) -> None:
        """The run is refused with `words`, before any call and any folder."""
        with self.assertRaisesRegex(error, words):
            self._clean()
        self.assertEqual(self.ffmpeg.calls, [])
        self.assertFalse((self.run_dir / "clean").exists())

    def test_a_missing_clips_folder_is_refused(self) -> None:
        self.clips = self.run_dir / "nowhere"
        self._assert_refused(InputError, "is not a folder of clips")

    def test_a_folder_with_no_clip_is_refused(self) -> None:
        for clip in (self.first, self.second):
            clip.unlink()
        (self.clips / "notes.txt").write_bytes(b"x")
        self._assert_refused(InputError, "holds no .mp4 clip")

    def test_clips_in_an_inputs_folder_are_never_cleaned_into_it(self) -> None:
        inputs = self.tmp.resolve() / "area" / "inputs"
        self.clips = inputs / "clips"
        self.clips.mkdir(parents=True)
        (self.clips / FIRST).write_bytes(b"clip")
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            self._clean()
        self.assertFalse((inputs / "clean").exists())

    def test_an_unreadable_clip_is_refused_before_any_write(self) -> None:
        self.second.chmod(0)
        self.addCleanup(self.second.chmod, 0o644)
        if os.access(self.second, os.R_OK):  # pragma: no cover - run as root
            self.skipTest("root reads any file")
        self._assert_refused(InputError, "cannot read")


if __name__ == "__main__":
    unittest.main()
