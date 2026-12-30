"""Tests for the `categorize` command line: its options, its output, and its exit codes.

Every program is a fake on a PATH holding nothing else. The fake ffmpeg writes a black
frame wherever a PNG is asked for, and the fake tesseract reads nothing in it, so no title
is read; the fake whisper-cli writes a transcript naming the language it was given.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

import cv2
import numpy

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import _cli_case  # noqa: E402 - same bootstrap
import camsplit  # noqa: E402 - same bootstrap
import cs_categorize  # noqa: E402 - same bootstrap
import cs_categorize_cli  # noqa: E402 - same bootstrap
import cs_categorize_record  # noqa: E402 - same bootstrap
from cs_categorize_record import ClipRecord  # noqa: E402 - same bootstrap

run_main = _cli_case.run_main
#: The environment variable naming a file the fake ffmpeg appends to, to change an input.
TOUCH_ENV = "CATEGORIZE_TEST_TOUCH"
#: A black 8 by 8 PNG, encoded once here so the fake needs no image library.
BLACK_PNG = cv2.imencode(".png", numpy.zeros((8, 8, 3), numpy.uint8))[1].tobytes()
FFMPEG = f"""import os
import sys
out = sys.argv[-1].removeprefix("file:")
if out.endswith(".png"):
    with open(out, "xb") as handle:
        handle.write({BLACK_PNG!r})
touch = os.environ.get({TOUCH_ENV!r})
if touch:
    with open(touch, "ab") as handle:
        handle.write(b"x")
"""
WHISPER = """import sys
args = sys.argv[1:]
prefix, language = args[args.index("-of") + 1], args[args.index("-l") + 1]
with open(prefix + ".txt", "w", encoding="utf-8") as handle:
    handle.write("hello there, in " + language + "\\n")
