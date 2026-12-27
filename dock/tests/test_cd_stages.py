"""Full branch-coverage tests for cd_stages, cd_clean_step, cd_review_tape, and cd_cli."""

from __future__ import annotations

import io
import json
import sys
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - puts dock, camsplit on sys.path
from dock_case import FAKE_CAMSPLIT, SLUG, entry  # noqa: E402 - same

import cd_clean_step  # noqa: E402 - dock/src
import cd_cli  # noqa: E402 - dock/src
import cd_doctor  # noqa: E402 - dock/src
import cd_job  # noqa: E402 - dock/src
import cd_record  # noqa: E402 - dock/src
import cd_review_server  # noqa: E402 - dock/src
import cd_review_tape  # noqa: E402 - dock/src
import cd_route  # noqa: E402 - dock/src
import cd_stages  # noqa: E402 - dock/src
import cs_plan  # noqa: E402 - camsplit src/


class CleanStepAndRouteBranchTest(dock_case.JobCase):
    """Hit every branch of cd_clean_step, cd_route, cd_doctor, cd_review_tape, cd_cli."""

    def test_clean_settings_all_flags_and_invalid_values(self) -> None:
        settings = cd_clean_step.parse_clean_settings(
            "video+audio",
            (
                "--bare-flag",
                "--unknown=ignored",
                "--deinterlace=on",
                "--band-lines=10",
                "--chroma-shift=2",
                "--denoise=none",
                "--crf=21",
                "--preset=slow",
            ),
        )
        self.assertTrue(settings.audio)
        self.assertEqual(settings.deinterlace, "on")
        self.assertEqual(settings.band_lines, 10)
        self.assertEqual(settings.chroma_shift, 2)
        self.assertEqual(settings.denoise, "none")
        self.assertEqual(settings.crf, 21)
        self.assertEqual(settings.preset, "slow")

        clips = self.split_run / "clips"
        clips.mkdir(parents=True)
        (clips / "a.mp4").write_bytes(b"v")
        self.assertIsNone(
            cd_clean_step.reusable_clean_dir(clips, "video", ("--band-lines=bad",))
        )

    def test_route_invalid_resume_scope_and_keep_flags(self) -> None:
        with self.assertRaises(cd_route.UsageError):
            cd_route.route(["--dock-resume-scope", "bogus"], {}, {})
        routed = cd_route.route(
            ["--dock-keep-dest", str(self.root / "dest"), "--dock-no-retire"], {}, {}
        )
        self.assertEqual(routed.keep_dest, self.root / "dest")
        self.assertFalse(routed.keep_retire)

    def test_doctor_empty_open_settings_key_and_review_defaults(self) -> None:
        self.assertIsNone(cd_doctor._record_action("open-settings:"))
        self.assertIsNone(cd_doctor._record_action(None))
        self.assertEqual(
            cd_doctor._record_action("setup-models"),
            {
                "label": "Setup models",
                "kind": "run-global",
                "target": "setup-models",
            },
        )
        self.assertEqual(
            cd_doctor._record_action("open-settings:work"),
            {"label": "Open Settings", "kind": "open-settings", "target": "work"},
        )
        with mock.patch("cd_open.review", return_value=0) as rev_mock:
            code = cd_cli.main(
                [
                    "review",
                    "--item",
                    str(self.tape),
                    "--work",
                    str(self.work),
                    "--whisper-model",
                    "/models/w.bin",
                    "--vad-model",
                    "/models/v.bin",
                    "--ollama-models",
                    "/models/o",
                    "--caption-model",
                    "qwen2.5vl:3b",
                ]
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                rev_mock.call_args.kwargs["global_defaults"],
                {
                    "keep_retire": True,
                    "clean_mode": "video+audio",
                    "work": str(self.work),
                    "whisper_model": "/models/w.bin",
                    "vad_model": "/models/v.bin",
                    "ollama_models": "/models/o",
                    "caption_model": "qwen2.5vl:3b",
                },
            )
        self.assertEqual(
            cd_cli._optional_mode(["--transcript"], "--transcript", "--no-transcript"),
            "require",
        )
        self.assertEqual(
            cd_cli._optional_mode(
                ["--no-transcript"], "--transcript", "--no-transcript"
            ),
            "off",
        )
        self.assertEqual(
            cd_cli._optional_mode([], "--transcript", "--no-transcript"), "auto"
        )
        self.assertEqual(
            cd_cli._global_defaults(cd_route.Routed(None, [], [])),
            {"keep_retire": True, "clean_mode": "video+audio"},
        )

    def test_review_tape_picker_validation_and_server_work_pinning(self) -> None:
        self.assertIsNone(cd_review_tape.validate_picked_tape(Path("bad\x00.mp4")))
        bad_ext = self.root / "note.txt"
        bad_ext.write_text("x", encoding="utf-8", newline="\n")
        self.assertIsNone(cd_review_tape.validate_picked_tape(bad_ext))
        sym = self.root / "link.mp4"
        sym.symlink_to(self.tape)
        self.assertIsNone(cd_review_tape.validate_picked_tape(sym))
        missing = self.root / "missing.mp4"
        self.assertIsNone(cd_review_tape.validate_picked_tape(missing))

        _s1, b1 = cd_review_tape.handle_choose_tape("1", None, lambda: None)
        self.assertEqual(b1["reply"]["exit"], 1)  # type: ignore[index]
        _s2, b2 = cd_review_tape.handle_choose_tape("2", None, lambda: bad_ext)
        self.assertEqual(b2["reply"]["exit"], 2)  # type: ignore[index]
        _s3, b3 = cd_review_tape.handle_choose_tape("3", None, lambda: self.tape)
        self.assertEqual(b3["reply"]["exit"], 0)  # type: ignore[index]

        # Server overwrites client-supplied `work` with server-pinned default.
        fake_dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "w1",
                "action": "replan-run",
                "request": {"run_dir": str(self.split_run), "work": "/evil"},
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults={"work": str(self.work)},
        )
        self.assertEqual(fake_dispatch.call_args.args[1]["work"], str(self.work))


