"""Tests for cs_resume: detecting completed analyze/split runs for --resume."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_analyze  # noqa: E402 - import follows the sys.path bootstrap above
import cs_plan  # noqa: E402 - same bootstrap
import cs_report  # noqa: E402 - same bootstrap
import cs_resume  # noqa: E402 - same bootstrap
from cs_types import Clip, Decision, ProbeFacts  # noqa: E402 - same bootstrap

ONE_CLIP = (
    Clip(
        index=1,
        start=0.0,
        end=10.0,
        trim_head=0.0,
        trim_tail=0.0,
        first_stamp=None,
        flags=(),
    ),
)

FACTS = ProbeFacts(duration=20.0, fps=30.0, width=720, height=480, has_audio=True)


def _write_plan(run: Path, tape: Path, *, clips: tuple[Clip, ...] = ()) -> None:
    """Write a valid plan.json inside `run` matching `tape`."""
    run.mkdir(parents=True, exist_ok=True)
    decision = Decision(boundaries=(), rejected=(), clips=clips, dropped=())
    plan = cs_plan.build_plan(
        cs_plan.tape_id(tape, FACTS),
        "family_tape",
        None,
        decision,
        {},
        tool_version="0.3.0",
    )
    cs_plan.save_plan(run / cs_analyze.PLAN_NAME, plan)


class CompletedRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.tape = self.inputs / "family.mp4"
        self.tape.write_bytes(b"tape-bytes-v1")
        self.slug = "family_tape"

    def test_missing_tape_folder_returns_none(self) -> None:
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=False)
        )

    def test_symlinks_and_unreadable_dirs_are_never_treated_as_complete(self) -> None:
        real_run = self.work / "other_tape" / "run-01"
        _write_plan(real_run, self.tape, clips=ONE_CLIP)
        (real_run / cs_report.REPORT_NAME).write_text(
            "ok", encoding="utf-8", newline="\n"
        )
        (real_run / "splits.csv").write_text("header\n", encoding="utf-8", newline="\n")
        (real_run / "clips").mkdir()
        (real_run / "clips" / "a.mp4").write_bytes(b"clip")
        tape_dir = self.work / self.slug
        tape_dir.mkdir()
        (tape_dir / "run-01").symlink_to(real_run)
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=True)
        )
        # _run_dirs handles OSError cleanly
        self.assertEqual(cs_resume._run_dirs(self.work / "does_not_exist"), [])

    def test_missing_tape_file_returns_none(self) -> None:
        missing = self.inputs / "gone.mp4"
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        self.assertIsNone(
            cs_resume.completed_run(missing, self.work, self.slug, need_cut=False)
        )

    def test_partial_run_without_report_is_not_complete(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape)
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=False)
        )

    def test_complete_analyze_run_matches_analyze_but_not_split(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape, clips=ONE_CLIP)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        self.assertEqual(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=False),
            run,
        )
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=True)
        )

    def test_complete_split_run_matches_split(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape, clips=ONE_CLIP)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        (run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/family_tape_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        clips_dir = run / "clips"
        clips_dir.mkdir()
        (clips_dir / "family_tape_clip01.mp4").write_bytes(b"clip")
        self.assertEqual(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=True),
            run,
        )

    def test_splits_csv_without_clips_dir_is_not_complete_split(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape, clips=ONE_CLIP)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        (run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/family_tape_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=True)
        )

    def test_zero_clip_split_with_empty_clips_dir_is_complete(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape, clips=())
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        (run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/family_tape_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        (run / "clips").mkdir()
        self.assertEqual(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=True),
            run,
        )

    def test_different_tape_content_never_falsely_skips(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        self.tape.write_bytes(b"different-tape-bytes")
        self.assertIsNone(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=False)
        )

    def test_corrupt_latest_run_falls_back_to_earlier_complete_run(self) -> None:
        run1 = self.work / self.slug / "run-01"
        _write_plan(run1, self.tape)
        (run1 / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        run2 = self.work / self.slug / "run-02"
        run2.mkdir(parents=True)
        (run2 / cs_analyze.PLAN_NAME).write_text(
            "{broken json", encoding="utf-8", newline="\n"
        )
        (run2 / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        # Non-run entries are ignored too.
        (self.work / self.slug / "compare").mkdir()
        (self.work / self.slug / "notes.txt").write_text(
            "hi", encoding="utf-8", newline="\n"
        )
        self.assertEqual(
            cs_resume.completed_run(self.tape, self.work, self.slug, need_cut=False),
            run1,
        )

    def test_skip_or_run_skips_completed_when_resume_is_on(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape)
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        called: list[bool] = []

        def _record() -> bool:
            called.append(True)
            return True

        ok = cs_resume.skip_or_run(
            self.tape,
            self.work,
            self.slug,
            resume=True,
            need_cut=False,
            run=_record,
            safe=str,
        )
        self.assertTrue(ok)
        self.assertEqual(called, [])

    def test_skip_or_run_invokes_run_when_resume_off_or_incomplete(self) -> None:
        called: list[bool] = []

        def _record() -> bool:
            called.append(True)
            return True

        ok = cs_resume.skip_or_run(
            self.tape,
            self.work,
            self.slug,
            resume=True,
            need_cut=False,
            run=_record,
            safe=str,
        )
        self.assertTrue(ok)
        self.assertEqual(called, [True])

    def test_run_batch_returns_zero_when_all_pass_and_one_on_failure(self) -> None:
        pairs = [(self.tape, self.slug, self.work)]
        self.assertEqual(
            cs_resume.run_batch(
                pairs,
                resume=False,
                need_cut=False,
                run_one=lambda t, r, s: True,
                safe=str,
            ),
            0,
        )
        self.assertEqual(
            cs_resume.run_batch(
                pairs,
                resume=False,
                need_cut=False,
                run_one=lambda t, r, s: False,
                safe=str,
            ),
            1,
        )


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
