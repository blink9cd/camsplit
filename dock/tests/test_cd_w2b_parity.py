"""Red-first tests for Dock Wave 2B GUI/CLI parity (CAM-P01 to CAM-P10)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402 - puts dock, camsplit, and dock_kit on sys.path
from dock_case import FAKE_CAMSPLIT, entry  # noqa: E402 - same

sys.path.insert(0, str(dock_case.DOCK))

import camsplit  # noqa: E402 - on sys.path through dock_case
import cd_cli  # noqa: E402 - on sys.path through dock_case
import cd_doctor  # noqa: E402 - on sys.path through dock_case
import cd_job  # noqa: E402 - on sys.path through dock_case
import cd_review_server  # noqa: E402 - on sys.path through dock_case
import cd_route  # noqa: E402 - on sys.path through dock_case
import cd_setup_models  # noqa: E402 - on sys.path through dock_case
import dock  # noqa: E402 - on sys.path through dock_case
import dk_global_record  # noqa: E402 - on sys.path through dock
import dk_manifest  # noqa: E402 - on sys.path through dock


class ManifestParityTest(unittest.TestCase):
    """camsplit.dock.json satisfies CAM-P01, CAM-P04, CAM-P05, CAM-P07, CAM-P10."""

    def test_global_actions_exempt_and_run_has_again_label(self) -> None:
        manifest = dk_manifest.load_manifest(dock.MANIFEST)
        self.assertEqual(manifest.actions["run"].again_label, "Split again")
        self.assertIs(manifest.actions["doctor"].requires_setting, False)
        self.assertIs(manifest.actions["setup-models"].requires_setting, False)
        for name in (
            "analyze",
            "cut",
            "clean",
            "categorize",
            "replan",
            "compare",
            "compare-audio",
            "keep",
        ):
            self.assertIn(name, manifest.actions, f"missing action {name}")

    def test_clean_keep_and_resume_scope_settings_declared(self) -> None:
        raw = json.loads(dock.MANIFEST.read_text(encoding="utf-8"))
        keys = {item["key"] for item in raw["settings"]}
        for required in (
            "clean_deinterlace",
            "clean_band_lines",
            "clean_chroma_shift",
            "clean_denoise",
            "keep_dest",
            "keep_no_retire",
            "resume_scope",
        ):
            self.assertIn(required, keys)
        self.assertIn("Clean", raw["collapsed_groups"])


class GlobalRecordAndDoctorTest(unittest.TestCase):
    """CAM-P01, CAM-P03, CAM-P10: schema-1 records, off/require modes, fix actions."""

    def test_doctor_emits_schema1_record_and_respects_off_and_require(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            seams = cd_doctor.DoctorSeams(
                find_spec=lambda _n: object(),
                which=lambda n: None if n in ("whisper-cli", "ollama") else f"/bin/{n}",
                models_dir=lambda: models,
                ollama_has_model=lambda _d, _m: False,
            )
            # When both optional stages are off, zero warnings are emitted.
            code_off, checks_off = cd_doctor.run_doctor(
                work=root / "missing-work",
                transcript_mode="off",
                scene_mode="off",
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code_off, 1)
            self.assertEqual(sum(1 for c in checks_off if c.status == "warn"), 0)
            by_id = {c.id: c for c in checks_off}
            self.assertEqual(by_id["work"].fix_action, "open-settings:work")
            line = cd_doctor.format_global_record(checks_off)
            self.assertTrue(line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX))
            parsed = dk_global_record.parse_global_record(
                line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
            )
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed["schema"], 1)

            # When required, missing whisper-cli/models become fail.
            code_req, checks_req = cd_doctor.run_doctor(
                transcript_mode="require",
                scene_mode="require",
                seams=seams,
                stream=io.StringIO(),
            )
            self.assertEqual(code_req, 1)
            req_by_id = {c.id: c for c in checks_req}
            self.assertEqual(req_by_id["bin-whisper-cli"].status, "fail")
            self.assertEqual(req_by_id["bin-ollama"].status, "fail")

    def test_setup_models_emits_schema1_record(self) -> None:
        results = [
            cd_setup_models.SetupResult("m.bin", "downloaded", "verified SHA-256"),
            cd_setup_models.SetupResult("qwen2.5vl:3b", "skipped", "ollama absent"),
            cd_setup_models.SetupResult("vad.bin", "failed", "checksum mismatch"),
        ]
        line = cd_setup_models.format_global_record(results)
        self.assertTrue(line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX))
        parsed = dk_global_record.parse_global_record(
            line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        )
        self.assertIsNotNone(parsed)
        assert parsed is not None
        items = parsed["items"]
        assert isinstance(items, list)
        self.assertEqual([i["status"] for i in items], ["ok", "info", "fail"])

    def test_cli_global_commands_print_dock_record_line(self) -> None:
        fake_check = cd_doctor.CheckResult("bin-ffmpeg", "ffmpeg", "ok", "/bin/ffmpeg")
        out = io.StringIO()
        with (
            mock.patch("cd_doctor.run_doctor", return_value=(0, [fake_check])),
            redirect_stdout(out),
        ):
            code = cd_cli.main(["doctor", "--no-transcript", "--no-scene"])
        self.assertEqual(code, 0)
        self.assertIn("dock-record: ", out.getvalue())


class RouteAndJobParityTest(dock_case.JobCase):
    """CAM-P05 & CAM-P10: clean options + crf/preset forwarding + resume scope."""

    def test_route_forwards_clean_options_and_encoding_crf_preset(self) -> None:
        parser = camsplit.build_parser()
        routed = cd_route.route(
            [
                "--dock-clean",
                "video+audio",
                "--dock-deinterlace",
                "on",
                "--dock-band-lines",
                "12",
                "--dock-chroma-shift",
                "2",
                "--dock-denoise",
                "none",
                "--crf",
                "21",
                "--preset",
                "slow",
                "--dock-resume-scope",
                "split",
                "--resume",
            ],
            *cd_route.command_tables(parser),
        )
        self.assertEqual(routed.clean, "video+audio")
        self.assertEqual(
            routed.clean_args,
            (
                "--deinterlace=on",
                "--band-lines=12",
                "--chroma-shift=2",
                "--denoise=none",
                "--crf=21",
                "--preset=slow",
            ),
        )
        self.assertEqual(routed.resume_scope, "split")

    def test_run_job_passes_clean_args_and_decouples_resume(self) -> None:
        cleaned = self.split_run / "clean"
        self.script("split", self.cut())
        self.script(
            "clean",
            {"stdout": [f"-> {cleaned}"], "files": {str(cleaned / "a.mp4"): "v"}},
        )
        self.script("categorize", self.categorized([entry("a.mp4")]))
        routed = cd_route.Routed(
            self.work,
            ["--resume", "--crf=22", "--preset=fast"],
            ["--resume"],
            clean="video",
            clean_args=("--denoise=none", "--crf=22", "--preset=fast"),
            resume_scope="split",
        )
        outcome = self.job(routed)
        self.assertEqual(outcome.code, 0, outcome.err)
        calls = self.calls()
        self.assertEqual([c[0] for c in calls], ["split", "clean", "categorize"])
        self.assertIn("--resume", calls[0])
        self.assertNotIn("--resume", calls[2])
        for opt in ("--denoise=none", "--crf=22", "--preset=fast"):
            self.assertIn(opt, calls[1])


class StagesAndReviewServerTest(dock_case.JobCase):
    """CAM-P04, CAM-P08, CAM-P09: standalone Dock stages + loopback picker/defaults."""

    def test_analyze_cut_replan_compare_keep_via_cd_cli(self) -> None:
        opened: list[list[str]] = []
        self.script(
            "analyze",
            {
                "stdout": [f"OK {self.tape} -> {self.split_run} (1 clips)"],
                "files": {
                    str(self.split_run / "plan.json"): "{}",
                    str(self.split_run / "signals.json"): "{}",
                },
            },
        )
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cd_cli.main(
                ["analyze", "--item", str(self.tape), "--work", str(self.work)],
                camsplit_py=FAKE_CAMSPLIT,
                python=sys.executable,
                opener=lambda argv: opened.append(list(argv)),
            )
        self.assertEqual(code, 0)
        self.assertIn("analyzed 1", out.getvalue())

        # Standalone compare-audio passes --audio and opens compare.html.
        comp_dir = self.work / dock_case.SLUG / "compare"
        self.script(
            "compare",
            {
                "stdout": [f"-> {comp_dir}"],
                "files": {str(comp_dir / "compare.html"): "<html></html>"},
            },
        )
        out2 = io.StringIO()
        with redirect_stdout(out2), redirect_stderr(io.StringIO()):
            code2 = cd_cli.main(
                ["compare-audio", "--item", str(self.tape), "--work", str(self.work)],
                camsplit_py=FAKE_CAMSPLIT,
                python=sys.executable,
                opener=lambda argv: opened.append(list(argv)),
            )
        self.assertEqual(code2, 0)
        self.assertIn("--audio", self.calls()[-1])
        self.assertIn("compared 1", out2.getvalue())

        # Keep refuses when --dock-keep-dest is unset.
        err3 = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err3):
            code3 = cd_cli.main(
                ["keep", "--item", str(self.tape), "--work", str(self.work)],
                camsplit_py=FAKE_CAMSPLIT,
                python=sys.executable,
            )
        self.assertEqual(code3, cd_job.USAGE)

    def test_review_server_passes_pinned_global_defaults_and_choose_tape(self) -> None:
        fake_dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        defaults = {
            "work": str(self.work),
            "whisper_model": "/models/w.bin",
            "vad_model": "/models/v.bin",
            "ollama_models": "/models/ollama",
            "caption_model": "qwen2.5vl:3b",
        }
        new_tape = self.root / "moved.mp4"
        new_tape.write_bytes(b"video")
        holder = [self.tape]
        status, body = cd_review_server.handle_action(
            token="tok",
            given_token="tok",
            payload={
                "id": "r-1",
                "action": "doctor",
                "request": {"work": "/attacker"},
            },
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults=defaults,
            session_tape=holder,
            tape_picker=lambda: new_tape,
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        fake_dispatch.assert_called_once_with("doctor", defaults)

        # choose-tape updates the server-pinned session tape.
        status2, body2 = cd_review_server.handle_action(
            token="tok",
            given_token="tok",
            payload={"id": "r-2", "action": "choose-tape", "request": {}},
            dispatcher=fake_dispatch,
            run_dir=self.split_run,
            tape=self.tape,
            global_defaults=defaults,
            session_tape=holder,
            tape_picker=lambda: new_tape,
        )
        self.assertEqual(status2, 200)
        self.assertTrue(body2["ok"])
        self.assertEqual(holder[0], new_tape.resolve())


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
