"""Tests for cd_open: Show clips and Open report, from the tape's latest record."""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402, F401 - in tests/; puts the dock and camsplit on sys.path
from dock_case import TAPE_NAME, entry  # noqa: E402 - same

import cd_open  # noqa: E402 - on sys.path through dock_case
import cd_record  # noqa: E402 - on sys.path through dock_case


class Opener:
    """A stand-in for the `open` seam: notes each argv, or raises *error*."""

    def __init__(self, error: Exception | None = None) -> None:
        """Start with no calls."""
        self.calls: list[list[str]] = []
        self.error = error

    def __call__(self, argv: Sequence[str]) -> None:
        """Note *argv*; raise the error when one was given."""
        self.calls.append(list(argv))
        if self.error is not None:
            raise self.error


class OpenCase(unittest.TestCase):
    """A work folder and a tape, and a runner capturing what each action prints."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.tape = self.root / "inputs" / TAPE_NAME
        self.opener = Opener()

    def record(
        self, *entries: dict[str, object], create: bool = True, **runs: str
    ) -> None:
        """Write a record of *entries* with the default run folders, or *runs*."""
        split_run = runs.get("split_run", "family_tape/run-01")
        categorize_run = runs.get("categorize_run", "categorized/run-01")
        record: cd_record.DockRecord = {
            "schema": 1,
            "tape": str(self.tape),
            "split_run": split_run,
            "categorize_run": categorize_run,
            "clips": cd_record.clip_rows({"clips": list(entries)}),
        }
        cd_record.write_record(self.work, self.tape, record)
        if create:
            cat_dir = self.work / categorize_run
            cat_dir.mkdir(parents=True, exist_ok=True)
            if cd_record.counts(record["clips"])[1]:
                (cat_dir / "by_year").mkdir(exist_ok=True)
            split_dir = self.work / split_run
            split_dir.mkdir(parents=True, exist_ok=True)
            (split_dir / "report.html").write_bytes(b"<p>ok</p>")

    def act(self, action: cd_open.Action) -> tuple[int, str, str]:
        """Run *action* on the tape; (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = action(self.work, self.tape, self.opener)
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, action: cd_open.Action) -> None:
        """*action* exits 1 saying the tape has no finished run, opening nothing."""
        refusal = f"no finished run of {TAPE_NAME} in the work folder\n"
        self.assertEqual(self.act(action), (1, "", refusal))
        self.assertEqual(self.opener.calls, [])


class ShowTest(OpenCase):
    """Show clips reveals the by_year folder, or the run folder with nothing dated."""

    def test_it_reveals_the_dated_clips(self) -> None:
        self.record(entry("a.mp4"))
        self.assertEqual(self.act(cd_open.show), (0, "shown 1\n", ""))
        by_year = self.work / "categorized" / "run-01" / "by_year"
        self.assertEqual(
            self.opener.calls, [["/usr/bin/open", "-R", "--", str(by_year)]]
        )

    def test_with_nothing_dated_it_reveals_the_run_folder(self) -> None:
        self.record(entry("a.mp4", flags=["no-stamp"]))
        self.assertEqual(self.act(cd_open.show)[0], 0)
        run = self.work / "categorized" / "run-01"
        self.assertEqual(self.opener.calls, [["/usr/bin/open", "-R", "--", str(run)]])

    def test_the_latest_record_is_the_one_shown(self) -> None:
        self.record(entry("a.mp4"))
        self.record(entry("a.mp4"), categorize_run="categorized/run-02")
        self.act(cd_open.show)
        self.assertIn("run-02", self.opener.calls[0][-1])

    def test_no_record_is_refused(self) -> None:
        self.assert_refused(cd_open.show)

    def test_a_run_outside_the_work_folder_is_refused(self) -> None:
        for outside in ("../elsewhere", str(self.root / "elsewhere"), ".", ""):
            with self.subTest(run=outside):
                self.record(
                    entry("a.mp4", flags=["no-stamp"]),
                    create=False,
                    categorize_run=outside,
                )
                self.assert_refused(cd_open.show)

    def test_a_link_out_of_the_work_folder_is_refused(self) -> None:
        (self.root / "elsewhere").mkdir()
        (self.work / "link").symlink_to(self.root / "elsewhere")
        self.record(entry("a.mp4"), create=False, categorize_run="link")
        self.assert_refused(cd_open.show)

    def test_nul_and_non_directory_show_targets_are_refused(self) -> None:
        self.record(entry("a.mp4"), create=False, categorize_run="bad\x00dir")
        self.assert_refused(cd_open.show)
        not_a_dir = self.work / "categorized" / "run-file"
        not_a_dir.parent.mkdir(parents=True, exist_ok=True)
        not_a_dir.write_bytes(b"file")
        self.record(
            entry("a.mp4", flags=["no-stamp"]),
            create=False,
            categorize_run="categorized/run-file",
        )
        self.assert_refused(cd_open.show)

    def test_an_open_that_fails_says_why(self) -> None:
        self.record(entry("a.mp4"))
        self.opener.error = subprocess.CalledProcessError(1, ["open"])
        code, out, err = self.act(cd_open.show)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("open: "), err)


