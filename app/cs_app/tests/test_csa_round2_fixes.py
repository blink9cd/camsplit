"""Regression tests for csa_record split_run matching."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_APP_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _APP_DIR.parents[1]
for _p in (
    str(_APP_DIR / "src"),
    str(_PROJECT / "dock" / "src"),
    str(_PROJECT / "src"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_record  # noqa: E402 - bootstrap above
import csa_record  # noqa: E402 - bootstrap above


class Round2L8RecordMatchTest(unittest.TestCase):
    """Fallback dock scan matches `split_run` so run-02 never pairs with run-01."""

    def test_latest_categorize_run_fallback_requires_matching_split_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            tape = work / "input.mp4"
            run1 = work / "tape" / "run-01"
            run2 = work / "tape" / "run-02"
            cat1 = work / "categorized" / "run-01"
            for folder in (run1, run2, cat1):
                folder.mkdir(parents=True)
            rec: cd_record.DockRecord = {
                "schema": cd_record.SCHEMA,
                "tape": str(tape),
                "split_run": "tape/run-01",
                "categorize_run": "categorized/run-01",
                "clips": [],
            }
            # Place record under work/tape/dock/run-01/record.json (the fallback location).
            dock_run = run1.parent / cd_record.RECORD_DIR / "run-01"
            dock_run.mkdir(parents=True)
            (dock_run / cd_record.RECORD_FILE).write_text(
                json.dumps(rec), encoding="utf-8", newline="\n"
            )
            self.assertEqual(csa_record.latest_categorize_run(work, run1, None), cat1)
            self.assertIsNone(csa_record.latest_categorize_run(work, run2, None))
            outside = Path(tmp).resolve().parent / "outside_run"
            self.assertIsNone(csa_record.latest_categorize_run(work, outside, None))
            with mock.patch.object(
                cd_record, "latest_record", return_value={"categorize_run": ""}
            ):
                self.assertIsNone(csa_record.latest_categorize_run(work, run1, tape))

    def test_l5_maybe_update_dock_record_catches_has_tracked_record_oserror(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            tape = work / "input.mp4"
            run1 = work / "tape" / "run-01"
            run1.mkdir(parents=True)
            with mock.patch.object(
                csa_record, "has_tracked_record", side_effect=OSError("perm denied")
            ):
                warn = csa_record.maybe_update_dock_record(work, tape, run1, run1, [])
            self.assertIsNotNone(warn)
            self.assertIn("perm denied", warn or "")

    def test_m2_m4_clean_failures_and_warnings_propagated(self) -> None:
        from types import SimpleNamespace
        import csa_actions
        import csa_stages
        from cs_errors import UsageError

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            tape = work / "tape.mp4"
            run_dir = work / "tape" / "run-01"
            clips_dir = run_dir / "clips"
            clean_dir = run_dir / "clean"
            clips_dir.mkdir(parents=True)
            clean_dir.mkdir(parents=True)
            (clips_dir / "c1.mp4").write_bytes(b"v")
            failed_run = SimpleNamespace(
                results=(SimpleNamespace(ok=True), SimpleNamespace(ok=False))
            )
            with (
                mock.patch(
                    "cs_clean_run.clean_clips", return_value=(clean_dir, failed_run)
                ),
                mock.patch.object(
                    csa_stages, "maybe_update_dock_record", return_value="rec warn"
                ),
            ):
                reply = csa_actions.dispatch(
                    "clean-clips",
                    {"run_dir": str(run_dir), "tape": str(tape), "work": str(work)},
                )
            self.assertEqual(reply["exit"], 1)
            self.assertEqual(reply["warnings"], ["rec warn"])
            res = reply["result"]
            assert isinstance(res, dict)
            self.assertFalse(res["ok"])

            with (
                mock.patch(
                    "cs_clean_run.clean_clips", return_value=(clean_dir, failed_run)
                ),
                mock.patch.object(
                    csa_stages, "maybe_update_dock_record", return_value="rec warn"
                ),
            ):
                post = csa_stages.post_cut_pipeline(
                    {"work": str(work), "clean_mode": "video"},
                    run_dir,
                    tape,
                    clips_dir,
                    optional_path=csa_actions._optional_path,
                )
            self.assertEqual(post.failed_stage, "clean")
            self.assertIn("rec warn", post.warnings)

            with (
                mock.patch("cs_clean_run.clean_clips", side_effect=UsageError("boom")),
                mock.patch.object(
                    csa_stages, "maybe_update_dock_record", return_value="prior warn"
                ),
            ):
                post2 = csa_stages.post_cut_pipeline(
                    {"work": str(work), "clean_mode": "video"},
                    run_dir,
                    tape,
                    clips_dir,
                    optional_path=csa_actions._optional_path,
                )
            self.assertEqual(post2.failed_stage, "clean")
            self.assertIn("prior warn", post2.warnings)

            clean_dir.rmdir()
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits.csv"),
                mock.patch(
                    "cs_categorize.categorize",
                    return_value=SimpleNamespace(
                        run_dir=work / "categorized" / "missing",
                        records=(SimpleNamespace(ok=True),),
                    ),
                ),
                mock.patch.object(
                    csa_stages, "maybe_update_dock_record", return_value="cat rec warn"
                ),
            ):
                cat_reply = csa_actions.dispatch(
                    "categorize-clips",
                    {"run_dir": str(run_dir), "tape": str(tape), "work": str(work)},
                )
            self.assertEqual(cat_reply["exit"], 0)
            cat_warnings = cat_reply["warnings"]
            assert isinstance(cat_warnings, list)
            self.assertIn("cat rec warn", cat_warnings)

    def test_m4_recategorize_forwards_outcome_warnings(self) -> None:
        from types import SimpleNamespace
        import cs_recategorize
        import csa_actions

        fake_outcome = SimpleNamespace(
            dry_run=True,
            changed_count=0,
            total_count=1,
            changes=(),
            backup_path=None,
            warnings=("unmatched override key: nope",),
        )
        with mock.patch.object(
            cs_recategorize, "recategorize", return_value=fake_outcome
        ):
            reply = csa_actions.dispatch(
                "preview-recategorize",
                {
                    "categorized_dir": "/tmp/cat",
                    "overrides": {"nope": {"undated": True}},
                },
            )
        self.assertEqual(reply["exit"], 0)
        self.assertEqual(reply["warnings"], ["unmatched override key: nope"])

    def test_iterdir_permission_errors_are_handled_in_record_and_cut_tape(self) -> None:
        from types import SimpleNamespace
        import csa_actions
        import csa_stages

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            run1 = work / "tape" / "run-01"
            clips_dir = run1 / "clips"
            dock_dir = run1.parent / cd_record.RECORD_DIR
            clips_dir.mkdir(parents=True)
            dock_dir.mkdir(parents=True)
            with mock.patch.object(
                Path, "iterdir", side_effect=PermissionError("denied")
            ):
                self.assertIsNone(
                    csa_record._latest_record_for_split(work, run1, "tape/run-01")
                )
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_dir),
                mock.patch.object(
                    csa_stages,
                    "post_cut_pipeline",
                    return_value=SimpleNamespace(
                        failed_stage=None,
                        output_dir=work / "categorized" / "run-01",
                        summary=None,
                        warnings=["prior warn"],
                    ),
                ),
                mock.patch.object(
                    Path, "iterdir", side_effect=PermissionError("denied")
                ),
            ):
                reply = csa_actions.dispatch(
                    "cut-plan",
                    {"run_dir": str(run1), "tape": str(work / "tape.mp4")},
                )
            self.assertEqual(reply["exit"], 0)
            res = reply["result"]
            assert isinstance(res, dict)
            self.assertEqual(res["output_dir"], str(work / "categorized" / "run-01"))
            self.assertEqual(res["clip_count"], 0)
            warnings = reply["warnings"]
            assert isinstance(warnings, list)
            self.assertIn("prior warn", warnings)
            self.assertTrue(any("denied" in w for w in warnings))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
