"""CLI tests for `camsplit recategorize`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import _cli_case  # noqa: E402 - import follows sys.path bootstrap
from test_cs_recategorize import _make_run  # noqa: E402 - same bootstrap


class RecategorizeCliTests(unittest.TestCase):
    """End-to-end CLI option handling for `camsplit recategorize`."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_help_lists_all_named_options(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            _cli_case.run_main(["recategorize", "--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_requires_overrides_or_shift(self) -> None:
        run_dir = _make_run(self.root)
        code, _out, err = _cli_case.run_main(
            ["recategorize", "--categorized-dir", str(run_dir)]
        )
        self.assertEqual(code, 2)
        self.assertIn("overrides", err.lower())

    def test_dry_run_and_apply_with_overrides_and_shift(self) -> None:
        run_dir = _make_run(self.root)
        ov_path = self.root / "ov.json"
        ov_path.write_text(
            json.dumps({"T3-1 c03": {"day": "1995-07-04"}}),
            encoding="utf-8",
            newline="\n",
        )
        code, out, err = _cli_case.run_main(
            [
                "recategorize",
                "--categorized-dir",
                str(run_dir),
                "--overrides",
                str(ov_path),
                "--shift",
                "T3-1 c01:+8",
                "--dry-run",
            ]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("dry-run", out.lower())
        self.assertIn("->", out)
        self.assertTrue((run_dir / "by_year" / "1986").is_dir())

        out_dir = self.root / "out-recat"
        code, out, err = _cli_case.run_main(
            [
                "recategorize",
                "--categorized-dir",
                str(run_dir),
                "--overrides",
                str(ov_path),
                "--shift",
                "T3-1 c01:+8",
                "--out-dir",
                str(out_dir),
            ]
        )
        self.assertEqual(code, 0, err)
        self.assertTrue((out_dir / "by_year" / "1994").is_dir())
        self.assertTrue((out_dir / "by_year" / "1995").is_dir())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
