"""Tests for cs_cut: the encode argv, the after-encode check, and cutting a whole plan.

The encoder and the prober are replaced by fakes: the fake encoder writes each part file
as a small JSON note of the duration it was asked for, and the fake prober reads that note
back, so a test can make a clip come out too short or without its audio.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_cut  # noqa: E402 - import follows the sys.path bootstrap above
import cs_plan  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_errors import (  # noqa: E402 - same bootstrap
    InputChangedError,
    InputError,
    MissingToolError,
    ProcessError,
    UsageError,
)
from cs_plan import PlanClip  # noqa: E402 - same bootstrap
from cs_types import Clip, Decision, ProbeFacts  # noqa: E402 - same bootstrap

FPS = 30000 / 1001
FRAME = 1.0 / FPS
TAPE_FACTS = ProbeFacts(duration=20.0, fps=FPS, width=720, height=480, has_audio=True)
CLIP = PlanClip(2, 7.5, 12.5, ("short",), "1997-06-14T15:55:41")
STAMP = datetime(1997, 6, 14, 15, 41, 7)
SLUG = "family_tape_1"


class ArgvTests(unittest.TestCase):
    def test_the_argv_is_one_frame_accurate_reencode_into_the_part_file(self) -> None:
        out = Path("clips") / "family_tape_1_clip02.mp4"
        argv = cs_cut.clip_argv(
            "ffmpeg", Path("t.mp4"), CLIP, out, cs_cut.EncodeSettings()
        )
        self.assertEqual(
            argv,
            ["ffmpeg", "-v", "error", "-n", "-ss", "7.500",
             "-format_whitelist", cs_probe.FORMAT_WHITELIST, "-f", "mp4", "-i", "file:t.mp4",
             "-t", "5.000", "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264",
             "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-b:a", "192k", "-movflags", "+faststart",
             "file:" + str(Path("clips") / "family_tape_1_clip02.part.mp4")],
        )  # fmt: skip

    def test_the_encode_settings_reach_the_argv(self) -> None:
        enc = cs_cut.EncodeSettings(crf=23, preset="slow", audio_bitrate="128k")
        argv = cs_cut.clip_argv("ff", Path("t.mp4"), CLIP, Path("o.mp4"), enc)
        self.assertEqual(argv[argv.index("-crf") + 1], "23")
        self.assertEqual(argv[argv.index("-preset") + 1], "slow")
        self.assertEqual(argv[argv.index("-b:a") + 1], "128k")

    def test_times_are_written_to_the_millisecond(self) -> None:
        clip = PlanClip(1, 1.23456, 2.5, (), None)
        argv = cs_cut.clip_argv(
            "ff", Path("t.mp4"), clip, Path("o.mp4"), cs_cut.EncodeSettings()
        )
        self.assertEqual(argv[argv.index("-ss") + 1], "1.235")
        self.assertEqual(argv[argv.index("-t") + 1], "1.265")

    def test_the_clip_name_and_its_part_name(self) -> None:
        self.assertEqual(cs_cut.clip_name(SLUG, 3), "family_tape_1_clip03.mp4")
        self.assertEqual(
            cs_cut.part_path(Path("c") / "a_clip01.mp4"),
            Path("c") / "a_clip01.part.mp4",
        )


class SplitsCsvTests(unittest.TestCase):
    def test_a_cell_a_spreadsheet_would_run_as_a_formula_is_quoted_inert(self) -> None:
        # Defense in depth behind the plan's flag check: no cell may open with a
        # character a spreadsheet reads as the start of a formula.
        for lead in ("=", "+", "-", "@", "\t", "\r"):
            with self.subTest(lead=lead):
                clip = PlanClip(1, 1.5, 7.5, (f"{lead}1+1",), f"{lead}stamp")
                row = cs_cut.splits_csv([(clip, f"{lead}clip.mp4")]).decode("utf-8")
                cells = next(csv.reader(io.StringIO(row.split("\n", 1)[1])))
                self.assertEqual(
                    [cells[1], cells[5], cells[6]],
                    [f"'{lead}clip.mp4", f"'{lead}1+1", f"'{lead}stamp"],
                )

    def test_an_ordinary_cell_is_written_unchanged(self) -> None:
        clip = PlanClip(1, 1.5, 7.5, ("short",), "1997-06-14")
        row = cs_cut.splits_csv([(clip, "clips/a.mp4")]).decode("utf-8")
        self.assertEqual(
            row.split("\n")[1], "1,clips/a.mp4,1.500,7.500,6.000,short,1997-06-14"
        )

    def test_several_flags_share_one_cell(self) -> None:
        clip = PlanClip(1, 1.5, 7.5, ("short", "odd"), None)
        row = cs_cut.splits_csv([(clip, "a.mp4")]).decode("utf-8")
        self.assertEqual(row.split("\n")[1], "1,a.mp4,1.500,7.500,6.000,short;odd,")


class BitrateTests(unittest.TestCase):
    def test_kilobits_are_accepted(self) -> None:
        self.assertEqual(cs_cut.bitrate("192k"), "192k")

    def test_anything_else_is_refused(self) -> None:
        for text in ("", "192", "0k", "192K", "1.5k", "-1k", "k"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cs_cut.bitrate(text)


def _prober_of(duration: float, has_audio: bool) -> cs_cut.Prober:
    """A prober that reports `duration` and `has_audio` for any file."""

    def prober(_path: Path) -> ProbeFacts:
        return ProbeFacts(duration, FPS, 720, 480, has_audio=has_audio)

    return prober


class ConfirmTests(unittest.TestCase):
    def _confirm(
        self, duration: float, *, has_audio: bool = True, src: bool = True
    ) -> None:
        cs_cut.confirm_clip(
            Path("o.part.mp4"), CLIP, FPS, has_audio=src,
            prober=_prober_of(duration, has_audio),
        )  # fmt: skip

    def test_a_clip_within_one_frame_of_its_span_passes(self) -> None:
        self._confirm(5.0 + 0.9 * FRAME)
        self._confirm(5.0 - 0.9 * FRAME)

    def test_a_frame_plus_a_millisecond_of_rounding_passes(self) -> None:
        # Frame quantization plus the millisecond rounding of -ss and -t.
        self._confirm(5.0 + FRAME + 0.001)
        self._confirm(5.0 - FRAME - 0.001)

    def test_a_clip_past_a_frame_and_the_rounding_allowance_raises(self) -> None:
        past = FRAME + 0.0025
        for duration in (5.0 + past, 5.0 - past):
            with self.subTest(duration=duration):
                with self.assertRaisesRegex(ProcessError, "planned 5.000 s"):
                    self._confirm(duration)

    def test_a_silent_clip_of_a_tape_with_sound_raises(self) -> None:
        with self.assertRaisesRegex(ProcessError, "no audio"):
            self._confirm(5.0, has_audio=False)

    def test_a_silent_clip_of_a_silent_tape_passes(self) -> None:
        self._confirm(5.0, has_audio=False, src=False)


class FakeEncoder:
    """Stands in for ffmpeg: writes the part file as a JSON note of what it was asked.

    `short_by` shortens the noted duration, `silent` drops the audio, `fail` raises as a
    failed ffmpeg would after writing part of its output, and `hook` runs first.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], float]] = []
        self.short_by = 0.0
        self.silent = False
        self.fail = False
        self.hook: list[Callable[[Sequence[str]], None]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(argv), timeout))
        for action in self.hook:
            action(argv)
        part = Path(argv[-1].removeprefix("file:"))
        duration = float(argv[argv.index("-t") + 1]) - self.short_by
        note = {"duration": duration, "audio": not self.silent}
        # Exclusive, as ffmpeg -n is: an existing part is never written over.
        with part.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(note, handle)
        if self.fail:
            raise ProcessError("ffmpeg exited 1: disk full")
        return subprocess.CompletedProcess(list(argv), 0, "", "")