class StandaloneStagesTest(dock_case.JobCase):
    """Full branch coverage of dock/src/cd_stages.py."""

    @staticmethod
    def _valid_plan_json() -> str:
        plan = cs_plan.Plan(
            tape=cs_plan.TapeId("a.mp4", 10, 10.0, "a" * 64),
            slug="a",
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(),
            clips=(cs_plan.PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),),
            tool_version="0.5.1",
            dropped=(),
        )
        return json.dumps(cs_plan.plan_to_doc(plan))

    def _run(
        self,
        cmd: str,
        routed: cd_route.Routed | None = None,
        opener: cd_stages.cd_open.Opener | None = None,
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        seen: list[list[str]] = []
        fn = opener if opener is not None else (lambda argv: seen.append(list(argv)))
        with redirect_stdout(out), redirect_stderr(err):
            code = cd_stages.run_stage(
                cmd,
                self.tape,
                routed if routed is not None else cd_route.Routed(self.work, [], []),
                FAKE_CAMSPLIT,
                sys.executable,
                fn,
            )
        return code, out.getvalue(), err.getvalue()

    def test_work_and_inside_and_latest_run_helpers(self) -> None:
        code, _o, err = self._run("analyze", cd_route.Routed(None, [], []))
        self.assertEqual(code, cd_job.USAGE)
        self.assertIn("not set", err)

        code2, _o2, err2 = self._run(
            "analyze", cd_route.Routed(self.root / "nope", [], [])
        )
        self.assertEqual(code2, cd_job.USAGE)
        self.assertIn("does not exist", err2)

        with self.assertRaises(cd_job.JobFailed):
            cd_stages._inside(self.root / "outside", self.work, "step")

        with self.assertRaises(cd_job.JobFailed):
            cd_stages._latest_run_dir(self.work, self.tape, required_file="plan.json")

        tape_dir = self.work / SLUG
        run_01 = tape_dir / "run-01"
        run_01.mkdir(parents=True)
        (run_01 / "not-a-dir").write_bytes(b"x")
        with self.assertRaises(cd_job.JobFailed):
            cd_stages._latest_run_dir(self.work, self.tape, required_file="plan.json")

        (run_01 / "plan.json").write_text("{}", encoding="utf-8", newline="\n")
        self.assertEqual(
            cd_stages._latest_run_dir(self.work, self.tape, required_file="plan.json"),
            run_01,
        )
        self.assertIsNone(cd_stages._latest_clips_in_run(run_01 / "missing"))
        (run_01 / "clips-bad").mkdir()
        (run_01 / "clips").mkdir()
        (run_01 / "clips-2").mkdir()
        (run_01 / "clips-sym").symlink_to(run_01 / "clips")
        self.assertEqual(cd_stages._latest_clips_in_run(run_01), run_01 / "clips-2")
        (run_01 / "clips-2" / "a.mp4").write_bytes(b"v")

        # Record pointing to a missing file falls through to folder scan.
        cd_record.write_record(
            self.work,
            self.tape,
            {
                "schema": 1,
                "tape": str(self.tape),
                "split_run": f"{SLUG}/run-99",
                "categorize_run": f"{SLUG}/run-99",
                "clips": [],
            },
        )
        self.assertEqual(
            cd_stages._latest_run_dir(self.work, self.tape, required_file="plan.json"),
            run_01,
        )
        # Keep without keep_dest returns USAGE.
        self.assertEqual(self._run("keep")[0], cd_job.USAGE)
        # Compare with empty clips dir falls back to tape directly.
        no_clips_work = self.root / "no-clips-work"
        nc_run = no_clips_work / SLUG / "run-01"
        nc_run.mkdir(parents=True)
        (nc_run / "plan.json").write_text("{}", encoding="utf-8", newline="\n")
        self.script("compare", {"stdout": [f"-> {no_clips_work / 'cmp'}"]})
        self.assertEqual(
            self._run("compare", cd_route.Routed(no_clips_work, [], []))[0], 0
        )
        (nc_run / "clips").mkdir()
        self.assertEqual(
            self._run("compare", cd_route.Routed(no_clips_work, [], []))[0], 0
        )
        (nc_run / "clips" / "clip01.mp4").write_bytes(b"v")
        self.assertEqual(
            self._run("compare", cd_route.Routed(no_clips_work, [], []))[0], 0
        )

        # Record lookup hit path.
        cd_record.write_record(
            self.work,
            self.tape,
            {
                "schema": 1,
                "tape": str(self.tape),
                "split_run": f"{SLUG}/run-01",
                "categorize_run": f"{SLUG}/run-01",
                "clips": [],
            },
        )
        self.assertEqual(
            cd_stages._latest_run_dir(self.work, self.tape, required_file="plan.json"),
            run_01,
        )

    def test_analyze_cut_clean_categorize_replan_compare_keep_happy_and_errors(
        self,
    ) -> None:
        # Analyze failure and missing output line.
        self.script("analyze", {"exit": 1, "stderr": ["boom"]})
        self.assertEqual(self._run("analyze")[0], cd_job.FAILED)
        self.script("analyze", {"exit": 0, "stdout": ["nothing"]})
        self.assertEqual(self._run("analyze")[0], cd_job.FAILED)
        self.script(
            "analyze",
            {
                "stdout": [f"OK {self.tape} -> {self.split_run} (1 clips)"],
                "files": {
                    str(self.split_run / "plan.json"): self._valid_plan_json(),
                    str(self.split_run / "signals.json"): "{}",
                },
            },
        )
        code, out, _err = self._run("analyze")
        self.assertEqual(code, 0)
        self.assertIn("analyzed 1", out)

        # Cut/clean/categorize before clips exist fail cleanly.
        self.assertEqual(self._run("clean")[0], cd_job.FAILED)
        self.assertEqual(self._run("categorize")[0], cd_job.FAILED)

        # Cut failure, missing output, then success.
        self.script("cut", {"exit": 1, "stderr": ["cut-fail"]})
        self.assertEqual(self._run("cut")[0], cd_job.FAILED)
        self.script("cut", {"exit": 0, "stdout": []})
        self.assertEqual(self._run("cut")[0], cd_job.FAILED)
        clips = self.split_run / "clips"
        self.script(
            "cut",
            {
                "stdout": [str(clips)],
                "files": {
                    str(clips / "a_clip01.mp4"): "v",
                    str(self.split_run / "splits.csv"): (
                        "clip,file,start,end,duration,flags,first_stamp\n"
                        "1,clips/a_clip01.mp4,0.000,10.000,10.000,,\n"
                    ),
                },
            },
        )
        code_cut, out_cut, _e = self._run("cut")
        self.assertEqual(code_cut, 0)
        self.assertIn("cut 1", out_cut)

        # Clean success (with valid clean.json so categorize selects it).
        clean_dir = self.split_run / "clean"
        clean_doc = {
            "schema": 2,
            "tool_version": "0.4.0",
            "source": "clips",
            "settings": {},
            "clips": [
                {
                    "file": "a_clip01.mp4",
                    "status": "OK",
                    "reason": None,
                    "idet": None,
                    "deinterlace": None,
                    "filter": None,
                }
            ],
            "skipped": [],
        }
        self.script(
            "clean",
            {
                "stdout": [f"-> {clean_dir}"],
                "files": {
                    str(clean_dir / "a_clip01.mp4"): "c",
                    str(clean_dir / "clean.json"): json.dumps(clean_doc),
                },
            },
        )
        code_cln, out_cln, _e = self._run("clean")
        self.assertEqual(code_cln, 0)
        self.assertIn("cleaned 1", out_cln)

        # Categorize success (picks clean dir automatically).
        self.script("categorize", self.categorized([entry("a_clip01.mp4")]))
        code_cat, out_cat, _e = self._run("categorize")
        self.assertEqual(code_cat, 0, _e)
        self.assertIn("clips 1", out_cat)

        # Replan failure, missing folder, then success.
        self.script("replan", {"exit": 1, "stderr": ["rep-fail"]})
        self.assertEqual(self._run("replan")[0], cd_job.FAILED)
        self.script("replan", {"exit": 0, "stdout": []})
        self.assertEqual(self._run("replan")[0], cd_job.FAILED)
        run_02 = self.work / SLUG / "run-02"
        self.script(
            "replan",
            {
                "stdout": [str(run_02)],
                "files": {str(run_02 / "plan.json"): "{}"},
            },
        )
        code_rep, out_rep, _e = self._run("replan")
        self.assertEqual(code_rep, 0)
        self.assertIn("replanned 1", out_rep)

        # Compare failure, missing output, open error, and success (uses clip).
        self.script("compare", {"exit": 1, "stderr": ["cmp-fail"]})
        self.assertEqual(self._run("compare")[0], cd_job.FAILED)
        self.script("compare", {"exit": 0, "stdout": ["no arrow"]})
        self.assertEqual(self._run("compare")[0], cd_job.FAILED)
        comp = self.work / SLUG / "compare"
        self.script(
            "compare",
            {
                "stdout": [f"-> {comp}"],
                "files": {str(comp / "compare.html"): "<html></html>"},
            },
        )

        def _boom(_argv: Sequence[str]) -> None:
            raise OSError("no opener")

        self.assertEqual(self._run("compare", opener=_boom)[0], cd_job.FAILED)
        code_cmp, out_cmp, _e = self._run("compare")
        self.assertEqual(code_cmp, 0)
        self.assertIn("compared 1", out_cmp)

        # Compare fallback when no run folder exists uses tape directly.
        other_work = self.root / "other-work"
        other_work.mkdir()
        self.script("compare", {"stdout": [f"-> {other_work / 'cmp'}"]})
        self.assertEqual(
            self._run("compare-audio", cd_route.Routed(other_work, [], []))[0], 0
        )

        # Keep missing record, keep failure, keep success with --no-retire.
        dest = self.root / "kept"
        self.assertEqual(
            self._run("keep", cd_route.Routed(other_work, [], [], keep_dest=dest))[0],
            cd_job.FAILED,
        )
        bad_work = self.root / "bad-work"
        bad_work.mkdir()
        cd_record.write_record(
            bad_work,
            self.tape,
            {
                "schema": 1,
                "tape": str(self.tape),
                "split_run": "../escape",
                "categorize_run": "../escape",
                "clips": [],
            },
        )
        self.assertEqual(
            self._run("keep", cd_route.Routed(bad_work, [], [], keep_dest=dest))[0],
            cd_job.FAILED,
        )
        self.script("keep", {"exit": 1, "stderr": ["keep-fail"]})
        self.assertEqual(
            self._run("keep", cd_route.Routed(self.work, [], [], keep_dest=dest))[0],
            cd_job.FAILED,
        )
        self.script("keep", {"stdout": ["OK a.mp4 -> kept/a.mp4"]})
        code_keep, out_keep, _e = self._run(
            "keep",
            cd_route.Routed(self.work, [], [], keep_dest=dest, keep_retire=False),
        )
        self.assertEqual(code_keep, 0)
        self.assertIn("kept 1", out_keep)
        self.assertIn("--no-retire", self.calls()[-1])

        # Interrupt handling returns 130.
        with mock.patch.object(cd_job, "run_child", side_effect=cd_job.Stopped):
            self.assertEqual(self._run("analyze")[0], cd_job.STOPPED)

    def test_categorize_refuses_incomplete_clean_and_allows_absent_clean(self) -> None:
        run = self.split_run
        clips = run / "clips"
        clips.mkdir(parents=True)
        (run / "plan.json").write_text(
            self._valid_plan_json(), encoding="utf-8", newline="\n"
        )
        (clips / "a_clip01.mp4").write_bytes(b"v")
        (run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/a_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        self.script("categorize", self.categorized([entry("a_clip01.mp4")]))
        self.assertEqual(self._run("categorize")[0], 0)
        (run / "clean").mkdir()
        code_bad, _out_bad, err_bad = self._run("categorize")
        self.assertEqual(code_bad, cd_job.FAILED)
        self.assertIn("re-run Clean", err_bad)


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
