"""Tests for camsplit.py's argument parsing and exit-code mapping."""

from __future__ import annotations

import argparse
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import fields, replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_analyze  # noqa: E402 - same bootstrap
import cs_area  # noqa: E402 - same bootstrap
import cs_commands  # noqa: E402 - same bootstrap
import cs_plan  # noqa: E402 - same bootstrap
import cs_replan  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap
import cs_signals  # noqa: E402 - same bootstrap
import cs_synth  # noqa: E402 - same bootstrap
import cs_synth_write  # noqa: E402 - same bootstrap
from cs_decide import DecideConfig  # noqa: E402 - same bootstrap
from cs_errors import InputError  # noqa: E402 - same bootstrap
from cs_junk import JunkConfig  # noqa: E402 - same bootstrap


class CliTests(unittest.TestCase):
    def test_version(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            camsplit.main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn(camsplit.__version__, out.getvalue())

    def test_no_command_is_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main([])
        self.assertEqual(caught.exception.code, 2)

    def test_camsplit_error_maps_to_its_exit_code(self) -> None:
        def boom(_args: argparse.Namespace) -> int:
            raise InputError("bad input")

        err = io.StringIO()
        with redirect_stderr(err):
            code = cs_commands.dispatch(argparse.Namespace(handler=boom))
        self.assertEqual(code, 2)
        self.assertIn("bad input", err.getvalue())

    def test_main_runs_the_chosen_commands_handler(self) -> None:
        # A stand-in parser supplies a command whose handler only returns a code.
        def stub_parser() -> argparse.ArgumentParser:
            parser = argparse.ArgumentParser()
            commands = parser.add_subparsers(dest="command", required=True)
            commands.add_parser("noop").set_defaults(handler=lambda _args: 7)
            return parser

        with mock.patch.object(camsplit, "build_parser", stub_parser):
            self.assertEqual(camsplit.main(["noop"]), 7)


class HelpFormatterTests(unittest.TestCase):
    def test_defaults_shown_for_optional_but_not_required_options(self) -> None:
        parser = argparse.ArgumentParser(formatter_class=camsplit.HelpFormatter)
        parser.add_argument("--need", required=True, help="a required value")
        parser.add_argument("--step", type=float, default=0.5, help="sample spacing")
        # Python 3.13 stopped stamping a required option's default, so the stock method is
        # replaced by the older behavior; without the subclass this test then fails.
        with mock.patch.object(
            argparse.ArgumentDefaultsHelpFormatter, "_get_help_string", _old_help_string
        ):
            text = parser.format_help()
        self.assertIn("(default: 0.5)", text)
        self.assertNotIn("(default: None)", text)


class HelpWordingTests(unittest.TestCase):
    """The printed help names its programs as a list with a serial comma."""

    def help_of(self, *command: str) -> str:
        """The --help text of `command` (the top level when empty), on one line."""
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main([*command, "--help"])
        return " ".join(out.getvalue().split())

    def test_the_programs_are_listed_with_a_serial_comma(self) -> None:
        for command in ((), ("analyze",), ("split",)):
            with self.subTest(command=command):
                self.assertIn("ffprobe, and tesseract on PATH", self.help_of(*command))

    def test_evaluate_names_its_two_references_with_a_serial_comma(self) -> None:
        self.assertIn("Give --hand-dir, --truth, or both.", self.help_of("evaluate"))

    def test_black_y_max_is_the_highest_mean_luma_a_black_field_has(self) -> None:
        self.assertIn(
            "the highest mean luma a black field has", self.help_of("analyze")
        )


def _old_help_string(
    _self: argparse.HelpFormatter, action: argparse.Action
) -> str | None:
    """A stand-in for argparse before 3.13: every option's default is appended."""
    if action.default is argparse.SUPPRESS:
        return action.help
    return f"{action.help} (default: %(default)s)"


TOOLS = _cli_case.TOOLS
# The live run must land every clip edge within this of the truth.
# Includes the 0.1 s gap-edge guard added to keep sub-step snow/fade bleed out of clips.
LIVE_EDGE_TOLERANCE_S = 0.35
_run = _cli_case.run_main
AnalyzeCliCase = _cli_case.AnalyzeCliCase


class AnalyzeCliTests(AnalyzeCliCase):
    def test_every_input_is_analyzed_and_reported_ok(self) -> None:
        code, out, _ = _run(["analyze", "--input", str(self.a), "--input", str(self.b)])
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in self.calls], [self.a, self.b])
        run_a = self.work / "a" / "run-01"
        self.assertIn(f"OK {self.a} -> {run_a} (2 clips)", out)
        self.assertIn(f"OK {self.b} -> {self.work / 'b' / 'run-01'} (2 clips)", out)

    def test_one_failing_tape_is_reported_and_the_other_still_runs(self) -> None:
        self.failing.add(self.a)
        code, out, _ = _run(["analyze", "--input", str(self.a), "--input", str(self.b)])
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL {self.a}: no video stream", out)
        self.assertIn(f"OK {self.b} ->", out)

    def test_the_work_root_defaults_to_the_areas_work_folder(self) -> None:
        _run(["analyze", "--input", str(self.a)])
        self.assertEqual(self.calls[0][1], self.work)

    def test_an_explicit_work_folder_is_used(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        _run(["analyze", "--input", str(self.a), "--work", str(elsewhere)])
        self.assertEqual(self.calls[0][1], elsewhere.resolve())

    def test_a_work_folder_inside_an_input_folder_exits_2_untouched(self) -> None:
        inside = self.a.parent / "out"
        code, _, err = _run(
            ["analyze", "--input", str(self.a), "--input", str(self.b),
             "--work", str(inside)]
        )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])
        self.assertFalse(inside.exists())

    def test_a_tape_outside_any_area_without_work_exits_2_untouched(self) -> None:
        loose = self.tmp / "loose.mp4"
        loose.write_bytes(b"tape")
        code, _, err = _run(["analyze", "--input", str(self.a), "--input", str(loose)])
        self.assertEqual(code, 2)
        self.assertIn("pass --work", err)
        self.assertEqual(self.calls, [])

    def test_a_missing_ffmpeg_exits_2_naming_it(self) -> None:
        self._remove_fake("ffmpeg")
        code, _, err = _run(["analyze", "--input", str(self.a)])
        self.assertEqual(code, 2)
        self.assertIn("ffmpeg", err)
        self.assertEqual(self.calls, [])

    def test_the_options_become_the_settings(self) -> None:
        _run(
            ["analyze", "--input", str(self.a), "--min-gap", "0.7",
             "--min-clip", "1.5", "--black-y-max", "30", "--cut-detector",
             "scenedetect", "--cut-threshold", "2.5", "--cut-pair-threshold", "7",
             "--motion-residual-max", "0.6", "--misread-digits", "2"]
        )  # fmt: skip
        settings = self.calls[0][2]
        self.assertEqual(settings.decide.misread_digits, 2)
        self.assertEqual(settings.decide.motion_residual_max, 0.6)
        self.assertEqual(settings.decide.min_gap_s, 0.7)
        self.assertEqual(settings.decide.min_clip_s, 1.5)
        self.assertEqual(settings.junk.black_y_max, 30.0)
        self.assertEqual(settings.decide.edge_cap_s, DecideConfig().edge_cap_s)
        self.assertEqual(settings.cut_detector, "scenedetect")
        self.assertEqual(settings.cut_threshold, 2.5)
        self.assertEqual(settings.cut_pair_threshold, 7.0)

    def test_the_default_cut_detector_is_pairs(self) -> None:
        _run(["analyze", "--input", str(self.a)])
        self.assertEqual(self.calls[0][2].cut_detector, "pairs")
        self.assertEqual(self.calls[0][2].cut_pair_threshold, 6.0)

    def test_no_options_give_the_default_settings(self) -> None:
        _run(["analyze", "--input", str(self.a)])
        self.assertEqual(self.calls[0][2], cs_analyze.AnalyzeSettings())

    def test_an_unknown_detector_is_a_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main(["analyze", "--input", str(self.a), "--cut-detector", "x"])
        self.assertEqual(caught.exception.code, 2)

    def test_a_non_positive_cut_threshold_is_a_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main(["analyze", "--input", str(self.a), "--cut-threshold", "0"])
        self.assertEqual(caught.exception.code, 2)

    def test_a_non_positive_cut_pair_threshold_is_a_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main(
                ["analyze", "--input", str(self.a), "--cut-pair-threshold", "-1"]
            )
        self.assertEqual(caught.exception.code, 2)

    def test_input_dir_discovers_tapes_and_defaults_to_sibling_work_without_inputs(
        self,
    ) -> None:
        folder = self.tmp / "family_1998"
        folder.mkdir()
        t1 = folder / "t1.mp4"
        t2 = folder / "sub" / "t2.MOV"
        t2.parent.mkdir()
        t1.write_bytes(b"tape")
        t2.write_bytes(b"tape")

        code, out, _ = _run(["analyze", "--input-dir", str(folder)])
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in self.calls], [t1])
        expected_work = (self.tmp / "family_1998-work").resolve()
        self.assertEqual(self.calls[0][1], expected_work)
        self.assertIn(f"OK {t1} -> {expected_work / 't1' / 'run-01'}", out)

    def test_input_dir_recursive_uses_subfolder_slugs_without_collision(self) -> None:
        folder = self.tmp / "tree"
        t1 = folder / "box1" / "tape1.mp4"
        t2 = folder / "box2" / "tape1.mp4"
        t1.parent.mkdir(parents=True)
        t2.parent.mkdir(parents=True)
        t1.write_bytes(b"tape")
        t2.write_bytes(b"tape")

        code, out, _ = _run(["analyze", "--input-dir", str(folder), "--recursive"])
        self.assertEqual(code, 0)
        expected_work = (self.tmp / "tree-work").resolve()
        self.assertIn(f"{expected_work / 'box1_tape1' / 'run-01'}", out)
        self.assertIn(f"{expected_work / 'box2_tape1' / 'run-01'}", out)

    def test_input_dir_with_no_tapes_exits_2_naming_folder(self) -> None:
        empty = self.tmp / "empty_box"
        empty.mkdir()
        code, _, err = _run(["analyze", "--input-dir", str(empty)])
        self.assertEqual(code, 2)
        self.assertIn("empty_box", err)
        self.assertEqual(self.calls, [])

    def test_work_inside_input_dir_exits_2_untouched(self) -> None:
        folder = self.tmp / "box"
        (folder / "sub").mkdir(parents=True)
        (folder / "sub" / "t1.mp4").write_bytes(b"tape")
        inside = folder / "out_work"
        code, _, err = _run(
            [
                "analyze",
                "--input-dir",
                str(folder),
                "--recursive",
                "--work",
                str(inside),
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("inside an input folder", err)
        self.assertEqual(self.calls, [])

    def test_missing_both_input_and_input_dir_is_usage_error(self) -> None:
        for cmd in ("analyze", "split"):
            with (
                self.subTest(cmd=cmd),
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                camsplit.main([cmd])
            self.assertEqual(caught.exception.code, 2)

    def test_recursive_without_input_dir_is_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main(["analyze", "--input", str(self.a), "--recursive"])
        self.assertEqual(caught.exception.code, 2)


class AnalyzeHelpTests(unittest.TestCase):
    def test_every_config_field_has_an_option_with_its_default(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["analyze", "--help"])
        text = " ".join(out.getvalue().split())
        for config in (DecideConfig(), JunkConfig()):
            for field in fields(config):
                # The naming rule: the field's name without its _s, dashed.
                option = "--" + field.name.removesuffix("_s").replace("_", "-")
                default = getattr(config, field.name)
                self.assertIn(f"{option} ", text)
                self.assertIn(f"(default: {default})", text)
        for named in ("--input", "--work", "--cut-detector", "--cut-pair-threshold"):
            self.assertIn(named, text)


@unittest.skipIf(
    any(shutil.which(tool) is None for tool in TOOLS),
    "ffmpeg, ffprobe and tesseract are needed for a live analyze",
)
class AnalyzeLiveTests(unittest.TestCase):
    # One synthetic tape, analyzed once, serves every assertion.
    plan: cs_plan.Plan
    # The plan replan decides from the run's signals.json, and how many frames it scored.
    replanned: cs_plan.Plan
    frame_count: int
    truth: dict[str, object]
    code: int
    unchanged: bool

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
                cls.code = camsplit.main(["analyze", "--input", str(tape)])
            run = Path(tmp) / "area" / "work" / "demo" / "run-01"
            cls.plan = cs_plan.load_plan(run / "plan.json")
            cls.unchanged = cs_area.fingerprint(tape) == before
            signals = run / "signals.json"
            frames = cs_signals.load_signals(signals).signals.frames
            cls.frame_count = 0 if frames is None else len(frames.scores)
            work = str(run.parent.parent)
            with redirect_stdout(io.StringIO()):
                camsplit.main(["replan", "--signals", str(signals), "--work", work])
            cls.replanned = cs_plan.load_plan(run.parent / "run-02" / "plan.json")
        cls.truth = cs_synth.truth_of(cs_synth.DEFAULT_RECIPE)

    def test_the_run_succeeds_and_leaves_the_tape_unchanged(self) -> None:
        self.assertEqual(self.code, 0)
        self.assertTrue(self.unchanged)

    def test_four_clips_each_within_tolerance_of_the_truth(self) -> None:
        clips = self.truth["clips"]
        assert isinstance(clips, list)
        self.assertEqual(len(self.plan.clips), len(clips))
        for got, want in zip(self.plan.clips, clips, strict=True):
            self.assertAlmostEqual(
                got.start, want["start"], delta=LIVE_EDGE_TOLERANCE_S
            )
            self.assertAlmostEqual(got.end, want["end"], delta=LIVE_EDGE_TOLERANCE_S)

    def test_the_boundary_kinds_match_the_truth_in_order(self) -> None:
        boundaries = self.truth["boundaries"]
        assert isinstance(boundaries, list)
        self.assertEqual(
            [b.kind for b in self.plan.boundaries], [b["kind"] for b in boundaries]
        )
        self.assertEqual(
            [b.kind for b in self.plan.boundaries], ["cut+clock", "gap", "cut+clock"]
        )

    def test_the_continuous_cut_is_rejected(self) -> None:
        rejected = self.truth["rejected"]
        assert isinstance(rejected, list)
        [want] = rejected
        self.assertTrue(
            any(
                abs(r.t - want["at"]) <= LIVE_EDGE_TOLERANCE_S
                for r in self.plan.rejected
            ),
            f"no rejection near {want['at']}: {self.plan.rejected}",
        )

    def test_the_last_clip_is_flagged_short(self) -> None:
        self.assertIn("short", self.plan.clips[3].flags)

    def test_replan_from_the_saved_signals_gives_the_same_plan(self) -> None:
        settings = dict(self.replanned.settings)
        self.assertIn(cs_replan.REPLANNED_FROM, settings)
        del settings[cs_replan.REPLANNED_FROM]
        self.assertEqual(replace(self.replanned, settings=settings), self.plan)

    def test_the_signals_carry_a_score_for_every_frame(self) -> None:
        # The demo tape is about 30 s at 29.97 frames a second.
        self.assertGreater(self.frame_count, 20 * 29)


if __name__ == "__main__":
    unittest.main()
