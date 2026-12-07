"""Tests for cs_compare_cli's failure routes: missing outputs, frame counts, part files.

Each fails one variant, or the whole run, in a way a real ffmpeg can, under
_compare_case's fakes, and checks what is left behind and that the clip is still checked.
"""

from __future__ import annotations

import errno
import inspect
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

from _compare_case import CompareCase, folder_files  # noqa: E402 - import follows the bootstrap above
import cs_compare_cli  # noqa: E402 - same bootstrap
import cs_compare_parts  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    InputError,
    ProcessError,
    UsageError,
)


class MissingOutputTests(CompareCase):
    def test_a_variant_still_ffmpeg_never_wrote_fails_the_variant(self) -> None:
        # ffmpeg exits 0 and writes no PNG for a pick past the last decoded frame.
        self.ffmpeg.omit = {"soft_02"}
        folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertEqual(results[0].reason, "ffmpeg wrote no still of frame 44")
        self.assertFalse([f for f in folder_files(folder) if "soft" in f])

    def test_a_video_ffmpeg_never_wrote_fails_the_variant(self) -> None:
        self.ffmpeg.omit = {"shake.part.mp4"}
        _, results = self._compare()
        self.assertEqual(results[1].reason, "ffmpeg wrote no side-by-side video")

    def test_an_original_still_ffmpeg_never_wrote_stops_the_run(self) -> None:
        self.ffmpeg.omit = {"original_01"}
        with self.assertRaisesRegex(ProcessError, "no still of frame 15"):
            self._compare()
        self.assertEqual(folder_files(self.work / "tape_one" / "compare"), [])

    def test_an_excerpt_whose_video_decodes_to_no_frame_is_refused(self) -> None:
        self.ffmpeg.idet = (
            "Multi frame detection: TFF: 0 BFF: 0 Progressive: 0 Undetermined: 0\n"
        )
        with self.assertRaisesRegex(UsageError, "no video frame"):
            self._compare()
        self.assertFalse(self.work.exists())

    def test_the_picks_come_from_the_frames_idet_saw(self) -> None:
        self.ffmpeg.idet = (
            "Multi frame detection: TFF: 0 BFF: 0 Progressive: 10 Undetermined: 0\n"
        )
        folder, _ = self._compare()
        doc = self._doc(folder)
        self.assertEqual((doc["frames"], doc["picks"]), (10, [2, 8]))


class FrameCountTests(CompareCase):
    def test_a_filter_that_changes_the_frame_count_fails(self) -> None:
        self.ffmpeg.short = {"soft"}
        folder, results = self._compare()
        self.assertEqual(
            results[0].reason,
            "the filter changed the frame count: the side-by-side video holds 19 "
            "frames where the excerpt has 59",
        )
        self.assertFalse([f for f in folder_files(folder) if "soft" in f])


class PartFileTests(CompareCase):
    def test_a_part_name_another_program_holds_survives_and_fails_the_variant(
        self,
    ) -> None:
        held = self.work / "tape_one" / "compare" / "stills" / "soft_02.part.png"
        self.ffmpeg.on_timing = [held]
        folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertIn("soft_02.part.png is taken", results[0].reason or "")
        self.assertEqual(held.read_bytes(), b"changed")
        # The parts compare did make before it met the taken name are gone.
        self.assertEqual(
            [f for f in folder_files(folder) if "soft" in f],
            ["stills/soft_02.part.png"],
        )

    def test_a_collision_partway_records_what_was_published(self) -> None:
        taken = self.work / "tape_one" / "compare" / "stills" / "soft_02.png"
        self.ffmpeg.also_write = taken
        folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertIn("never overwritten", results[0].reason or "")
        self.assertEqual(
            (results[0].stills, results[0].video), (("stills/soft_01.png",), None)
        )
        self.assertEqual(taken.read_bytes(), b"another program's")
        self.assertEqual(
            [f for f in folder_files(folder) if "soft" in f],
            ["stills/soft_01.png", "stills/soft_02.png"],
        )
        variants = self._doc(folder)["variants"]
        assert isinstance(variants, list)
        self.assertEqual(variants[0]["stills"], ["stills/soft_01.png"])
        page = (folder / "compare.html").read_text(encoding="utf-8")
        self.assertIn('href="stills/soft_01.png"', page)


