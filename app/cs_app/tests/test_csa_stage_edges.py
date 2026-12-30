"""Regression tests for edge cases in app/cs_app/src (csa_stages, csa_actions)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_APP = Path(__file__).resolve().parents[1]
_PROJECT = _APP.parents[1]
sys.path[:0] = [
    str(_APP),
    str(_APP / "src"),
    str(_PROJECT / "src"),
    str(_PROJECT / "dock" / "src"),
]

import cd_record  # noqa: E402 - dock/src
import cs_clean_record  # noqa: E402 - camsplit src/
import cs_plan  # noqa: E402 - camsplit src/
import csa_actions  # noqa: E402 - cs_app src/
import csa_stages  # noqa: E402 - cs_app src/
from cs_errors import UsageError  # noqa: E402 - camsplit src/
from cs_plan import Plan, PlanClip, TapeId  # noqa: E402 - same
from cs_types import Boundary, Dropped, Rejected  # noqa: E402 - same


def _write_plan(run_dir: Path) -> Path:
    plan = Plan(
        tape=TapeId("tape.mp4", 1024, 30.0, "b" * 64),
        slug="tape",
        stamp_box=None,
        settings={"short_clip": 2.0},
        boundaries=(Boundary(10.0, 10.0, "cut", "high", "hard cut"),),
        rejected=(Rejected(20.0, "low score"),),
        clips=(
            PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),
            PlanClip(2, 10.0, 30.0, (), None, 0.0, 0.0),
        ),
        tool_version="0.4.0",
        dropped=(Dropped(9.7, 9.9, "short"),),
    )
    path = run_dir / "plan.json"
    cs_plan.save_plan(path, plan)
    return path


def _write_clean(clean_dir: Path, source: str, name: str) -> None:
    clean_dir.mkdir(parents=True, exist_ok=True)
    (clean_dir / name).write_bytes(b"cleaned")
    doc = {
        "schema": cs_clean_record.SCHEMA,
        "tool_version": "0.4.0",
        "source": source,
        "settings": {},
        "clips": [
            {
                "file": name,
                "status": "OK",
                "reason": None,
                "idet": None,
                "deinterlace": None,
                "filter": None,
            }
        ],
        "skipped": [],
    }
    (clean_dir / "clean.json").write_text(
        json.dumps(doc), encoding="utf-8", newline="\n"
    )


class CsaStageEdgesTest(unittest.TestCase):
    """Covers stale clean dirs, request key/float validation, post-cut updates, and repicked runs."""

    def test_categorize_clips_refuses_stale_or_failed_clean_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            run_dir = work / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            _write_plan(run_dir)
            clips_2 = run_dir / "clips-2"
            clips_2.mkdir()
            (clips_2 / "tape_clip01.mp4").write_bytes(b"v2")

            seen_dirs: list[tuple[Path, ...]] = []

            def _fake_cat(req: object, tool_version: str = "") -> SimpleNamespace:
                seen_dirs.append(req.clips_dirs)  # type: ignore[attr-defined]
                cat_dir = work / "categorized" / "run-01"
                cat_dir.mkdir(parents=True, exist_ok=True)
                (cat_dir / "categorize.json").write_text(
                    json.dumps({"clips": []}), encoding="utf-8", newline="\n"
                )
                return SimpleNamespace(
                    run_dir=cat_dir, records=(SimpleNamespace(ok=True),)
                )

            # Without any clean* folder, categorize uses raw clips-2.
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits-2.csv"),
                mock.patch("cs_categorize.categorize", side_effect=_fake_cat),
            ):
                ok_raw = csa_actions.dispatch(
                    "categorize-clips", {"run_dir": str(run_dir)}
                )
            self.assertEqual(ok_raw["exit"], 0)
            self.assertEqual(seen_dirs, [(clips_2,)])
            seen_dirs.clear()

            # A stale clean/ folder (source="clips", not "clips-2") must fail loudly.
            _write_clean(run_dir / "clean", "clips", "tape_clip01.mp4")
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits-2.csv"),
                mock.patch("cs_categorize.categorize", side_effect=_fake_cat),
            ):
                stale_reply = csa_actions.dispatch(
                    "categorize-clips", {"run_dir": str(run_dir)}
                )
            self.assertEqual(stale_reply["exit"], 1)
            self.assertIn("re-run Clean", str(stale_reply["report"]))
            self.assertEqual(seen_dirs, [])

            # An incomplete/failed clean-2/ folder (no clean.json) also fails loudly.
            (run_dir / "clean-2").mkdir()
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits-2.csv"),
                mock.patch("cs_categorize.categorize", side_effect=_fake_cat),
            ):
                bad_reply = csa_actions.dispatch(
                    "categorize-clips", {"run_dir": str(run_dir)}
                )
            self.assertEqual(bad_reply["exit"], 1)
            self.assertIn("re-run Clean", str(bad_reply["report"]))
            self.assertEqual(seen_dirs, [])

    def test_check_keys_isfinite_optional_path_and_caption_model(self) -> None:
        for action in (
            "clean-clips",
            "categorize-clips",
            "replan-run",
            "compare-clip",
            "keep-outputs",
        ):
            with self.subTest(action=action):
                with self.assertRaises(csa_actions.BadRequest):
                    csa_actions.dispatch(
                        action,
                        {
                            "run_dir": "/r",
                            "dest": "/d",
                            "unexpected_extra": 1,
                        },
                    )

        for bad_num in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(csa_actions.BadRequest):
                csa_actions._float_list({"add_cuts": [bad_num]}, "add_cuts")
            with self.assertRaisesRegex(ValueError, "above 0 and at most 1"):
                csa_stages._make_categorize_settings(
                    {"min_confidence": bad_num},
                    optional_path=csa_actions._optional_path,
                )
        for out_of_range in (0, 0.0, -0.1, 1.01):
            with self.assertRaisesRegex(ValueError, "above 0 and at most 1"):
                csa_stages._make_categorize_settings(
                    {"min_confidence": out_of_range},
                    optional_path=csa_actions._optional_path,
                )
        ok_settings = csa_stages._make_categorize_settings(
            {"min_confidence": 1.0},
            optional_path=csa_actions._optional_path,
        )
        self.assertEqual(ok_settings.min_confidence, 1.0)

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "work" / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            (run_dir / "signals.json").write_text("{}", encoding="utf-8", newline="\n")
            for bad_min in (float("nan"), float("inf")):
                reply = csa_actions.dispatch(
                    "replan-run", {"run_dir": str(run_dir), "min_clip": bad_min}
                )
                self.assertEqual(reply["exit"], 2)

        with self.assertRaises(csa_actions.BadRequest):
            csa_stages._make_categorize_settings(
                {"whisper_model": 123},
                optional_path=csa_actions._optional_path,
            )
        with self.assertRaises(csa_actions.BadRequest):
            csa_stages._make_categorize_settings(
                {"vad_model": "bad\x00path"},
                optional_path=csa_actions._optional_path,
            )
        with self.assertRaises(UsageError):
            csa_stages._make_categorize_settings(
                {"caption_model": "qwen:cloud"},
                optional_path=csa_actions._optional_path,
            )

    def test_post_cut_updates_record_incrementally_and_propagates_failures(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            run_dir = work / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            _write_plan(run_dir)
            tape = Path(tmp) / "tape.mp4"
            tape.write_bytes(b"v")
            cd_record.write_record(
                work,
                tape,
                {
                    "schema": 1,
                    "tape": str(tape),
                    "split_run": "tape/run-01",
                    "categorize_run": "tape/run-00",
                    "clips": [],
                },
            )
            clips_2 = run_dir / "clips-2"
            clips_2.mkdir()
            (clips_2 / "tape_clip01.mp4").write_bytes(b"c")
            clean_dir = run_dir / "clean-2"
            _write_clean(clean_dir, "clips-2", "tape_clip01.mp4")

            # Clean fails after cut: record.json already points to clips-2, exit=1, labeled.
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips", side_effect=UsageError("bad filter")
                ),
            ):
                r1 = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "video",
                    },
                )
            self.assertEqual(r1["exit"], 1)
            self.assertIn("clean failed after cut", str(r1["report"]))
            rec1 = cd_record.latest_record(work, tape)
            assert rec1 is not None
            self.assertEqual(rec1["categorize_run"], "tape/run-01/clips-2")

            # Categorize fails after clean: record.json points to clean-2, exit=1, labeled.
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips",
                    return_value=(clean_dir, SimpleNamespace(results=())),
                ),
                mock.patch(
                    "cd_job.splits_for",
                    side_effect=csa_stages.cd_job.JobFailed("no splits"),
                ),
            ):
                r2 = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "video",
                        "categorize": True,
                    },
                )
            self.assertEqual(r2["exit"], 1)
            self.assertIn("categorize failed after cut", str(r2["report"]))
            rec2 = cd_record.latest_record(work, tape)
            assert rec2 is not None
            self.assertEqual(rec2["categorize_run"], "tape/run-01/clean-2")

            # Categorize finishes with 1 failed clip -> exit=1 + warning + summary.
            cat_dir = work / "categorized" / "run-01"
            cat_dir.mkdir(parents=True)
            (cat_dir / "categorize.json").write_text(
                json.dumps({"clips": []}), encoding="utf-8", newline="\n"
            )
            partial = SimpleNamespace(
                run_dir=cat_dir,
                records=(SimpleNamespace(ok=True), SimpleNamespace(ok=False)),
            )
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits-2.csv"),
                mock.patch("cs_categorize.categorize", return_value=partial),
            ):
                r3 = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "off",
                        "categorize": True,
                    },
                )
            self.assertEqual(r3["exit"], 1)
            self.assertIn("1 failed clip", str(r3["report"]))
            self.assertTrue(r3["warnings"])

            # Clean-only post-cut succeeds and points record.json to clean-2.
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips",
                    return_value=(clean_dir, SimpleNamespace(results=())),
                ),
            ):
                r4 = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "video",
                    },
                )
            self.assertEqual(r4["exit"], 0)
            rec4 = cd_record.latest_record(work, tape)
            assert rec4 is not None
            self.assertEqual(rec4["categorize_run"], "tape/run-01/clean-2")

    def test_maybe_update_dock_record_matches_run_dir_after_repick(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            run_dir = work / "old_tape" / "run-01"
            clips_dir = run_dir / "clips"
            clips_dir.mkdir(parents=True)
            old_tape = Path(tmp) / "old-tape.mp4"
            moved_tape = Path(tmp) / "renamed-tape.mp4"
            cd_record.write_record(
                work,
                old_tape,
                {
                    "schema": 1,
                    "tape": str(old_tape),
                    "split_run": "old_tape/run-01",
                    "categorize_run": "old_tape/run-01",
                    "clips": [],
                },
            )
            csa_stages.maybe_update_dock_record(
                work, moved_tape, run_dir, clips_dir, []
            )
            updated = cd_record.latest_record(work, moved_tape)
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated["categorize_run"], "old_tape/run-01/clips")

            # A dock record naming a different split_run does not match run-02.
            other_run = work / "old_tape" / "run-02"
            other_run.mkdir()
            unrelated_tape = Path(tmp) / "unrelated.mp4"
            csa_stages.maybe_update_dock_record(
                work, unrelated_tape, other_run, other_run, []
            )
            self.assertIsNone(cd_record.latest_record(work, unrelated_tape))


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
