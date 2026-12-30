"""Full branch-coverage tests for Review backend stage parity (csa_actions / csa_stages)."""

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


class ReviewParityActionsTest(unittest.TestCase):
    """Review backend actions and full csa_stages coverage."""

    def test_new_stage_actions_are_declared_in_manifest_and_dispatcher(self) -> None:
        manifest = json.loads(
            (_PROJECT / "app" / "camsplit-review.page-app.json").read_text(
                encoding="utf-8"
            )
        )
        for name in (
            "clean-clips",
            "categorize-clips",
            "replan-run",
            "compare-clip",
            "keep-outputs",
        ):
            self.assertIn(name, csa_actions.ACTIONS)
            self.assertIn(name, manifest["actions"])

    def test_update_plan_and_list_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            run_dir.mkdir()
            _write_plan(run_dir)
            reply = csa_actions.dispatch(
                "update-plan",
                {
                    "run_dir": str(run_dir),
                    "add_cuts": [15.0],
                    "boundary_edits": [{"index": 0, "start": 9.5, "end": 10.5}],
                    "clip_trims": [{"index": 1, "trim_head": 0.1, "trim_tail": 0.2}],
                },
            )
            self.assertEqual(reply["exit"], 0)
            res = reply["result"]
            assert isinstance(res, dict)
            clips = res["clips"]
            assert isinstance(clips, list)
            self.assertEqual(len(clips), 3)
            self.assertEqual(clips[0]["trim_head"], 0.1)

        with self.assertRaises(csa_actions.BadRequest):
            csa_actions._dict_list({"k": ["not-dict"]}, "k")
        with self.assertRaises(csa_actions.BadRequest):
            csa_actions._float_list({"k": [True]}, "k")

    def test_clean_settings_categorize_settings_and_record_helpers(self) -> None:
        self.assertIsNone(csa_stages._find_work_root(Path("/flat"), None))
        with self.assertRaises(ValueError):
            csa_stages.parse_clean_settings({"deinterlace": 123}, "video")
        with self.assertRaises(ValueError):
            csa_stages.parse_clean_settings({"band_lines": True}, "video")
        parsed = csa_stages.parse_clean_settings({"band_lines": 4}, "video+audio")
        self.assertTrue(parsed.audio)
        with self.assertRaises(ValueError):
            csa_stages._make_categorize_settings(
                {"caption_model": 1}, optional_path=csa_actions._optional_path
            )
        with self.assertRaises(ValueError):
            csa_stages._make_categorize_settings(
                {"transcript": "bogus"}, optional_path=csa_actions._optional_path
            )
        with self.assertRaises(ValueError):
            csa_stages._make_categorize_settings(
                {"min_confidence": False}, optional_path=csa_actions._optional_path
            )
        cat_cfg = csa_stages._make_categorize_settings(
            {"whisper_model": "/w.bin", "vad_model": "/v.bin", "ollama_models": "/o"},
            optional_path=csa_actions._optional_path,
        )
        self.assertEqual(cat_cfg.whisper_model, Path("/w.bin"))

        # Record helper ignores missing work, missing prior record, outside path, OSError.
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            run_dir = work / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            tape = Path(tmp) / "tape.mp4"
            csa_stages.maybe_update_dock_record(None, tape, run_dir, run_dir, [])
            csa_stages.maybe_update_dock_record(work, tape, run_dir, run_dir, [])
            cd_record.write_record(
                work,
                tape,
                {
                    "schema": 1,
                    "tape": str(tape),
                    "split_run": "tape/run-01",
                    "categorize_run": "tape/run-01",
                    "clips": [],
                },
            )
            csa_stages.maybe_update_dock_record(work, tape, Path(tmp), run_dir, [])
            with mock.patch("cd_record.write_record", side_effect=OSError("ro")):
                csa_stages.maybe_update_dock_record(work, tape, run_dir, run_dir, [])

    def test_cut_plan_post_cut_pipeline_and_all_stage_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            run_dir = work / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            _write_plan(run_dir)
            (run_dir / "signals.json").write_text("{}", encoding="utf-8", newline="\n")
            tape = Path(tmp) / "tape.mp4"
            tape.write_bytes(b"video")
            cd_record.write_record(
                work,
                tape,
                {
                    "schema": 1,
                    "tape": str(tape),
                    "split_run": "tape/run-01",
                    "categorize_run": "categorized/run-01",
                    "clips": [],
                },
            )
            # Clean/categorize before clips exist return exit 2.
            self.assertEqual(
                csa_actions.dispatch(
                    "clean-clips", {"run_dir": str(run_dir), "clean_mode": "bad"}
                )["exit"],
                2,
            )
            self.assertEqual(
                csa_actions.dispatch("clean-clips", {"run_dir": str(run_dir)})["exit"],
                2,
            )
            self.assertEqual(
                csa_actions.dispatch("categorize-clips", {"run_dir": str(run_dir)})[
                    "exit"
                ],
                2,
            )
            self.assertEqual(
                csa_actions.dispatch("replan-run", {"run_dir": str(Path(tmp))})["exit"],
                2,
            )
            self.assertEqual(
                csa_actions.dispatch(
                    "keep-outputs",
                    {"run_dir": str(Path(tmp)), "dest": str(Path(tmp) / "d")},
                )["exit"],
                2,
            )
            self.assertEqual(
                csa_actions.dispatch("compare-clip", {"run_dir": str(run_dir)})["exit"],
                2,
            )

            clips_2 = run_dir / "clips-2"
            clips_2.mkdir()
            (clips_2 / "tape_clip01.mp4").write_bytes(b"c1")
            clean_dir = run_dir / "clean"
            clean_dir.mkdir()
            (clean_dir / "tape_clip01.mp4").write_bytes(b"cln")
            (clean_dir / "clean.json").write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "tool_version": "0.5.1",
                        "source": "clips-2",
                        "settings": {},
                        "clips": [
                            {
                                "file": "tape_clip01.mp4",
                                "status": "OK",
                                "reason": None,
                                "idet": None,
                                "deinterlace": None,
                                "filter": None,
                            }
                        ],
                        "skipped": [],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
            cat_dir = work / "categorized" / "run-01"
            cat_dir.mkdir(parents=True)
            (cat_dir / "categorize.json").write_text(
                json.dumps({"clips": []}), encoding="utf-8", newline="\n"
            )

            # Plain cut (clean_mode=off) updates Dock record without cleaning.
            with mock.patch("cs_cut.cut_tape", return_value=clips_2):
                reply = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "off",
                    },
                )
            self.assertEqual(reply["exit"], 0)
            latest = cd_record.latest_record(work, tape)
            assert latest is not None
            self.assertEqual(latest["categorize_run"], "tape/run-01/clips-2")

            # Cut with default clean_mode runs video+audio clean.
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips",
                    return_value=(clean_dir, SimpleNamespace(results=())),
                ) as default_clean_mock,
            ):
                reply_default = csa_actions.dispatch(
                    "cut-plan",
                    {"run_dir": str(run_dir), "tape": str(tape), "work": str(work)},
                )
            self.assertEqual(reply_default["exit"], 0)
            self.assertTrue(default_clean_mock.call_args.args[1].audio)

            # Cut with clean_mode + categorize (valid doc + warning when unreadable).
            fake_out_ok = SimpleNamespace(
                run_dir=cat_dir,
                records=(SimpleNamespace(ok=True),),
            )
            fake_out = SimpleNamespace(
                run_dir=work / "categorized" / "run-02",
                records=(SimpleNamespace(ok=True),),
            )
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips",
                    return_value=(clean_dir, SimpleNamespace(results=())),
                ),
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits.csv"),
                mock.patch("cs_categorize.categorize", return_value=fake_out_ok),
            ):
                reply_ok = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "video",
                        "categorize": True,
                    },
                )
            self.assertEqual(reply_ok["exit"], 0)
            self.assertEqual(reply_ok["warnings"], [])
            with (
                mock.patch("cs_cut.cut_tape", return_value=clips_2),
                mock.patch(
                    "cs_clean_run.clean_clips",
                    return_value=(clean_dir, SimpleNamespace(results=())),
                ),
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits.csv"),
                mock.patch("cs_categorize.categorize", return_value=fake_out),
            ):
                reply2 = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "work": str(work),
                        "clean_mode": "video",
                        "categorize": True,
                    },
                )
            self.assertEqual(reply2["exit"], 0)
            self.assertTrue(reply2["warnings"])

            # clean-clips happy (with and without tape; defaults to video+audio) + error.
            with mock.patch(
                "cs_clean_run.clean_clips",
                return_value=(clean_dir, SimpleNamespace(results=())),
            ) as clean_mock:
                self.assertEqual(
                    csa_actions.dispatch(
                        "clean-clips", {"run_dir": str(run_dir), "tape": str(tape)}
                    )["exit"],
                    0,
                )
                self.assertTrue(clean_mock.call_args.args[1].audio)
                self.assertEqual(
                    csa_actions.dispatch("clean-clips", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    0,
                )
            with mock.patch(
                "cs_clean_run.clean_clips", side_effect=UsageError("bad clean")
            ):
                self.assertEqual(
                    csa_actions.dispatch("clean-clips", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    1,
                )

            # categorize-clips happy + error + unreadable doc.
            fake_cat_ok = SimpleNamespace(
                run_dir=cat_dir, records=(SimpleNamespace(ok=True),)
            )
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits.csv"),
                mock.patch("cs_categorize.categorize", return_value=fake_cat_ok),
            ):
                self.assertEqual(
                    csa_actions.dispatch(
                        "categorize-clips",
                        {"run_dir": str(run_dir), "tape": str(tape)},
                    )["exit"],
                    0,
                )
                self.assertEqual(
                    csa_actions.dispatch("categorize-clips", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    0,
                )
            with (
                mock.patch("cd_job.splits_for", return_value=run_dir / "splits.csv"),
                mock.patch("cs_categorize.categorize", return_value=fake_out),
            ):
                self.assertEqual(
                    csa_actions.dispatch(
                        "categorize-clips",
                        {"run_dir": str(run_dir), "tape": str(tape)},
                    )["exit"],
                    0,
                )
                self.assertEqual(
                    csa_actions.dispatch("categorize-clips", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    0,
                )
            with mock.patch(
                "cd_job.splits_for",
                side_effect=csa_stages.cd_job.JobFailed("no splits"),
            ):
                self.assertEqual(
                    csa_actions.dispatch("categorize-clips", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    1,
                )

            # replan-run missing signals, bad min_clip, happy, error.
            bare = work / "tape" / "run-09"
            bare.mkdir(parents=True)
            self.assertEqual(
                csa_actions.dispatch("replan-run", {"run_dir": str(bare)})["exit"], 2
            )
            self.assertEqual(
                csa_actions.dispatch(
                    "replan-run", {"run_dir": str(run_dir), "min_clip": -1}
                )["exit"],
                2,
            )
            new_run = work / "tape" / "run-02"
            with mock.patch("cs_replan.replan", return_value=new_run):
                self.assertEqual(
                    csa_actions.dispatch(
                        "replan-run", {"run_dir": str(run_dir), "min_clip": 1.5}
                    )["exit"],
                    0,
                )
            with mock.patch("cs_replan.replan", side_effect=UsageError("bad sig")):
                self.assertEqual(
                    csa_actions.dispatch("replan-run", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    1,
                )

            # compare-clip video, audio (tape fallback), empty clips dir fallback, error.
            empty_clips_run = work / "tape" / "run-08"
            (empty_clips_run / "clips").mkdir(parents=True)
            cmp_dir = work / "tape" / "compare"
            with mock.patch("cs_compare_cli.compare_clip", return_value=(cmp_dir, ())):
                self.assertEqual(
                    csa_actions.dispatch("compare-clip", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    0,
                )
                self.assertEqual(
                    csa_actions.dispatch(
                        "compare-clip",
                        {"run_dir": str(empty_clips_run), "tape": str(tape)},
                    )["exit"],
                    0,
                )
            with mock.patch(
                "cs_compare_audio_cli.compare_audio_clip", return_value=(cmp_dir, ())
            ):
                self.assertEqual(
                    csa_actions.dispatch(
                        "compare-clip",
                        {"run_dir": str(bare), "tape": str(tape), "audio": True},
                    )["exit"],
                    0,
                )
            with mock.patch(
                "cs_compare_cli.compare_clip", side_effect=UsageError("cmp fail")
            ):
                self.assertEqual(
                    csa_actions.dispatch("compare-clip", {"run_dir": str(run_dir)})[
                        "exit"
                    ],
                    1,
                )

            # keep-outputs happy (retired + non-retired) + error.
            dest = Path(tmp) / "kept"
            fake_kept = SimpleNamespace(
                dest=dest, copied=(object(),), marker=work / ".scratch-done"
            )
            with mock.patch("cs_keep.keep", return_value=fake_kept):
                res_keep = csa_actions.dispatch(
                    "keep-outputs", {"run_dir": str(run_dir), "dest": str(dest)}
                )
            self.assertEqual(res_keep["exit"], 0)
            self.assertIn("retired", str(res_keep["report"]))
            fake_kept_noret = SimpleNamespace(dest=dest, copied=(), marker=None)
            with mock.patch("cs_keep.keep", return_value=fake_kept_noret):
                self.assertEqual(
                    csa_actions.dispatch(
                        "keep-outputs",
                        {"run_dir": str(run_dir), "dest": str(dest), "retire": False},
                    )["exit"],
                    0,
                )
            with mock.patch("cs_keep.keep", side_effect=UsageError("keep fail")):
                self.assertEqual(
                    csa_actions.dispatch(
                        "keep-outputs", {"run_dir": str(run_dir), "dest": str(dest)}
                    )["exit"],
                    1,
                )


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
