"""Tests for the `cut` and `split` commands, the parser's option sets, and a live split."""

from __future__ import annotations

import argparse
import csv
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import fields
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import _fakes  # noqa: E402 - same bootstrap
import camsplit  # noqa: E402 - same bootstrap
import cs_analyze  # noqa: E402 - same bootstrap
import cs_area  # noqa: E402 - same bootstrap
import cs_clean  # noqa: E402 - same bootstrap
import cs_clean_run  # noqa: E402 - same bootstrap
import cs_commands  # noqa: E402 - same bootstrap
import cs_cut  # noqa: E402 - same bootstrap
import cs_frames  # noqa: E402 - same bootstrap
import cs_junk  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_probe  # noqa: E402 - same bootstrap
import cs_progress  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_synth  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import InputError, ProcessError  # noqa: E402 - same bootstrap
from cs_junk import JunkConfig  # noqa: E402 - same bootstrap
from cs_types import ProbeFacts  # noqa: E402 - same bootstrap

run_main = _cli_case.run_main
ENCODE = {f.name for f in fields(cs_cut.EncodeSettings)}
THRESHOLDS = {"decide_" + f.name for f in fields(DecideConfig)} | {
    "junk_" + f.name for f in fields(JunkConfig)
}


def _subparser(name: str) -> argparse.ArgumentParser:
    """The parser build_parser() gives the command `name`."""
    parser = camsplit.build_parser()
    [commands] = [
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    ]
    sub = commands.choices[name]
    assert isinstance(sub, argparse.ArgumentParser)
    return sub


def _dests(name: str) -> set[str]:
    """Every option destination the command `name` defines."""
    return {action.dest for action in _subparser(name)._actions}


#: Analyze's own options: the tapes, folders, recursion, work folder, and cut detector's three.
ANALYZE_OWN = {
    "help",
    "input",
    "input_dir",
    "recursive",
    "resume",
    "keep_clock_scratch",
    "work",
    "cut_detector",
    "cut_threshold",
    "cut_pair_threshold",
}


class ParserShapeTests(unittest.TestCase):
    """A config field added without its option, or an option with no field, fails here."""

    def test_analyze_has_one_option_per_threshold_and_its_own(self) -> None:
        self.assertEqual(_dests("analyze"), THRESHOLDS | ANALYZE_OWN)

    def test_split_has_analyzes_options_the_encode_options_and_progress(self) -> None:
        own = ANALYZE_OWN | {"progress_lines", "no_clean"}
        self.assertEqual(_dests("split"), THRESHOLDS | own | ENCODE)

    def test_cut_has_the_tape_the_plan_and_the_encode_options(self) -> None:
        self.assertEqual(_dests("cut"), {"help", "input", "plan"} | ENCODE)

    def test_evaluate_has_the_tape_its_references_the_plan_and_its_bars(self) -> None:
        own = {"help", "input", "hand_dir", "truth", "plan", "tolerance", "min_recall"}
        self.assertEqual(_dests("evaluate"), own)

    def test_every_encode_option_defaults_to_its_field(self) -> None:
        args = _subparser("cut").parse_args(["--input", "t", "--plan", "p"])
        self.assertEqual(cs_commands.encode_from(args), cs_cut.EncodeSettings())


class CutCliCase(_fakes.FakeToolsCase):
    """A tape under inputs/ and a plan under work/, ffmpeg and ffprobe faked, cut replaced."""

    def setUp(self) -> None:
        super().setUp()
        for tool in ("ffmpeg", "ffprobe"):
            self._fake(tool, "pass\n")
        self.tape = self.tmp / "area" / "inputs" / "a.mp4"
        self.tape.parent.mkdir(parents=True)
        self.tape.write_bytes(b"tape")
        self.plan = self.tmp / "area" / "work" / "a" / "run-01" / "plan.json"
        self.plan.parent.mkdir(parents=True)
        self.plan.write_bytes(b"{}")
        self.calls: list[tuple[Path, Path, cs_cut.EncodeSettings]] = []
        self.error: Exception | None = None
        self.enterContext(mock.patch.object(cs_cut, "cut_tape", self._fake_cut))

    def _fake_cut(self, tape: Path, plan: Path, enc: cs_cut.EncodeSettings) -> Path:
        """Record the call; raise `self.error` if set, else return the clips folder."""
        self.calls.append((tape, plan, enc))
        if self.error is not None:
            raise self.error
        return plan.parent / "clips"

    def cut(self, *extra: str) -> tuple[int, str, str]:
        """Run `cut` on this case's tape and plan, with `extra` options."""
        return run_main(
            ["cut", "--input", str(self.tape), "--plan", str(self.plan), *extra]
        )


