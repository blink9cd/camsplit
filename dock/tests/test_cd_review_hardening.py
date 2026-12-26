"""Regression tests for review server, routing, and stage hardening in dock/src modules."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - puts dock, camsplit, and dock_kit on sys.path
from dock_case import FAKE_CAMSPLIT, SLUG, entry  # noqa: E402 - same

sys.path.insert(0, str(dock_case.DOCK))

import camsplit  # noqa: E402 - on sys.path through dock_case
import cd_clean_step  # noqa: E402 - dock/src
import cd_cli  # noqa: E402 - dock/src
import cd_doctor  # noqa: E402 - dock/src
import cd_record  # noqa: E402 - dock/src
import cd_review_server  # noqa: E402 - dock/src
import cd_route  # noqa: E402 - dock/src
import cd_setup_models  # noqa: E402 - dock/src
import cd_stages  # noqa: E402 - dock/src
import cs_clean_record  # noqa: E402 - camsplit src/
import cs_plan  # noqa: E402 - camsplit src/
import dock  # noqa: E402, F401 - puts dock_kit on sys.path
import dk_global_record  # noqa: E402 - dock_kit src/


def _write_valid_plan(run_dir: Path, slug: str = "a") -> None:
    """Write a valid schema plan.json matching clip 1 (`{slug}_clip01.mp4`)."""
    doc = cs_plan.plan_to_doc(
        cs_plan.Plan(
            tape=cs_plan.TapeId("a.mp4", 10, 10.0, "a" * 64),
            slug=slug,
            stamp_box=None,
            settings={},
            boundaries=(),
            rejected=(),
            clips=(cs_plan.PlanClip(1, 0.0, 10.0, (), None, 0.0, 0.0),),
            tool_version="0.4.0",
            dropped=(),
        )
    )
    (run_dir / "plan.json").write_text(json.dumps(doc), encoding="utf-8", newline="\n")


def _write_clean_record(
    clean_dir: Path,
    source: str,
    files: list[tuple[str, str]],
    *,
    schema: int = cs_clean_record.SCHEMA,
) -> None:
    """Write a minimal clean.json for *clean_dir*."""
    clean_dir.mkdir(parents=True, exist_ok=True)
    for name, status in files:
        if status == "OK":
            (clean_dir / name).write_bytes(b"cleaned")
    doc = {
        "schema": schema,
        "tool_version": "0.4.0",
        "source": source,
        "settings": {},
        "clips": [
            {
                "file": name,
                "status": status,
                "reason": None if status == "OK" else "fail",
                "idet": None,
                "deinterlace": None,
                "filter": None,
            }
            for name, status in files
        ],
        "skipped": [],
    }
    (clean_dir / "clean.json").write_text(
        json.dumps(doc), encoding="utf-8", newline="\n"
    )


class DockReviewHardeningTest(dock_case.JobCase):
    """Covers stale clean fallbacks, replan allowlists, server pinning, and stage edge cases."""

    def _run_stage(
        self,
        cmd: str,
        routed: cd_route.Routed,
        tape: Path | None = None,
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cd_stages.run_stage(
                cmd,
                tape if tape is not None else self.tape,
                routed,
                FAKE_CAMSPLIT,
                sys.executable,
                lambda _argv: None,
            )
        return code, out.getvalue(), err.getvalue()

    def test_stale_clean_dir_falls_back_to_latest_clips(self) -> None:
        clips_1 = self.split_run / "clips"
        clips_1.mkdir(parents=True)
        (clips_1 / "a_clip01.mp4").write_bytes(b"v1")
        clips_2 = self.split_run / "clips-2"
        clips_2.mkdir(parents=True)
        (clips_2 / "a_clip01.mp4").write_bytes(b"v2")
        _write_valid_plan(self.split_run)
        (self.split_run / "splits-2.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips-2/a_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        # Stale clean/ belongs to `clips`, not `clips-2`.
        _write_clean_record(self.split_run / "clean", "clips", [("a_clip01.mp4", "OK")])
        self.assertIsNone(cd_clean_step.latest_clean_for_clips(clips_2))

        self.script("categorize", self.categorized([entry("a_clip01.mp4")]))
        code, _out, err = self._run_stage(
            "categorize", cd_route.Routed(self.work, [], [])
        )
        self.assertEqual(code, 0, err)
        argv = self.calls()[-1]
        self.assertEqual(argv[argv.index("--clips-dir") + 1], str(clips_2))

        # Matching clean-2 with wrong schema or FAIL row is also rejected.
        _write_clean_record(
            self.split_run / "clean-2", "clips-2", [("a_clip01.mp4", "OK")], schema=999
        )
        self.assertIsNone(cd_clean_step.latest_clean_for_clips(clips_2))
        _write_clean_record(
            self.split_run / "clean-3", "clips-2", [("a_clip01.mp4", "FAIL")]
        )
        self.assertIsNone(cd_clean_step.latest_clean_for_clips(clips_2))
        empty = self.split_run / "clips-3"
        empty.mkdir()
        self.assertIsNone(cd_clean_step.latest_clean_for_clips(empty))
        empty.rmdir()

        # Matching valid clean-4 is selected.
        clean_4 = self.split_run / "clean-4"
        _write_clean_record(clean_4, "clips-2", [("a_clip01.mp4", "OK")])
        self.assertEqual(cd_clean_step.latest_clean_for_clips(clips_2), clean_4)
        code2, _out2, err2 = self._run_stage(
            "categorize", cd_route.Routed(self.work, [], [])
        )
        self.assertEqual(code2, 0, err2)
        argv2 = self.calls()[-1]
        self.assertEqual(argv2[argv2.index("--clips-dir") + 1], str(clean_4))

    def test_replan_uses_subparser_allowlist(self) -> None:
        self.split_run.mkdir(parents=True, exist_ok=True)
        (self.split_run / "signals.json").write_text(
            "{}", encoding="utf-8", newline="\n"
        )
        run_02 = self.work / SLUG / "run-02"
        self.script(
            "replan",
            {"stdout": [str(run_02)], "files": {str(run_02 / "plan.json"): "{}"}},
        )
        routed = cd_route.Routed(
            self.work,
            [
                "--cut-merge=0.5",
                "--min-clip=3.0",
                "--black-y-max=16",
                "--cut-detector=adaptive",
                "--crf=18",
                "--resume",
            ],
            [],
        )
        allowed = cd_route.replan_options(camsplit.build_parser())
        self.assertIn("--cut-merge", allowed)
        self.assertNotIn("--black-y-max", allowed)
        self.assertNotIn("--signals", allowed)
        self.assertNotIn("--work", allowed)
        code, _out, err = self._run_stage("replan", routed)
        self.assertEqual(code, 0, err)
        argv = self.calls()[-1]
        self.assertIn("--cut-merge=0.5", argv)
        self.assertIn("--min-clip=3.0", argv)
        self.assertNotIn("--black-y-max=16", argv)
        self.assertNotIn("--cut-detector=adaptive", argv)
        self.assertNotIn("--crf=18", argv)
        self.assertNotIn("--resume", argv)

    def test_server_forwards_models_pins_work_and_keep_dest(self) -> None:
        defaults: dict[str, str] = {
            "work": str(self.work),
            "whisper_model": "/models/w.bin",
            "vad_model": "/models/v.bin",
            "ollama_models": "/models/o",
            "caption_model": "qwen2.5vl:3b",
            "keep_dest": str(self.root / "kept"),
        }
        fake_dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        for act, req in (
            ("cut-plan", {"run_dir": str(self.split_run), "tape": str(self.tape)}),
            ("categorize-clips", {"run_dir": str(self.split_run)}),
        ):
            fake_dispatch.reset_mock()
            status, _body = cd_review_server.handle_action(
                token="t",
                given_token="t",
                payload={"id": "1", "action": act, "request": req},
                dispatcher=fake_dispatch,
                run_dir=self.split_run,
                tape=self.tape,
                global_defaults=defaults,
            )
            self.assertEqual(status, 200)
            forwarded = fake_dispatch.call_args.args[1]
            self.assertEqual(forwarded["work"], str(self.work))
            self.assertEqual(forwarded["whisper_model"], "/models/w.bin")
            self.assertEqual(forwarded["vad_model"], "/models/v.bin")
            self.assertEqual(forwarded["ollama_models"], "/models/o")
            self.assertEqual(forwarded["caption_model"], "qwen2.5vl:3b")

        # load-run must NOT receive injected work/model keys.
        fake_dispatch.reset_mock()
        cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "2",
                "action": "load-run",
                "request": {"run_dir": str(self.split_run)},
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults=defaults,
        )
        self.assertEqual(
            fake_dispatch.call_args.args[1], {"run_dir": str(self.split_run)}
        )

        # Partial model defaults only forward the keys actually set.
        fake_dispatch.reset_mock()
        cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "2b",
                "action": "categorize-clips",
                "request": {"run_dir": str(self.split_run)},
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults={"work": str(self.work), "whisper_model": "/w.bin"},
        )
        self.assertEqual(
            fake_dispatch.call_args.args[1],
            {
                "run_dir": str(self.split_run),
                "work": str(self.work),
                "whisper_model": "/w.bin",
            },
        )

        # keep-outputs pins work and keep_dest; inject_meta emits keep_dest meta.
        fake_dispatch.reset_mock()
        cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "3",
                "action": "keep-outputs",
                "request": {"run_dir": str(self.split_run), "dest": "/evil"},
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults=defaults,
        )
        self.assertEqual(
            fake_dispatch.call_args.args[1]["dest"], str(self.root / "kept")
        )
        self.assertEqual(fake_dispatch.call_args.args[1]["work"], str(self.work))

        page = cd_review_server.inject_meta(
            "<html><head></head></html>",
            token="t",
            run_dir=self.split_run,
            tape=self.tape,
            keep_dest=str(self.root / 'keep"dir'),
        )
        self.assertIn(
            'name="camsplit-review-keep-dest"',
            page,
        )
        self.assertIn("&quot;", page)

        routed = cd_route.Routed(self.work, [], [], keep_dest=self.root / "kept")
        self.assertEqual(
            cd_cli._global_defaults(routed)["keep_dest"],
            str(self.root / "kept"),
        )

    def test_sanitize_line_and_512kib_cap_and_nonempty_name(self) -> None:
        raw = "hello\u2028world\u2029!\ud800end"
        cleaned = cd_doctor.sanitize_line(raw)
        self.assertNotIn("\u2028", cleaned)
        self.assertNotIn("\u2029", cleaned)
        self.assertNotIn("\ud800", cleaned)
        self.assertEqual(cleaned, "hello world ! end")

        # Empty label falls back to non-empty name; record stays valid under dk_global_record.
        checks = [
            cd_doctor.CheckResult(
                id="chk-1", label="\u2028\u2029", status="ok", detail="ok"
            )
        ]
        line = cd_doctor.format_global_record(checks)
        parsed = dk_global_record.parse_global_record(
            line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        )
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["items"][0]["name"], "chk-1")  # type: ignore[index]

        # Build 500 items whose JSON-escaped UTF-8 exceeds 512 KiB.
        huge_detail = "\u2603" * 900  # 5,400 ASCII bytes per item when escaped
        huge_checks = [
            cd_doctor.CheckResult(
                id=f"c{i}", label=f"Check {i}", status="warn", detail=huge_detail
            )
            for i in range(500)
        ]
        huge_line = cd_doctor.format_global_record(huge_checks)
        payload = huge_line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        self.assertLessEqual(
            len(payload.encode("utf-8")), dk_global_record.MAX_GLOBAL_RECORD_BYTES
        )
        parsed_huge = dk_global_record.parse_global_record(payload)
        self.assertIsNotNone(parsed_huge)
        assert parsed_huge is not None
        self.assertEqual(
            parsed_huge["items"][-1]["badge"],  # type: ignore[index]
            "truncated",
        )

        # Same cap applies to cd_setup_models.format_global_record.
        huge_results = [
            cd_setup_models.SetupResult(f"m{i}", "failed", huge_detail)
            for i in range(500)
        ]
        s_line = cd_setup_models.format_global_record(huge_results)
        s_payload = s_line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        self.assertLessEqual(
            len(s_payload.encode("utf-8")), dk_global_record.MAX_GLOBAL_RECORD_BYTES
        )
        self.assertIsNotNone(dk_global_record.parse_global_record(s_payload))

    def test_setup_models_offers_open_settings_for_bad_caption_and_collision(
        self,
    ) -> None:
        models = self.root / "models"
        models.mkdir()
        seams = cd_setup_models.SetupSeams(
            models_dir=lambda: models,
            download=lambda _s, _d: None,
            which=lambda _n: "/bin/ollama",
            ollama_pull=lambda _d, _m: (0, "ok"),
        )
        shared = self.root / "same.bin"
        _code, results = cd_setup_models.run_setup_models(
            whisper_model=shared,
            vad_model=shared,
            caption_model="qwen:cloud",
            seams=seams,
            stream=io.StringIO(),
        )
        line = cd_setup_models.format_global_record(results)
        parsed = dk_global_record.parse_global_record(
            line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        )
        assert parsed is not None
        items = parsed["items"]
        assert isinstance(items, list)
        self.assertEqual(
            items[0]["action"],
            {
                "label": "Open Settings",
                "kind": "open-settings",
                "target": "whisper_model",
            },
        )
        self.assertEqual(
            items[-1]["action"],
            {
                "label": "Open Settings",
                "kind": "open-settings",
                "target": "caption_model",
            },
        )

    def test_analyze_preserves_parentheses_in_path(self) -> None:
        paren_work = self.root / "Family (1998)"
        paren_run = paren_work / SLUG / "run-01"
        paren_run.mkdir(parents=True)
        (paren_run / "plan.json").write_text("{}", encoding="utf-8", newline="\n")
        self.script(
            "analyze",
            {"stdout": [f"OK {self.tape} -> {paren_run} (3 clips)"]},
        )
        code, out, err = self._run_stage("analyze", cd_route.Routed(paren_work, [], []))
        self.assertEqual(code, 0, err)
        self.assertIn("analyzed 1", out)
        rec = cd_record.latest_record(paren_work, self.tape)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["split_run"], f"{SLUG}/run-01")

    def test_standalone_analyze_and_categorize_apply_resume_scope(self) -> None:
        self.split_run.mkdir(parents=True, exist_ok=True)
        self.script(
            "analyze",
            {"stdout": [f"OK {self.tape} -> {self.split_run} (1 clips)"]},
        )
        code_a, _o, err_a = self._run_stage(
            "analyze",
            cd_route.Routed(
                self.work, ["--resume"], ["--resume"], resume_scope="categorize"
            ),
        )
        self.assertEqual(code_a, 0, err_a)
        self.assertNotIn("--resume", self.calls()[-1])

        clips = self.split_run / "clips"
        clips.mkdir()
        (clips / "a_clip01.mp4").write_bytes(b"v")
        _write_valid_plan(self.split_run)
        (self.split_run / "splits.csv").write_text(
            "clip,file,start,end,duration,flags,first_stamp\n"
            "1,clips/a_clip01.mp4,0.000,10.000,10.000,,\n",
            encoding="utf-8",
            newline="\n",
        )
        self.script("categorize", self.categorized([entry("a_clip01.mp4")]))
        code_c, _o2, err_c = self._run_stage(
            "categorize",
            cd_route.Routed(
                self.work, ["--resume"], ["--resume"], resume_scope="split"
            ),
        )
        self.assertEqual(code_c, 0, err_c)
        self.assertNotIn("--resume", self.calls()[-1])


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
