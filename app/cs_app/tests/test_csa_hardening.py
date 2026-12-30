"""Tests for post-cut preflight validation and post-commit warning paths in cs_app."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_CS_APP = _HERE.parent
_PROJECT = _CS_APP.parents[1]
sys.path[:0] = [
    str(_CS_APP / "src"),
    str(_CS_APP),
    str(_PROJECT / "src"),
    str(_PROJECT / "dock" / "src"),
]

import csa_actions  # noqa: E402 - import follows sys.path bootstrap above


class CsaHardeningTests(unittest.TestCase):
    """Covers H1 preflight validation, M7 post-commit warnings, and dock record warnings."""

    def test_preflight_post_cut_and_post_commit_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run-01"
            run_dir.mkdir()
            with self.assertRaises(csa_actions.BadRequest):
                csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(root / "tape.mp4"),
                        "clean_mode": "bogus",
                    },
                )
            with (
                mock.patch.object(
                    csa_actions.cs_review, "load_plan_safe", return_value=mock.Mock()
                ),
                mock.patch.object(
                    csa_actions.cs_review,
                    "apply_boundary_edits",
                    return_value=mock.Mock(clips=()),
                ),
                mock.patch.object(csa_actions.cs_review, "save_plan_atomic"),
                mock.patch.object(csa_actions.cs_review, "remap_thumbnails_atomic"),
                mock.patch.object(
                    csa_actions.cs_review,
                    "refresh_report_atomic",
                    side_effect=OSError("disk"),
                ),
                mock.patch.object(
                    csa_actions.cs_review,
                    "load_review_state",
                    side_effect=OSError("reload"),
                ),
            ):
                upd = csa_actions.dispatch("update-plan", {"run_dir": str(run_dir)})
            self.assertEqual(upd["exit"], 0)
            warnings = upd["warnings"]
            assert isinstance(warnings, list)
            self.assertEqual(len(warnings), 2)

            outcome = mock.Mock(
                dry_run=False,
                changed_count=1,
                total_count=1,
                changes=(),
                backup_path=None,
                warnings=(),
            )
            with (
                mock.patch.object(
                    csa_actions.csa_library.cs_recategorize_plan,
                    "parse_overrides_mapping",
                    return_value={},
                ),
                mock.patch.object(
                    csa_actions.csa_library.cs_recategorize,
                    "recategorize",
                    return_value=outcome,
                ),
                mock.patch.object(
                    csa_actions.csa_library.cs_recategorize,
                    "load_library_summary",
                    side_effect=OSError("reload"),
                ),
            ):
                rec = csa_actions.dispatch(
                    "apply-recategorize",
                    {
                        "categorized_dir": str(run_dir),
                        "overrides": {},
                        "shifts": ["t1:+1"],
                    },
                )
            self.assertEqual(rec["exit"], 0)
            rec_warnings = rec["warnings"]
            assert isinstance(rec_warnings, list)
            self.assertEqual(len(rec_warnings), 1)

            clips_dir = run_dir / "clips"
            clips_dir.mkdir()
            with mock.patch.object(
                csa_actions.csa_stages,
                "maybe_update_dock_record",
                return_value="dock warn",
            ):
                post_off = csa_actions.csa_stages.post_cut_pipeline(
                    {"clean_mode": "off"},
                    run_dir,
                    root / "t.mp4",
                    clips_dir,
                    optional_path=lambda _b, _k: None,
                )
                self.assertIn("dock warn", post_off.warnings)
                with (
                    mock.patch.object(
                        csa_actions.csa_stages.cs_clean_run,
                        "clean_clips",
                        return_value=(clips_dir, mock.Mock(results=())),
                    ),
                    mock.patch.object(
                        csa_actions.csa_stages.cd_job,
                        "splits_for",
                        return_value=run_dir / "splits.csv",
                    ),
                    mock.patch.object(
                        csa_actions.csa_stages.cs_categorize,
                        "categorize",
                        return_value=mock.Mock(run_dir=run_dir, records=()),
                    ),
                    mock.patch.object(
                        csa_actions.csa_stages.cd_job,
                        "categorize_doc",
                        return_value={},
                    ),
                    mock.patch.object(
                        csa_actions.csa_stages.cd_record,
                        "clip_rows",
                        return_value=[],
                    ),
                ):
                    post_all = csa_actions.csa_stages.post_cut_pipeline(
                        {"clean_mode": "video", "categorize": True},
                        run_dir,
                        root / "t.mp4",
                        clips_dir,
                        optional_path=lambda _b, _k: None,
                    )
                self.assertEqual(post_all.warnings.count("dock warn"), 3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