class CutCase(unittest.TestCase):
    """An area with one tape under inputs/ and a two-clip plan for it under work/."""

    def setUp(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tape = tmp / "area" / "inputs" / "Family Tape 1.mp4"
        self.tape.parent.mkdir(parents=True)
        self.tape.write_bytes(b"not really a tape, but its bytes identify it")
        self.run_dir = tmp / "area" / "work" / SLUG / "run-01"
        self.run_dir.mkdir(parents=True)
        self.plan_path = self.run_dir / "plan.json"
        self._save_plan(self.tape)
        self.encoder = FakeEncoder()

    def _save_plan(self, tape: Path) -> None:
        """Write a two-clip plan made for `tape` to this case's plan path."""
        clips = (
            Clip(1, 1.5, 7.5, 0.0, 0.0, (), STAMP),
            Clip(2, 7.5, 12.5, 0.1, 0.2, ("short",), None),
        )
        plan = cs_plan.build_plan(
            cs_plan.tape_id(tape, TAPE_FACTS), SLUG, None,
            Decision((), (), clips), {}, "0.1.0",
        )  # fmt: skip
        cs_plan.save_plan(self.plan_path, plan)

    def prober(self, path: Path) -> ProbeFacts:
        """The tape's facts for the tape, and a part file's note for a part file."""
        if path == self.tape:
            return TAPE_FACTS
        note = json.loads(path.read_text(encoding="utf-8"))
        return ProbeFacts(note["duration"], FPS, 720, 480, has_audio=note["audio"])

    def cut(self, enc: cs_cut.EncodeSettings | None = None) -> Path:
        """Cut this case's plan with the fakes."""
        return cs_cut.cut_tape(
            self.tape, self.plan_path, enc or cs_cut.EncodeSettings(),
            runner=self.encoder, prober=self.prober,
        )  # fmt: skip


class CutTapeTests(CutCase):
    def test_each_clip_is_published_under_its_slug_name_in_a_new_clips_folder(
        self,
    ) -> None:
        clips = self.cut()
        self.assertEqual(clips, self.run_dir / "clips")
        self.assertEqual(
            sorted(p.name for p in clips.iterdir()),
            ["family_tape_1_clip01.mp4", "family_tape_1_clip02.mp4"],
        )
        note = json.loads(
            (clips / "family_tape_1_clip02.mp4").read_text(encoding="utf-8")
        )
        self.assertAlmostEqual(note["duration"], 5.0)

    def test_each_encode_starts_at_its_clip_and_gets_a_timeout_for_its_length(
        self,
    ) -> None:
        self.cut()
        [(first, t1), (second, t2)] = self.encoder.calls
        self.assertEqual(first[first.index("-ss") + 1], "1.500")
        self.assertEqual(second[second.index("-ss") + 1], "7.500")
        self.assertEqual(first[first.index("-i") + 1], f"file:{self.tape}")
        self.assertEqual(t1, cs_cut.encode_timeout(6.0))
        self.assertEqual(t2, cs_cut.encode_timeout(5.0))
        self.assertGreater(cs_cut.encode_timeout(6.0), cs_cut.encode_timeout(5.0))

    def test_splits_csv_lists_every_clip(self) -> None:
        self.cut()
        text = (self.run_dir / "splits.csv").read_text(encoding="utf-8")
        self.assertEqual(
            text,
            "index,file,start,end,duration,flags,first_stamp\n"
            "1,clips/family_tape_1_clip01.mp4,1.500,7.500,6.000,,1997-06-14T15:41:07\n"
            "2,clips/family_tape_1_clip02.mp4,7.500,12.500,5.000,short,\n",
        )

    def test_a_second_cut_takes_the_next_free_names_and_leaves_the_first(self) -> None:
        self.cut()
        first_csv = (self.run_dir / "splits.csv").read_bytes()
        again = self.cut()
        self.assertEqual(again, self.run_dir / "clips-2")
        self.assertEqual((self.run_dir / "splits.csv").read_bytes(), first_csv)
        text = (self.run_dir / "splits-2.csv").read_text(encoding="utf-8")
        self.assertIn("clips-2/family_tape_1_clip01.mp4", text)

    def test_an_empty_plan_writes_an_empty_clips_folder_and_a_header(self) -> None:
        plan = cs_plan.load_plan(self.plan_path)
        self.plan_path = self.run_dir / "empty.json"
        cs_plan.save_plan(self.plan_path, dataclasses.replace(plan, clips=()))
        clips = self.cut()
        self.assertEqual(list(clips.iterdir()), [])
        self.assertEqual(
            (self.run_dir / "splits.csv").read_text(encoding="utf-8"),
            "index,file,start,end,duration,flags,first_stamp\n",
        )

    def test_the_encode_settings_reach_every_encode(self) -> None:
        self.cut(cs_cut.EncodeSettings(crf=20))
        for argv, _ in self.encoder.calls:
            self.assertEqual(argv[argv.index("-crf") + 1], "20")

    def test_on_clip_hears_each_clip_in_order(self) -> None:
        heard: list[tuple[int, int]] = []
        cs_cut.cut_tape(
            self.tape,
            self.plan_path,
            cs_cut.EncodeSettings(),
            runner=self.encoder,
            prober=self.prober,
            on_clip=lambda n, total: heard.append((n, total)),
        )
        self.assertEqual(heard, [(1, 2), (2, 2)])


class CutRefusalTests(CutCase):
    def test_a_symlink_plan_is_refused(self) -> None:
        link = self.run_dir / "plan-link.json"
        link.symlink_to(self.plan_path)
        self.plan_path = link
        with self.assertRaisesRegex(InputError, "cannot read plan"):
            self.cut()
        self.assertEqual(self.encoder.calls, [])

    def test_a_plan_for_another_tape_is_refused_before_any_write(self) -> None:
        other = self.tape.with_name("other.mp4")
        other.write_bytes(b"a different tape of a different length")
        self.tape = other
        with self.assertRaisesRegex(InputError, "different tape"):
            self.cut()
        self.assertEqual(self.encoder.calls, [])
        self.assertFalse((self.run_dir / "clips").exists())

    def test_a_plan_inside_an_input_folder_is_refused(self) -> None:
        inside = self.tape.parent / "plan.json"
        inside.write_bytes(self.plan_path.read_bytes())
        self.plan_path = inside
        with self.assertRaisesRegex(UsageError, "inside an input folder"):
            self.cut()
        self.assertFalse((self.tape.parent / "clips").exists())

    def test_a_missing_tape_is_an_input_error(self) -> None:
        self.tape = self.tape.with_name("gone.mp4")
        with self.assertRaisesRegex(InputError, "cannot read"):
            self.cut()

    def test_a_missing_ffmpeg_is_named_before_any_write(self) -> None:
        with (
            mock.patch.dict(os.environ, {"PATH": str(self.run_dir / "nothing")}),
            mock.patch.object(cs_proc, "STANDARD_TOOL_DIRS", ()),
        ):
            with self.assertRaisesRegex(MissingToolError, "ffmpeg"):
                cs_cut.cut_tape(
                    self.tape, self.plan_path, cs_cut.EncodeSettings(),
                    prober=self.prober,
                )  # fmt: skip
        self.assertFalse((self.run_dir / "clips").exists())

    def test_a_short_clip_keeps_its_part_file_and_raises(self) -> None:
        self.encoder.short_by = 2 * FRAME
        with self.assertRaisesRegex(ProcessError, "planned 6.000 s"):
            self.cut()
        clips = self.run_dir / "clips"
        self.assertEqual(
            [p.name for p in clips.iterdir()], ["family_tape_1_clip01.part.mp4"]
        )
        self.assertFalse((self.run_dir / "splits.csv").exists())

    def test_a_silent_clip_keeps_its_part_file_and_raises(self) -> None:
        self.encoder.silent = True
        with self.assertRaisesRegex(ProcessError, "no audio"):
            self.cut()
        self.assertTrue(
            (self.run_dir / "clips" / "family_tape_1_clip01.part.mp4").exists()
        )

    def test_a_failed_encode_leaves_what_it_wrote(self) -> None:
        self.encoder.fail = True
        with self.assertRaisesRegex(ProcessError, "disk full"):
            self.cut()
        self.assertTrue(
            (self.run_dir / "clips" / "family_tape_1_clip01.part.mp4").exists()
        )

    def test_a_clip_name_claimed_mid_encode_is_refused_not_replaced(self) -> None:
        def claim(argv: Sequence[str]) -> None:
            part = Path(argv[-1].removeprefix("file:"))
            final = part.with_name("family_tape_1_clip01.mp4")
            if not final.exists():
                final.write_bytes(b"someone else's file")

        self.encoder.hook.append(claim)
        with self.assertRaisesRegex(UsageError, "never overwritten"):
            self.cut()
        final = self.run_dir / "clips" / "family_tape_1_clip01.mp4"
        self.assertEqual(final.read_bytes(), b"someone else's file")

    def test_a_tape_changed_during_the_cut_raises(self) -> None:
        def touch(_argv: Sequence[str]) -> None:
            with self.tape.open("ab") as handle:
                handle.write(b"!")

        self.encoder.hook.append(touch)
        with self.assertRaises(InputChangedError):
            self.cut()


if __name__ == "__main__":
    unittest.main()
