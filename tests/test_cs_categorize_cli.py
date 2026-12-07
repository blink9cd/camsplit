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
from contextlib import redirect_stdout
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
UNDATED = "undated/family_clip02.mp4"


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
        self.assertFalse(self.record()["settings"]["transcript"])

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
            self.assertIn(tool, self.assert_refused())
            path.write_bytes(body)
            path.chmod(0o755)

    def test_a_missing_model_exits_2_naming_its_option(self) -> None:
        self.model.unlink()
        self.assertIn("--whisper-model", self.assert_refused())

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

    def test_help_shows_each_default_and_the_prerequisites(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            camsplit.main(["categorize", "--help"])
        text = " ".join(out.getvalue().split())
        for expected in (
            "(default: 0.8)", "(default: en)", "--clips-dir DIR", "tesseract",
            "whisper-cli", str(cs_categorize_record.default_model()),
            str(cs_categorize_record.default_vad_model()),
        ):  # fmt: skip
            self.assertIn(expected, text)