class ReportTest(OpenCase):
    """Open report opens analyze's report.html in split's run folder."""

    def test_it_opens_the_report(self) -> None:
        self.record(entry("a.mp4"))
        self.assertEqual(self.act(cd_open.report), (0, "opened 1\n", ""))
        report = self.work / "family_tape" / "run-01" / "report.html"
        self.assertEqual(self.opener.calls, [["/usr/bin/open", "--", str(report)]])

    def test_no_record_is_refused(self) -> None:
        self.assert_refused(cd_open.report)

    def test_a_split_run_outside_the_work_folder_is_refused(self) -> None:
        self.record(entry("a.mp4"), create=False, split_run="../../outside")
        self.assert_refused(cd_open.report)

    def test_report_refuses_missing_directory_nul_and_symlink_to_other_name(
        self,
    ) -> None:
        self.record(entry("a.mp4"), create=False, split_run="bad\x00run")
        self.assert_refused(cd_open.report)
        run_dir = self.work / "family_tape" / "run-02"
        run_dir.mkdir(parents=True)
        other = self.work / "other.txt"
        other.write_bytes(b"hi")
        (run_dir / "report.html").symlink_to(other)
        self.record(entry("a.mp4"), create=False, split_run="family_tape/run-02")
        self.assert_refused(cd_open.report)
        (run_dir / "report.html").unlink()
        self.assert_refused(cd_open.report)
        (run_dir / "report.html").mkdir()
        self.assert_refused(cd_open.report)

    def test_an_open_that_cannot_start_says_why(self) -> None:
        self.record(entry("a.mp4"))
        self.opener.error = FileNotFoundError("open")
        self.assertEqual(self.act(cd_open.report)[:2], (1, ""))


class ReviewTest(OpenCase):
    """Review boundaries starts the loopback review server for split's run folder."""

    def test_review_launches_server_for_valid_run(self) -> None:
        self.record(entry("a.mp4"))
        run_dir = self.work / "family_tape" / "run-01"
        (run_dir / "plan.json").write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch("cd_review_server.serve_review", return_value=0) as serve:
            self.assertEqual(self.act(cd_open.review), (0, "", ""))
        serve.assert_called_once_with(
            run_dir.resolve(),
            self.tape,
            self.opener,
            open_bin=cd_open.OPEN_BIN,
            global_defaults=None,
            library_dir=None,
        )

    def test_review_refuses_missing_record_missing_plan_and_outside_work(self) -> None:
        self.assert_refused(cd_open.review)
        self.record(entry("a.mp4"), create=False, split_run="../../outside")
        self.assert_refused(cd_open.review)
        self.record(entry("a.mp4"))
        self.assert_refused(cd_open.review)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
