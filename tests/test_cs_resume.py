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

    def test_need_clean_requires_complete_matching_clean_folder(self) -> None:
        import json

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

        # Cut-only run: complete for need_clean=False, NOT complete for need_clean=True.
        self.assertEqual(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=False
            ),
            run,
        )
        self.assertIsNone(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            )
        )

        # Incomplete/bad clean folders must not satisfy need_clean=True.
        clean_dir = run / "clean"
        clean_dir.mkdir()
        self.assertIsNone(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            )
        )

        # Corrupt JSON
        (clean_dir / "clean.json").write_text("{bad", encoding="utf-8", newline="\n")
        self.assertIsNone(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            )
        )

        # Wrong schema / source / non-list clips
        for bad_doc in (
            {"schema": 1, "source": "clips", "clips": []},
            {"schema": 2, "source": "clips-2", "clips": []},
            {"schema": 2, "source": "clips", "clips": "nope"},
            {
                "schema": 2,
                "source": "clips",
                "clips": [{"file": "family_tape_clip01.mp4", "status": "FAIL"}],
            },
            {
                "schema": 2,
                "source": "clips",
                "clips": [{"file": "../escape.mp4", "status": "OK"}],
            },
            {
                "schema": 2,
                "source": "clips",
                "clips": [{"file": "other.mp4", "status": "OK"}],
            },
        ):
            (clean_dir / "clean.json").write_text(
                json.dumps(bad_doc), encoding="utf-8", newline="\n"
            )
            self.assertIsNone(
                cs_resume.completed_run(
                    self.tape, self.work, self.slug, need_cut=True, need_clean=True
                )
            )

        # Valid clean.json but missing cleaned clip file -> still incomplete.
        good_doc = {
            "schema": 2,
            "source": "clips",
            "clips": [{"file": "family_tape_clip01.mp4", "status": "OK"}],
        }
        (clean_dir / "clean.json").write_text(
            json.dumps(good_doc), encoding="utf-8", newline="\n"
        )
        self.assertIsNone(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            )
        )

        # Symlinked clip file -> still incomplete.
        (clean_dir / "family_tape_clip01.mp4").symlink_to(
            clips_dir / "family_tape_clip01.mp4"
        )
        self.assertIsNone(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            )
        )

        # Real regular clip file -> complete!
        (clean_dir / "family_tape_clip01.mp4").unlink()
        (clean_dir / "family_tape_clip01.mp4").write_bytes(b"cleaned")
        self.assertEqual(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            ),
            run,
        )

    def test_zero_clip_split_is_complete_even_with_need_clean(self) -> None:
        run = self.work / self.slug / "run-01"
        _write_plan(run, self.tape, clips=())
        (run / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        (run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n",
            encoding="utf-8",
            newline="\n",
        )
        (run / "clips").mkdir()
        self.assertEqual(
            cs_resume.completed_run(
                self.tape, self.work, self.slug, need_cut=True, need_clean=True
            ),
            run,
        )

    def test_split_cli_resume_checks_clean_unless_no_clean(self) -> None:
        import json
        from unittest import mock

        import _cli_case
        import cs_clean_run
        import cs_cut

        class _Case(_cli_case.AnalyzeCliCase):
            def runTest(self) -> None:  # pragma: no cover - test helper
                pass

        case = _Case()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        run_a = case.work / "a" / "run-01"
        run_a.mkdir(parents=True)
        plan = cs_plan.build_plan(
            cs_plan.tape_id(case.a, FACTS),
            "a",
            None,
            Decision(boundaries=(), rejected=(), clips=ONE_CLIP, dropped=()),
            {},
            tool_version="0.5.1",
        )
        cs_plan.save_plan(run_a / "plan.json", plan)
        (run_a / cs_report.REPORT_NAME).write_text("ok", encoding="utf-8", newline="\n")
        (run_a / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/a_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        (run_a / "clips").mkdir()
        (run_a / "clips" / "a_clip01.mp4").write_bytes(b"clip")

        cuts: list[Path] = []

        def _fake_cut(tape: Path, plan_path: Path, _enc: object, **_kw: object) -> Path:
            cuts.append(tape)
            return plan_path.parent / "clips"

        with (
            mock.patch.object(cs_cut, "cut_tape", side_effect=_fake_cut),
            mock.patch.object(
                cs_clean_run,
                "clean_or_raise",
                side_effect=lambda c, s, **kw: c.parent / "clean",
            ),
        ):
            code1, out1, _ = _cli_case.run_main(
                ["split", "--input", str(case.a), "--resume"]
            )
            self.assertEqual(code1, 0)
            self.assertNotIn("SKIP ", out1)
            self.assertEqual(len(cuts), 1)

            cuts.clear()
            code2, out2, _ = _cli_case.run_main(
                ["split", "--input", str(case.a), "--no-clean", "--resume"]
            )
            self.assertEqual(code2, 0)
            self.assertIn(f"SKIP {case.a} -> {run_a}", out2)
            self.assertEqual(cuts, [])

            clean_dir = run_a / "clean"
            clean_dir.mkdir()
            (clean_dir / "a_clip01.mp4").write_bytes(b"cleaned")
            (clean_dir / "clean.json").write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "source": "clips",
                        "clips": [{"file": "a_clip01.mp4", "status": "OK"}],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
            code3, out3, _ = _cli_case.run_main(
                ["split", "--input", str(case.a), "--resume"]
            )
            self.assertEqual(code3, 0)
            self.assertIn(f"SKIP {case.a} -> {run_a}", out3)
            self.assertEqual(cuts, [])


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