class ReasonPathTests(CompareCase):
    def test_no_reason_names_the_clips_folder_or_the_work_folder(self) -> None:
        # ffmpeg names the clip as it was given; a part name taken names the folder.
        real_timing = self.ffmpeg._timing

        def timing(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "hqdn3d=4" in argv:
                raise ProcessError(f"ffmpeg exited 1: file:{self.clip}: Invalid data")
            return real_timing(argv)

        self.ffmpeg._timing = timing  # type: ignore[method-assign]
        stills = self.work / "tape_one" / "compare" / "stills"
        self.ffmpeg.on_timing = [stills / "shake_01.part.png"]
        folder, results = self._compare()
        self.assertEqual(
            [r.reason for r in results],
            ["ffmpeg exited 1: Tape One.mp4: Invalid data",
             f"{Path('stills/shake_01.part.png')} is taken by another program; it is "
             "left as it is"],
        )  # fmt: skip
        page = (folder / "compare.json").read_text(encoding="utf-8")
        for path in (str(self.tmp), str(self.tmp.resolve())):
            self.assertNotIn(path, page)


class FingerprintTests(CompareCase):
    def test_failing_stills_with_a_changed_clip_raise_the_change(self) -> None:
        self.ffmpeg.fail_stills = True
        self.ffmpeg.on_stills = [self.clip]
        with self.assertRaises(InputChangedError) as caught:
            self._compare()
        self.assertIsInstance(caught.exception.__cause__, ProcessError)

    def test_a_publish_collision_with_a_changed_clip_raises_the_change(self) -> None:
        self.ffmpeg.also_write = (
            self.work / "tape_one" / "compare" / "stills" / "original_01.png"
        )
        self.ffmpeg.on_stills = [self.clip]
        with self.assertRaises(InputChangedError) as caught:
            self._compare()
        self.assertIsInstance(caught.exception.__cause__, UsageError)

    def test_a_failure_with_the_clip_unchanged_is_raised_as_it_is(self) -> None:
        self.ffmpeg.fail_stills = True
        with self.assertRaises(ProcessError) as caught:
            self._compare()
        self.assertNotIsInstance(caught.exception, InputChangedError)


class ForcedDemuxerTests(unittest.TestCase):
    def test_compare_probes_a_clip_named_mp4_as_mp4_by_default(self) -> None:
        seen: list[list[str]] = []

        def runner(argv: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            seen.append(list(argv))
            return subprocess.CompletedProcess(list(argv), 0, "{}", "")

        default = inspect.signature(cs_compare_cli.compare_clip).parameters["prober"]
        self.assertIs(default.default, cs_compare_parts.probe_clip)
        for name in ("c.mp4", "tape.mkv"):
            with self.assertRaises(InputError):
                cs_compare_parts.probe_clip(Path(name), runner=runner)
        self.assertEqual(seen[0][-3:], ["-f", "mp4", "file:c.mp4"])
        self.assertNotIn("-f", seen[1])


class DiskErrorTests(CompareCase):
    def test_a_disk_error_fails_that_variant_and_keeps_the_report(self) -> None:
        # A full disk or a refused permission while one variant's parts are made fails
        # that variant only: the others still run and compare.json is still written.
        real = cs_compare_parts.make_parts

        def full_once(finals: Sequence[Path]) -> list[Path]:
            if finals[-1].name.startswith("soft"):
                raise OSError(errno.ENOSPC, "No space left on device", str(finals[-1]))
            return real(finals)

        with mock.patch.object(cs_compare_parts, "make_parts", full_once):
            folder, results = self._compare()
        self.assertEqual([r.ok for r in results], [False, True])
        self.assertEqual(
            results[0].reason,
            f"[Errno 28] No space left on device: '{Path('videos/soft.mp4')}'",
        )
        self.assertIn("compare.json", folder_files(folder))


if __name__ == "__main__":
    unittest.main()