"""
DATED = "by_year/1997/1997-06-14_1541_family_clip01.mp4"
UNDATED = "undated/no_date/family_clip02.mp4"


class CategorizeCliTests(fx.CategorizeCase):
    def setUp(self) -> None:
        super().setUp()
        self._fake("ffmpeg", FFMPEG)
        self._fake("whisper-cli", WHISPER)
        self.before = self.prints([self.tape])
        self.run_dir = self.categorized() / "run-01"

    def run_categorize(
        self, *extra: str, dirs: tuple[Path, ...] = ()
    ) -> tuple[int, str, str]:
        argv = ["categorize"]
        for folder in dirs or (self.tape.clips,):
            argv += ["--clips-dir", str(folder)]
        argv += ["--whisper-model", str(self.model), "--vad-model", str(self.vad)]
        return run_main([*argv, *extra])

    def record(self) -> dict[str, Any]:
        doc: dict[str, Any] = json.loads(
            (self.run_dir / "categorize.json").read_text(encoding="utf-8")
        )
        return doc

    def assert_refused(self, *extra: str, dirs: tuple[Path, ...] = ()) -> str:
        """The run exits 2 having written nothing; return what it printed to stderr."""
        listed = self.listing()
        code, _out, err = self.run_categorize(*extra, dirs=dirs)
        self.assertEqual(code, 2, err)
        self.assertEqual(self.listing(), listed)
        self.assert_unchanged(self.before)
        return err

    def test_a_clean_run_prints_each_clip_and_the_total_and_exits_0(self) -> None:
        code, out, err = self.run_categorize()
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertEqual(
            lines[:2],
            [f"OK family_clip01.mp4 -> {DATED}",
             f"OK family_clip02.mp4 -> {UNDATED} (no-stamp)"],
        )  # fmt: skip
        self.assertEqual(lines[2], f"2 clips: 2 passed, 0 failed -> {self.run_dir}")
        text = (self.run_dir / DATED).with_suffix(".txt").read_text(encoding="utf-8")
        self.assertIn("hello there, in en", text)
        self.assertEqual(self.record()["tool_version"], camsplit.__version__)
        self.assert_unchanged(self.before)

    def test_the_language_reaches_whisper(self) -> None:
        code, _out, err = self.run_categorize("--language", "auto")
        self.assertEqual(code, 0, err)
        text = (self.run_dir / DATED).with_suffix(".txt").read_text(encoding="utf-8")
        self.assertIn("hello there, in auto", text)

    def test_reset_years_option_flags_matching_year_and_rejects_bad_value(
        self,
    ) -> None:
        code, out, err = self.run_categorize("--reset-years", "1997, 1986")
        self.assertEqual(code, 0, err)
        self.assertIn(
            "OK family_clip01.mp4 -> undated/untrusted_date/family_clip01.mp4 (reset-clock)",
            out,
        )
        self.assertEqual(self.record()["settings"]["reset_years"], [1986, 1997])
        with self.assertRaises(SystemExit) as caught:
            self.run_categorize("--reset-years", "abc")
        self.assertEqual(caught.exception.code, 2)

    def test_resume_flag_reuses_completed_clips_in_new_run(self) -> None:
        code, _out, err = self.run_categorize()
        self.assertEqual(code, 0, err)
        # Break whisper-cli on the second run; --resume must still pass using run-01.
        self._fake("whisper-cli", "raise SystemExit(3)\n")
        code, out, err = self.run_categorize("--resume")
        self.assertEqual(code, 0, err)
        self.assertIn("2 clips: 2 passed, 0 failed ->", out)
        self.assertIn("run-02", out)

    def test_a_failed_transcript_fails_its_clip_and_exits_1(self) -> None:
        self._fake("whisper-cli", "raise SystemExit(3)\n")
        code, out, _err = self.run_categorize()
        self.assertEqual(code, 1)
        self.assertIn("FAIL family_clip01.mp4: transcript not made: ", out)
        self.assertIn("2 clips: 0 passed, 2 failed", out)
        self.assertTrue((self.run_dir / DATED).with_suffix(".txt").is_file())

    def test_a_clip_no_splits_row_names_fails_and_exits_1(self) -> None:
        (self.tape.clips / "family_clip09.mp4").write_bytes(b"stray")
        code, out, _err = self.run_categorize()
        self.assertEqual(code, 1)
        self.assertIn("FAIL family_clip09.mp4: no splits row names it", out)
        self.assertIn("3 clips: 2 passed, 1 failed", out)

    def stray_lines(self) -> list[str]:
        """The lines a run with family_clip09, which no splits row names, prints."""
        reason = cs_categorize.UNMATCHED_REASON
        return [
            f"OK family_clip01.mp4 -> {DATED}",
            f"OK family_clip02.mp4 -> {UNDATED} (no-stamp)",
            f"FAIL family_clip09.mp4: {reason}",
            f"3 clips: 2 passed, 1 failed -> {self.run_dir}",
        ]

    def test_without_progress_lines_only_the_clip_lines_are_printed(self) -> None:
        (self.tape.clips / "family_clip09.mp4").write_bytes(b"stray")
        _code, out, _err = self.run_categorize()
        self.assertEqual(out, "".join(f"{line}\n" for line in self.stray_lines()))

    def test_progress_lines_count_each_clip_before_its_line(self) -> None:
        (self.tape.clips / "family_clip09.mp4").write_bytes(b"stray")
        code, out, _err = self.run_categorize("--progress-lines")
        self.assertEqual(code, 1)
        lines = self.stray_lines()
        self.assertEqual(
            out.splitlines(),
            ["clips: clip 1 of 3", lines[0], "clips: clip 2 of 3", lines[1],
             "clips: clip 3 of 3", lines[2], lines[3]],
        )  # fmt: skip

    def test_an_input_changed_during_the_run_exits_1(self) -> None:
        with mock.patch.dict(os.environ, {TOUCH_ENV: str(self.tape.signals)}):
            code, _out, err = self.run_categorize()
        self.assertEqual(code, 1)
        self.assertIn("input changed during the run", err)
        self.assertTrue((self.run_dir / "categorize.json").is_file())

    def test_no_transcript_needs_neither_whisper_nor_its_models(self) -> None:
        self._remove_fake("whisper-cli")
        self.model.unlink()
        code, _out, err = self.run_categorize("--no-transcript")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.record()["settings"]["transcript"], "off")

    def test_a_missing_model_skips_the_transcript_and_exits_0(self) -> None:
        self.model.unlink()
        code, _out, err = self.run_categorize()
        self.assertEqual(code, 0, err)
        text = (self.run_dir / DATED).with_suffix(".txt").read_text(encoding="utf-8")
        self.assertIn("Transcript:  not made (no Whisper model: model.bin", text)
        self.assertEqual(self.record()["settings"]["transcript"], "auto")
        self.assertEqual(self.record()["clips"][0]["transcript"]["status"], "skipped")

    def test_transcript_records_the_requirement(self) -> None:
        code, _out, err = self.run_categorize("--transcript")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.record()["settings"]["transcript"], "require")

    def test_transcript_and_no_transcript_together_are_a_usage_error(self) -> None:
        listed = self.listing()
        err = io.StringIO()
        argv = ["categorize", "--clips-dir", str(self.tape.clips)]
        with redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            camsplit.main([*argv, "--transcript", "--no-transcript"])
        self.assertEqual(caught.exception.code, 2)
        # argparse's own wording for two options of one mutually exclusive group, so an
        # option argparse does not know (also exit 2) cannot pass for this refusal.
        self.assertIn(
            "argument --no-transcript: not allowed with argument", err.getvalue()
        )
        self.assertEqual(self.listing(), listed)
        self.assert_unchanged(self.before)

    def test_the_scene_settings_are_recorded(self) -> None:
        code, _out, err = self.run_categorize(
            "--no-scene", "--caption-model", "llava:7b",
            "--ollama-models", str(self.tmp / "o"),
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        settings = self.record()["settings"]
        self.assertEqual(
            (settings["scene"], settings["caption_model"], settings["ollama_models"]),
            ("off", "llava:7b", str(self.tmp / "o")),
        )

    def test_without_ollama_the_scene_is_left_out_and_the_run_exits_0(self) -> None:
        code, _out, err = self.run_categorize()
        self.assertEqual(code, 0, err)
        text = (self.run_dir / DATED).with_suffix(".txt").read_text(encoding="utf-8")
        self.assertIn(
            "Scene:       not made (Ollama is not installed: ollama was not found "
            "on PATH or standard install folders)",
            text,
        )
        self.assertEqual(self.record()["clips"][0]["scene"]["status"], "skipped")

    def test_scene_without_ollama_exits_2_naming_it(self) -> None:
        self.assertIn(
            "ollama was not found on PATH or standard install folders",
            self.assert_refused("--scene"),
        )

    def test_a_hosted_caption_model_exits_2(self) -> None:
        err = self.assert_refused("--caption-model", "gpt-oss:120b-cloud")
        self.assertIn("hosted service", err)

    def test_scene_and_no_scene_together_are_a_usage_error(self) -> None:
        listed = self.listing()
        err = io.StringIO()
        argv = ["categorize", "--clips-dir", str(self.tape.clips)]
        with redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            camsplit.main([*argv, "--scene", "--no-scene"])
        self.assertEqual(caught.exception.code, 2)
        # argparse's own wording for two options of one mutually exclusive group, so an
        # option argparse does not know (also exit 2) cannot pass for this refusal.
        self.assertIn("argument --no-scene: not allowed with argument", err.getvalue())
        self.assertEqual(self.listing(), listed)
        self.assert_unchanged(self.before)

    def test_a_caption_model_name_ollama_could_not_hold_is_a_usage_error(self) -> None:
        argv = ["categorize", "--clips-dir", str(self.tape.clips)]
        for name in ("", "-x", "a b", "a;b", "x" * 201):
            err = io.StringIO()
            with self.subTest(name=name):
                with redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                    camsplit.main([*argv, f"--caption-model={name}"])
                self.assertEqual(caught.exception.code, 2)
                # The option's own refusal, not argparse's for an option it lacks.
                self.assertIn("is not a model name", err.getvalue())

    def test_model_name_accepts_tags_namespaces_and_dots(self) -> None:
        for name in ("qwen2.5vl:3b", "llava", "library/llava:7b-v1.6", "x" * 200):
            with self.subTest(name=name):
                self.assertEqual(cs_categorize_cli.model_name(name), name)

    def test_link_makes_hard_links(self) -> None:
        code, _out, err = self.run_categorize("--link")
        self.assertEqual(code, 0, err)
        self.assertTrue(
            os.path.samefile(
                self.run_dir / DATED, self.tape.clips / "family_clip01.mp4"
            )
        )

    def test_an_explicit_work_folder_and_inputs_are_used(self) -> None:
        moved = self.tmp.resolve() / "elsewhere"
        shutil.copytree(self.tape.run, moved)
        work = self.tmp.resolve() / "out"
        code, _out, err = self.run_categorize(
            "--work", str(work), "--plan", str(moved / "plan.json"),
            "--splits", str(moved / "splits.csv"), dirs=(moved / "clips",),
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        self.assertTrue((work / "categorized" / "run-01" / "categorize.json").is_file())

    def test_each_missing_program_exits_2_naming_it(self) -> None:
        for tool in fx.TOOLS:
            path = fx.fake_tool_path(self.bin, tool)
            body = path.read_bytes()
            path.unlink()
            self.assertIn(tool, self.assert_refused("--transcript"))
            path.write_bytes(body)
            path.chmod(0o755)

    def test_a_missing_model_exits_2_under_transcript_naming_its_option(self) -> None:
        self.model.unlink()
        self.assertIn("Whisper model", self.assert_refused("--transcript"))

    def test_refusals_exit_2_before_any_write(self) -> None:
        beach = self.add_tape("beach", fx.READINGS)
        self.before = self.prints([self.tape, beach])
        cleaned = self.tape.run / "cleaned"
        shutil.copytree(self.tape.clips, cleaned)
        outside = self.tmp.resolve() / "elsewhere"
        shutil.copytree(self.tape.run, outside)
        bare = self.work / "bare"
        shutil.copytree(self.tape.run, bare)
        (bare / "splits.csv").unlink()
        cases: list[tuple[tuple[str, ...], tuple[Path, ...], str]] = [
            (("--plan", str(self.tape.plan)), (self.tape.clips, beach.clips), "--plan"),
            (("--splits", str(self.tape.splits)), (self.tape.clips, beach.clips),
             "--splits"),
            ((), (self.tape.clips, cleaned), "same tape"),
            ((), (outside / "clips",), "--work"),
            (("--min-confidence", "0"), (), "--min-confidence"),
            (("--min-confidence", "1.5"), (), "--min-confidence"),
            (("--work", str(self.tape.clips)), (), "inside an input folder"),
            ((), (self.tmp / "nowhere",), "no clips folder"),
            ((), (bare / "clips",), "no splits file beside the plan"),
        ]  # fmt: skip
        for extra, dirs, said in cases:
            with self.subTest(extra=extra, said=said):
                self.assertIn(said, self.assert_refused(*extra, dirs=dirs))

    def test_bad_option_values_are_usage_errors(self) -> None:
        for argv in (
            ["categorize"],
            [
                "categorize",
                "--clips-dir",
                str(self.tape.clips),
                "--min-confidence",
                "x",
            ],
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as caught:
                run_main(argv)
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.categorized().exists())

    def test_a_bad_language_is_a_usage_error_writing_nothing(self) -> None:
        listed = self.listing()
        for bad in ("EN", "e", "engl", "en-us", "é", "", " en"):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit) as caught:
                    self.run_categorize("--language", bad)
                self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.listing(), listed)
        self.assert_unchanged(self.before)

    def test_a_language_is_auto_or_two_or_three_lowercase_letters(self) -> None:
        for good in ("auto", "en", "haw"):
            with self.subTest(good=good):
                self.assertEqual(cs_categorize_cli.language_code(good), good)

    def test_control_characters_in_a_clip_line_are_escaped(self) -> None:
        source = Path("clips") / "a\x1bb\u202e.mp4"
        record = ClipRecord(
            source, None, None, None, (), None, None, "bad\x1b[2J\x7f\x9b\u202eend"
        )
        self.assertEqual(
            cs_categorize_cli.clip_line(record),
            "FAIL a\\x1bb\\u202e.mp4: bad\\x1b[2J\\x7f\\x9b\\u202eend",
        )

    def test_a_line_separator_or_surrogate_in_a_clip_line_is_escaped(self) -> None:
        # cs_names.printable's set: a terminal or a line reader would break the line at
        # U+2028 or U+2029, and a lone surrogate cannot be printed at all.
        source = Path("clips") / "a\u2028b\udc80.mp4"
        dest = PurePosixPath("undated") / "c\u2029d.mp4"
        failed = ClipRecord(source, None, None, None, (), None, None, "x\u2028y")
        passed = dataclasses.replace(failed, destination=dest, reason=None)
        self.assertEqual(
            cs_categorize_cli.clip_line(failed), "FAIL a\\u2028b\\udc80.mp4: x\\u2028y"
        )
        self.assertEqual(
            cs_categorize_cli.clip_line(passed),
            "OK a\\u2028b\\udc80.mp4 -> undated/c\\u2029d.mp4",
        )

    def test_use_latest_signals_picks_newer_sibling_and_records_path(self) -> None:
        # Place run-02/signals.json beside run-01 with readings for clip02 as well.
        import cs_signals
        from cs_types import Signals

        saved = cs_signals.load_signals(self.tape.signals)
        updated = Signals(
            duration=saved.signals.duration,
            step=saved.signals.step,
            junk=(),
            cuts=(),
            clock=(
                *fx.READINGS,
                *fx.dated(date(1998, 7, 4), 12, 0, 12.0, 13.0, 14.0),
            ),
        )
        run2 = self.tape.run.parent / "run-02"
        run2.mkdir()
        sig2 = run2 / "signals.json"
        sig2.write_text(
            cs_signals.signals_to_text(dataclasses.replace(saved, signals=updated)),
            encoding="utf-8",
            newline="\n",
        )
        code, out, err = self.run_categorize("--use-latest-signals")
        self.assertEqual(code, 0, err)
        self.assertIn("by_year/1998/1998-07-04_1200_family_clip02.mp4", out)
        self.assertEqual(self.record()["inputs"][0]["signals"], str(sig2))

    def test_help_shows_each_default_and_the_prerequisites(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["categorize", "--help"])
        text = " ".join(out.getvalue().split())
        for expected in (
            "(default: 0.8)", "(default: en)", "(default: auto)", "--clips-dir DIR",
            "--use-latest-signals", "tesseract", "whisper-cli",
            str(cs_categorize_record.default_model()),
            str(cs_categorize_record.default_vad_model()),
            "qwen2.5vl:3b", "--no-scene", "Ollama",
        ):  # fmt: skip
            self.assertIn(expected, text)