class CutCliTests(CutCliCase):
    def test_the_clips_folder_is_printed_and_the_run_exits_0(self) -> None:
        code, out, _ = self.cut()
        self.assertEqual(code, 0)
        self.assertEqual(out, f"{self.plan.parent / 'clips'}\n")
        self.assertEqual(self.calls, [(self.tape, self.plan, cs_cut.EncodeSettings())])

    def test_the_encode_options_become_the_settings(self) -> None:
        self.cut("--crf", "23", "--preset", "slow", "--audio-bitrate", "128k")
        self.assertEqual(
            self.calls[0][2],
            cs_cut.EncodeSettings(crf=23, preset="slow", audio_bitrate="128k"),
        )

    def test_a_plan_inside_an_input_folder_exits_2_untouched(self) -> None:
        self.plan = self.tape.parent / "plan.json"
        code, _, err = self.cut()
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])

    def test_a_missing_ffprobe_exits_2_naming_it(self) -> None:
        self._remove_fake("ffprobe")
        code, _, err = self.cut()
        self.assertEqual(code, 2)
        self.assertIn("ffprobe", err)
        self.assertEqual(self.calls, [])

    def test_a_failed_cut_exits_with_its_errors_code(self) -> None:
        for error, want in ((InputError("different tape"), 2), (ProcessError("x"), 1)):
            with self.subTest(error=error):
                self.error = error
                code, _, err = self.cut()
                self.assertEqual(code, want)
                self.assertIn(str(error), err)

    def test_bad_encode_options_are_usage_errors(self) -> None:
        for extra in (
            ["--crf", "52"], ["--crf", "-1"], ["--preset", "warp"],
            ["--audio-bitrate", "loud"],
        ):  # fmt: skip
            with self.subTest(extra=extra):
                with (
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as caught,
                ):
                    self.cut(*extra)
                self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.calls, [])


