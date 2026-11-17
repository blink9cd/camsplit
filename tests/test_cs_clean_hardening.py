"""Tests for cs_clean_run's hardening: no folder path in a reason, parts never removed by name.

The fakes are _clean_case's; each case here feeds the run what a hostile or broken clip
makes a real ffmpeg or ffprobe say, and checks what is recorded and what is left.
"""

from __future__ import annotations

import dataclasses
import functools
import inspect
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import cs_clean  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_publish  # noqa: E402 - same bootstrap
from _clean_case import FIRST, SECOND, CleanCase, folder_files  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

#: What ffprobe prints for a picture renamed `.mp4`: a video stream, but no duration.
NO_DURATION = json.dumps(
    {"streams": [{"codec_type": "video", "width": 9, "height": 9,
                  "r_frame_rate": "25/1"}], "format": {}}
)  # fmt: skip


class ReasonPathTests(CleanCase):
    """No recorded reason names the clips folder, the clean folder, or the folder above."""

    def _folders(self) -> list[str]:
        """Every absolute folder a reason must not carry."""
        return [str(self.tmp), str(self.tmp.resolve()), str(self.run_dir)]

    def _assert_no_folder(self, folder: Path, reasons: Sequence[str | None]) -> None:
        """Neither `reasons` nor clean.json in `folder` names one of the folders."""
        text = (folder / "clean.json").read_text(encoding="utf-8")
        for path in self._folders():
            self.assertNotIn(path, text)
            for reason in reasons:
                self.assertNotIn(path, reason or "")

    def test_a_clip_ffprobe_reads_no_duration_from_fails_by_its_name(self) -> None:
        def runner(argv: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(list(argv), 0, NO_DURATION, "")

        real = self.prober
        probe = functools.partial(cs_probe.probe, runner=runner)
        self.prober = lambda p: probe(p) if p.name == FIRST else real(p)  # type: ignore[assignment,misc]
        folder, run = self._clean()
        self.assertEqual(run.results[0].reason, f"cannot read {FIRST}: 'duration'")
        self.assertTrue(run.results[1].ok)
        self._assert_no_folder(folder, [r.reason for r in run.results])

    def test_ffmpegs_words_naming_the_clip_or_its_part_lose_the_folder(self) -> None:
        clean = self.run_dir / "clean"
        messages = {
            FIRST: f"ffmpeg exited 1: file:{self.first}: Invalid data found",
            SECOND: f"ffmpeg exited 1: file:{clean}/tape_clip02.part.mp4: No space",
        }
        real = self.ffmpeg

        def runner(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            name = Path(argv[argv.index("-i") + 1]).name
            if "idet" not in argv:
                raise ProcessError(messages[name])
            return real(argv, timeout)

        self.ffmpeg = runner  # type: ignore[assignment]
        folder, run = self._clean()
        self.assertEqual(
            [r.reason for r in run.results],
            [f"ffmpeg exited 1: {FIRST}: Invalid data found",
             "ffmpeg exited 1: tape_clip02.part.mp4: No space"],
        )  # fmt: skip
        self._assert_no_folder(folder, [r.reason for r in run.results])

    def test_an_os_error_whose_words_name_a_path_loses_the_folder(self) -> None:
        def make_part(part: Path) -> None:
            raise OSError(f"cannot make {part}")

        self.enterContext(mock.patch.object(cs_clean_run, "_make_part", make_part))
        folder, run = self._clean()
        self.assertEqual(run.results[0].reason, "cannot make tape_clip01.part.mp4")
        self._assert_no_folder(folder, [r.reason for r in run.results])


class ForcedDemuxerTests(CleanCase):
    def test_clean_probes_every_clip_as_mp4_by_default(self) -> None:
        seen: list[list[str]] = []

        def runner(argv: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            seen.append(list(argv))
            return subprocess.CompletedProcess(list(argv), 0, NO_DURATION, "")

        default = inspect.signature(cs_clean_run.clean_clips).parameters["prober"]
        self.assertIs(default.default, cs_clean_run.CLIP_PROBER)
        with self.assertRaises(InputError):
            cs_clean_run.CLIP_PROBER(self.first, runner=runner)
        self.assertEqual(seen[0][-3:], ["-f", "mp4", f"file:{self.first}"])


class PartOwnershipTests(CleanCase):
    def test_a_part_handed_to_publish_is_never_removed_by_name_after(self) -> None:
        real_publish = cs_publish.publish_file
        theirs: list[Path] = []

        def publish_then_taken(part: Path, final: Path) -> None:
            real_publish(part, final)
            part.write_bytes(b"another program's")  # the freed name, taken at once
            theirs.append(part)

        self.enterContext(
            mock.patch.object(cs_clean_run, "publish_file", publish_then_taken)
        )
        folder, run = self._clean()
        self.assertTrue(all(r.ok for r in run.results))
        self.assertEqual([p.read_bytes() for p in theirs], [b"another program's"] * 2)
        self.assertIn("tape_clip01.part.mp4", folder_files(folder))


class FrameRateTests(CleanCase):
    def test_a_clip_with_no_positive_frame_rate_fails_and_clean_json_is_written(
        self,
    ) -> None:
        for fps in (0.0, -25.0):
            with self.subTest(fps=fps):
                self.setUp()
                self.prober.facts = dataclasses.replace(self.prober.facts, fps=fps)
                folder, run = self._clean()
                self.assertEqual([r.ok for r in run.results], [False, False])
                self.assertIn("frame rate", run.results[0].reason or "")
                self.assertEqual(folder_files(folder), ["clean.json"])

    def test_the_rate_check_refuses_only_a_rate_that_is_not_positive(self) -> None:
        facts = ProbeFacts(duration=1.0, fps=25.0, width=9, height=9, has_audio=False)
        cs_clean.check_rate(facts)
        for fps in (0.0, -1.0, float("nan")):
            with (
                self.subTest(fps=fps),
                self.assertRaisesRegex(InputError, "frame rate"),
            ):
                cs_clean.check_rate(dataclasses.replace(facts, fps=fps))


if __name__ == "__main__":
    unittest.main()
