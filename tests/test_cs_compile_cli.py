"""Tests for cs_compile_cli: argument parsing, defaults, and exit codes."""

from __future__ import annotations

import argparse
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile_cli  # noqa: E402 - import follows the sys.path bootstrap above
from cs_compile import (  # noqa: E402 - same bootstrap
    CompileOutcome,
    CompileSettings,
    CompileUnitResult,
    SkippedClip,
)


def _parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="camsplit")
    sub = root.add_subparsers(dest="command", required=True)
    cs_compile_cli.register(sub, tool_version="0.6.0")
    return root


class CompileCliTests(unittest.TestCase):
    def test_defaults_and_options_parse_cleanly(self) -> None:
        args = _parser().parse_args(["compile", "--categorized-dir", "cat"])
        settings = cs_compile_cli.settings_from(args)
        self.assertEqual(settings.groups, ("day", "year"))
        self.assertEqual(settings.overlay, "date-card")
        self.assertTrue(settings.chapters)
        self.assertEqual(settings.normalize, "auto")
        self.assertEqual(settings.crf, 18)
        self.assertEqual(settings.preset, "medium")
        self.assertEqual(settings.audio_bitrate, "192k")

    def test_all_options_override_defaults(self) -> None:
        args = _parser().parse_args(
            [
                "compile",
                "--categorized-dir",
                "cat",
                "--group",
                "all",
                "--year",
                "1994",
                "--month",
                "1994-12",
                "--day",
                "1994-12-25",
                "--out-dir",
                "out",
                "--overlay",
                "corner-date",
                "--no-chapters",
                "--normalize",
                "reencode",
                "--crf",
                "20",
                "--preset",
                "fast",
                "--audio-bitrate",
                "128k",
            ]
        )
        settings = cs_compile_cli.settings_from(args)
        self.assertEqual(settings.groups, ("day", "month", "year"))
        self.assertEqual(settings.years, ("1994",))
        self.assertEqual(settings.months, ("1994-12",))
        self.assertEqual(settings.days, ("1994-12-25",))
        self.assertEqual(settings.overlay, "corner-date")
        self.assertFalse(settings.chapters)
        self.assertEqual(settings.normalize, "reencode")
        self.assertEqual(settings.crf, 20)
        self.assertEqual(settings.preset, "fast")
        self.assertEqual(settings.audio_bitrate, "128k")
        self.assertEqual(args.out_dir, Path("out"))

    def test_run_compile_returns_zero_when_all_pass_and_one_on_failure(self) -> None:
        args = _parser().parse_args(["compile", "--categorized-dir", "cat"])
        ok_outcome = CompileOutcome(
            out_dir=Path("cat/compilations"),
            record_path=Path("cat/compilations/compile.json"),
            units=(
                CompileUnitResult(
                    kind="day",
                    key="1994-12-25",
                    output=Path("cat/compilations/by_day/1994-12-25.mp4"),
                    ok=True,
                    reason=None,
                    mode_used="reencode",
                    duration_s=6.0,
                    clips=("c1.mp4",),
                    chapters=(),
                ),
            ),
            skipped=(SkippedClip("u1.mp4", "undated"),),
        )

        def fake_ok(
            *_a: object, report: object = None, **_kw: object
        ) -> CompileOutcome:
            if callable(report):
                for unit in ok_outcome.units:
                    report(unit)
            return ok_outcome

        buf = io.StringIO()
        with (
            mock.patch.object(
                cs_compile_cli.cs_proc, "require_tool", return_value="tool"
            ),
            mock.patch.object(
                cs_compile_cli.cs_compile, "compile_categorized", side_effect=fake_ok
            ),
            redirect_stdout(buf),
        ):
            code = cs_compile_cli.run_compile(args, tool_version="0.6.0")
        self.assertEqual(code, 0)
        self.assertIn("OK day 1994-12-25", buf.getvalue())
        self.assertIn("SKIP u1.mp4: undated", buf.getvalue())

        fail_outcome = CompileOutcome(
            out_dir=Path("cat/compilations"),
            record_path=Path("cat/compilations/compile.json"),
            units=(
                CompileUnitResult(
                    kind="day",
                    key="1994-12-25",
                    output=Path("cat/compilations/by_day/1994-12-25.mp4"),
                    ok=False,
                    reason="encode failed",
                    mode_used="reencode",
                    duration_s=None,
                    clips=("c1.mp4",),
                    chapters=(),
                ),
            ),
            skipped=(),
        )

        def fake_fail(
            *_a: object, report: object = None, **_kw: object
        ) -> CompileOutcome:
            if callable(report):
                for unit in fail_outcome.units:
                    report(unit)
            return fail_outcome

        buf2 = io.StringIO()
        with (
            mock.patch.object(
                cs_compile_cli.cs_proc, "require_tool", return_value="tool"
            ),
            mock.patch.object(
                cs_compile_cli.cs_compile,
                "compile_categorized",
                side_effect=fake_fail,
            ),
            redirect_stdout(buf2),
        ):
            code2 = cs_compile_cli.run_compile(args, tool_version="0.6.0")
        self.assertEqual(code2, 1)
        self.assertIn("FAIL day 1994-12-25: encode failed", buf2.getvalue())
        self.assertIsNotNone(CompileSettings)


if __name__ == "__main__":
    unittest.main()