class SplitCliTests(_cli_case.AnalyzeCliCase):
    """analyze_tape faked by the base, cut_tape and clean_or_raise faked here."""

    def setUp(self) -> None:
        super().setUp()
        self.cuts: list[tuple[Path, Path, cs_cut.EncodeSettings]] = []
        self.cut_failing: set[Path] = set()
        self.cleans: list[tuple[Path, cs_clean.CleanSettings]] = []
        self.clean_failing: set[Path] = set()
        self.enterContext(mock.patch.object(cs_cut, "cut_tape", self._fake_cut))
        self.enterContext(
            mock.patch.object(cs_clean_run, "clean_or_raise", self._fake_clean)
        )

    def _fake_cut(
        self,
        tape: Path,
        plan: Path,
        enc: cs_cut.EncodeSettings,
        *,
        on_clip: cs_progress.OnClip | None = None,
    ) -> Path:
        """Record the call; fail a chosen tape, else return the clips folder."""
        self.cuts.append((tape, plan, enc))
        if tape in self.cut_failing:
            raise ProcessError("ffmpeg exited 1")
        if on_clip is not None:
            on_clip(1, 2)
            on_clip(2, 2)
        return plan.parent / "clips"

    def _fake_clean(
        self, clips_dir: Path, settings: cs_clean.CleanSettings, *, tool_version: str
    ) -> Path:
        """Record the clean call; fail a chosen run, else return its clean folder."""
        self.cleans.append((clips_dir, settings))
        if clips_dir.parent in self.clean_failing:
            raise ProcessError("clean failed on 1 of 2 clip(s): broken")
        return clips_dir.parent / "clean"

    def split(self, *extra: str) -> tuple[int, str, str]:
        """Run `split` on both tapes with `extra` options."""
        return run_main(
            ["split", "--input", str(self.a), "--input", str(self.b), *extra]
        )

    def test_each_tape_is_analyzed_cut_and_cleaned_by_default(self) -> None:
        code, out, _ = self.split()
        self.assertEqual(code, 0)
        run_a, run_b = (self.work / s / "run-01" for s in ("a", "b"))
        self.assertEqual(
            [(t, p) for t, p, _ in self.cuts],
            [(self.a, run_a / "plan.json"), (self.b, run_b / "plan.json")],
        )
        want_clean = [
            (run_a / "clips", cs_clean.CleanSettings()),
            (run_b / "clips", cs_clean.CleanSettings()),
        ]
        self.assertEqual(self.cleans, want_clean)
        self.assertIn(f"OK {self.a} -> {run_a / 'clean'} (2 clips)", out)
        self.assertIn(f"OK {self.b} -> {run_b / 'clean'} (2 clips)", out)

    def test_no_clean_and_zero_clips_skip_cleaning(self) -> None:
        code, out, _ = self.split("--no-clean")
        self.assertEqual((code, self.cleans), (0, []))
        run_a, run_b = (self.work / s / "run-01" for s in ("a", "b"))
        self.assertIn(f"OK {self.a} -> {run_a / 'clips'} (2 clips)", out)
        self.assertIn(f"OK {self.b} -> {run_b / 'clips'} (2 clips)", out)
        with mock.patch.object(cs_commands, "_clip_count", return_value=0):
            code0, out0, _ = self.split()
        self.assertEqual((code0, self.cleans), (0, []))
        self.assertIn("(0 clips)", out0)

    def test_a_tape_failing_its_clean_is_reported_and_the_next_still_runs(self) -> None:
        self.clean_failing.add(self.work / "a" / "run-01")
        code, out, _ = self.split()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL {self.a}: clean failed on 1 of 2", out)
        self.assertIn(f"OK {self.b} ->", out)

    def test_without_progress_lines_only_the_tape_lines_are_printed(self) -> None:
        _, out, _ = self.split()
        run_a, run_b = (self.work / s / "run-01" for s in ("a", "b"))
        self.assertEqual(
            out,
            f"OK {self.a} -> {run_a / 'clean'} (2 clips)\n"
            f"OK {self.b} -> {run_b / 'clean'} (2 clips)\n",
        )

    def test_progress_lines_count_eight_steps_before_each_tapes_line(self) -> None:
        code, out, _ = self.split("--progress-lines")
        self.assertEqual(code, 0)
        steps = [f"tape: step {n} of 8" for n in range(1, 9)]
        cuts = ["cut: clip 1 of 2", "cut: clip 2 of 2"]
        run_a, run_b = (self.work / s / "run-01" for s in ("a", "b"))
        self.assertEqual(
            out.splitlines(),
            [*steps, *cuts, f"OK {self.a} -> {run_a / 'clean'} (2 clips)",
             *steps, *cuts, f"OK {self.b} -> {run_b / 'clean'} (2 clips)"],
        )  # fmt: skip

    def test_analyze_announces_nothing(self) -> None:
        code, out, _ = run_main(["analyze", "--input", str(self.a)])
        self.assertEqual(code, 0)
        self.assertEqual(self.announces, [cs_progress.silent])
        self.assertEqual(
            out, f"OK {self.a} -> {self.work / 'a' / 'run-01'} (2 clips)\n"
        )

    def test_a_tape_failing_analysis_is_not_cut_and_the_next_still_runs(self) -> None:
        self.failing.add(self.a)
        code, out, _ = self.split()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL {self.a}: no video stream", out)
        self.assertEqual([t for t, _, _ in self.cuts], [self.b])
        self.assertIn(f"OK {self.b} ->", out)

    def test_a_tape_failing_its_cut_is_reported_and_the_next_still_runs(self) -> None:
        self.cut_failing.add(self.a)
        code, out, _ = self.split()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL {self.a}: ffmpeg exited 1", out)
        self.assertIn(f"OK {self.b} ->", out)

    def test_the_options_become_the_analyze_and_encode_settings(self) -> None:
        self.split("--min-gap", "0.7", "--hiss-rms-db-min", "-50", "--crf", "20")
        self.assertEqual(self.calls[0][2].decide.min_gap_s, 0.7)
        self.assertEqual(self.calls[0][2].junk.hiss_rms_db_min, -50.0)
        self.assertEqual(self.cuts[0][2], cs_cut.EncodeSettings(crf=20))

    def test_a_work_folder_inside_an_input_folder_exits_2_untouched(self) -> None:
        code, _, err = self.split("--work", str(self.a.parent / "out"))
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual((self.calls, self.cuts), ([], []))

    def test_a_work_path_that_is_a_file_exits_2_untouched(self) -> None:
        not_a_folder = self.tmp / "work_file"
        not_a_folder.write_bytes(b"x")
        code, _, err = self.split("--work", str(not_a_folder))
        self.assertEqual(code, 2)
        self.assertIn("work_file", err)
        self.assertIn("not a folder", err)
        self.assertEqual((self.calls, self.cuts), ([], []))

    def test_a_missing_tesseract_exits_2_before_any_tape(self) -> None:
        self._remove_fake("tesseract")
        code, _, err = self.split()
        self.assertEqual(code, 2)
        self.assertIn("tesseract", err)
        self.assertEqual(self.calls, [])

    def test_control_and_format_characters_in_tape_or_error_are_escaped(self) -> None:
        # Windows NTFS forbids ASCII control chars (\x1b, \n) in filenames; U+202E is valid.
        name = (
            "bad\u202etape.mp4"
            if sys.platform == "win32"
            else "bad\x1b[31m\u202e\ntape.mp4"
        )
        odd = self.a.parent / name
        odd.write_bytes(b"tape")
        self.failing.add(odd)
        code, out, _ = run_main(["split", "--input", str(odd)])
        self.assertEqual(code, 1)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertNotIn("\u202e", out)
        self.assertIn("\\u202e", out)
        if sys.platform != "win32":
            self.assertNotIn("\x1b", out)
            self.assertIn("\\x1b", out)

    def test_dispatch_escapes_control_and_format_characters_on_stderr(self) -> None:
        args = argparse.Namespace(
            handler=mock.Mock(side_effect=ProcessError("bad \x1b[31m\u202e\nmsg"))
        )
        err = io.StringIO()
        with redirect_stderr(err):
            code = cs_commands.dispatch(args)
        self.assertEqual(code, 1)
        text = err.getvalue()
        self.assertEqual(len(text.splitlines()), 1)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)


