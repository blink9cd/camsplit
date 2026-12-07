"""Tests for cs_keep_cli: argument parsing, stdout summary, and exit codes."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_ROOT / "src"), str(_ROOT), str(_ROOT / "tests")]

import _cli_case  # noqa: E402 - import follows the sys.path bootstrap above
import camsplit  # noqa: E402 - same bootstrap
import cs_scratch  # noqa: E402 - same bootstrap


class KeepCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.tmp / "camsplit-demo"
        self.dest = self.tmp / "keepers"
        self.clip = self.work / "demo" / "run-01" / "clips" / "demo_clip01.mp4"
        self.clip.parent.mkdir(parents=True)
        self.clip.write_bytes(b"clip-bytes")

    def test_keep_copies_and_retires_by_default(self) -> None:
        code, out, err = _cli_case.run_main(
            [
                "keep",
                "--work",
                str(self.work),
                "--from",
                "demo/run-01/clips/demo_clip01.mp4",
                "--dest",
                str(self.dest),
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("OK demo/run-01/clips/demo_clip01.mp4", out)
        self.assertIn(f"-> {self.dest}", out)
        self.assertIn("retired", out)
        self.assertTrue((self.work / cs_scratch.DONE_MARKER).is_file())
        self.assertEqual(
            (self.dest / "demo/run-01/clips/demo_clip01.mp4").read_bytes(),
            b"clip-bytes",
        )

    def test_no_retire_flag_skips_done_marker(self) -> None:
        code, out, _ = _cli_case.run_main(
            [
                "keep",
                "--work",
                str(self.work),
                "--from",
                str(self.clip),
                "--dest",
                str(self.dest),
                "--no-retire",
            ]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("retired", out)
        self.assertFalse((self.work / cs_scratch.DONE_MARKER).exists())

    def test_overwrite_refusal_exits_2_with_stderr(self) -> None:
        target = self.dest / "demo/run-01/clips/demo_clip01.mp4"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"keep-me")
        code, _, err = _cli_case.run_main(
            [
                "keep",
                "--work",
                str(self.work),
                "--from",
                str(self.clip),
                "--dest",
                str(self.dest),
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("already exists", err)
        self.assertEqual(target.read_bytes(), b"keep-me")

    def test_help_lists_all_named_options(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            camsplit.main(["keep", "--help"])
        self.assertEqual(caught.exception.code, 0)
        text = out.getvalue()
        for flag in ("--work", "--from", "--dest", "--no-retire"):
            self.assertIn(flag, text)

    def test_missing_required_options_exits_2(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            camsplit.main(["keep", "--work", str(self.work)])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