class HelpTests(unittest.TestCase):
    def _help(self, command: str) -> str:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main([command, "--help"])
        return " ".join(out.getvalue().split())

    def test_cut_and_split_show_every_encode_default(self) -> None:
        enc = cs_cut.EncodeSettings()
        for command in ("cut", "split"):
            text = self._help(command)
            for option, value in (
                ("--crf", enc.crf), ("--preset", enc.preset),
                ("--audio-bitrate", enc.audio_bitrate),
            ):  # fmt: skip
                with self.subTest(command=command, option=option):
                    self.assertIn(f"{option} ", text)
                    self.assertIn(f"(default: {value})", text)

    def test_a_default_path_is_never_broken_across_lines(self) -> None:
        # A path with no space, longer than the help column, as a Linux data dir is:
        # argparse's wrap would split it at a hyphen, and a copied default would break.
        path = "data-home/.local/share/camsplit/models/ggml-large-v3-turbo.bin"
        parser = argparse.ArgumentParser(
            prog="camsplit",
            formatter_class=lambda prog: cs_commands.HelpFormatter(prog, width=40),
        )
        parser.add_argument("--model", default=path, help="the model file")
        lines = parser.format_help().splitlines()
        self.assertTrue(any(path in line for line in lines), lines)

    def test_a_default_path_holding_a_space_is_never_broken_either(self) -> None:
        # macOS's user data folder sits under "Application Support": a wrap at spaces
        # alone still split the default there.
        path = "data-home/Library/Application Support/camsplit/models/ggml.bin"
        parser = argparse.ArgumentParser(
            prog="camsplit",
            formatter_class=lambda prog: cs_commands.HelpFormatter(prog, width=40),
        )
        parser.add_argument("--model", default=path, help="the model  file")
        lines = parser.format_help().splitlines()
        self.assertTrue(any(path in line for line in lines), lines)
        # The rest of the help is still folded and wrapped as before.
        self.assertTrue(any(line.endswith(" the model file") for line in lines), lines)


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in _cli_case.TOOLS),
    "ffmpeg, ffprobe and tesseract are needed for a live split",
)
class SplitLiveTests(unittest.TestCase):
    # One synthetic tape, split once, serves every assertion.
    code: int
    unchanged: bool
    plan: cs_plan.Plan
    clips: list[Path]
    leftovers: list[str]
    probed: list[ProbeFacts]
    rows: list[dict[str, str]]
    first_of_two: cs_junk.JunkSample
    tape_fps: float
    cleaned_clips: list[Path]

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tape = Path(tmp) / "area" / "inputs" / "demo.mp4"
            tape.parent.mkdir(parents=True)
            cs_synth_write.write_tape(
                tape, cs_synth.DEFAULT_RECIPE, width=720, height=480
            )
            before = cs_area.fingerprint(tape)
            with (
                mock.patch.object(cs_scratch, "LIVE_FSTAB", None),
                redirect_stdout(io.StringIO()),
            ):
                cls.code = camsplit.main(["split", "--input", str(tape)])
            run = Path(tmp) / "area" / "work" / "demo" / "run-01"
            cls._read_results(run)
            cls.tape_fps = cs_probe.probe(tape).fps
            cls.unchanged = cs_area.fingerprint(tape) == before

    @classmethod
    def _read_results(cls, run: Path) -> None:
        """Read the plan, the clips, splits.csv, and clip 2's first frame from `run`."""
        cls.plan = cs_plan.load_plan(run / cs_analyze.PLAN_NAME)
        folder = run / "clips"
        cls.clips = sorted(folder.glob("*.mp4"))
        cls.cleaned_clips = sorted((run / "clean").glob("*.mp4"))
        cls.leftovers = sorted(p.name for p in folder.glob("*.part.mp4"))
        cls.probed = [cs_probe.probe(clip) for clip in cls.clips]
        with (run / "splits.csv").open(encoding="utf-8", newline="") as handle:
            cls.rows = list(csv.DictReader(handle))
        cls.first_of_two = _first_frame_class(cls.clips[1])

    def test_the_run_succeeds_and_leaves_the_tape_unchanged(self) -> None:
        self.assertEqual(self.code, 0)
        self.assertTrue(self.unchanged)

    def test_four_clips_are_published_and_no_part_file_is_left(self) -> None:
        want = [f"demo_clip0{i}.mp4" for i in range(1, 5)]
        self.assertEqual([c.name for c in self.clips], want)
        self.assertEqual([c.name for c in self.cleaned_clips], want)
        self.assertEqual(self.leftovers, [])
        self.assertEqual(
            [r["file"] for r in self.rows], [f"clips/{c.name}" for c in self.clips]
        )

    def test_each_clip_lasts_its_planned_span_to_a_frame_and_has_audio(self) -> None:
        for clip, facts in zip(self.plan.clips, self.probed, strict=True):
            with self.subTest(clip=clip.index):
                self.assertAlmostEqual(
                    facts.duration, clip.end - clip.start, delta=1.0 / self.tape_fps
                )
                self.assertTrue(facts.has_audio)

    def test_clip_two_opens_on_picture_not_junk(self) -> None:
        self.assertIsNone(self.first_of_two.kind)


def _first_frame_class(clip: Path) -> cs_junk.JunkSample:
    """The junk class of `clip`'s first sampled frame, read from its own features."""
    # Read whole, not stopped after one: a clip is seconds long, and a finished stream
    # leaves no ffmpeg to reap.
    first = list(cs_frames.stream_features(clip, cs_probe.probe(clip).duration))[0]
    return cs_junk.classify(first, None, JunkConfig())


if __name__ == "__main__":
    unittest.main()
