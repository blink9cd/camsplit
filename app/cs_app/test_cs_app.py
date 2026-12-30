"""Tests for cs_app: PageAppLive backend actions for cut review, cut, doctor, and setup-models."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_PROJECT = _HERE.parents[1]
sys.path[:0] = [
    str(_HERE),
    str(_HERE / "src"),
    str(_PROJECT / "src"),
    str(_PROJECT / "dock" / "src"),
]

import cs_app  # noqa: E402 - beside this file
import cs_plan  # noqa: E402 - camsplit src/
import csa_actions  # noqa: E402 - cs_app src/
from cs_plan import Plan, PlanClip, TapeId  # noqa: E402 - same
from cs_types import Boundary, Rejected  # noqa: E402 - same


def _write_plan(run_dir: Path) -> Path:
    """Write a minimal valid plan.json into *run_dir*."""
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
        tool_version="0.3.0",
        dropped=(),
    )
    path = run_dir / "plan.json"
    cs_plan.save_plan(path, plan)
    return path


def _invoke(action: str, body: dict[str, object]) -> dict[str, object]:
    """Run cs_app.main on a temporary request file and parse its JSON reply."""
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "request.json"
        req.write_text(json.dumps(body), encoding="utf-8", newline="\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cs_app.main(["--action", action, "--request", str(req)])
        assert code == 0
        reply = json.loads(buf.getvalue())
        assert isinstance(reply, dict)
        return reply


class BackendActionsTest(unittest.TestCase):
    """End-to-end tests of every cs_app backend action and validation guard."""

    def test_load_run_and_update_plan_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            run_dir.mkdir()
            _write_plan(run_dir)
            reply = _invoke("load-run", {"run_dir": str(run_dir)})
            self.assertEqual(reply["schema"], 1)
            self.assertEqual(reply["exit"], 0)
            result = reply["result"]
            assert isinstance(result, dict)
            self.assertEqual(result["slug"], "tape")
            self.assertEqual(len(result["clips"]), 2)

            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"B1-IMG")
            (thumbs / "r01_before.jpg").write_bytes(b"REJ1-IMG")

            edited = _invoke(
                "update-plan",
                {
                    "run_dir": str(run_dir),
                    "delete_indices": [],
                    "toggle_indices": [0],
                    "promote_indices": [0],
                },
            )
            self.assertEqual(edited["schema"], 1)
            self.assertEqual(edited["exit"], 0)
            edited_res = edited["result"]
            assert isinstance(edited_res, dict)
            self.assertEqual(len(edited_res["clips"]), 2)
            self.assertTrue((run_dir / "report.html").is_file())
            # Verify thumbnails remapped cleanly.
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"REJ1-IMG")
            self.assertEqual((thumbs / "r01_before.jpg").read_bytes(), b"B1-IMG")

    def test_update_plan_saves_plan_before_mutating_thumbs(self) -> None:
        from cs_errors import UsageError

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            run_dir.mkdir()
            _write_plan(run_dir)
            thumbs = run_dir / "thumbs"
            thumbs.mkdir()
            (thumbs / "b01_before.jpg").write_bytes(b"B1-IMG")
            (thumbs / "r01_before.jpg").write_bytes(b"REJ1-IMG")

            # If save_plan_atomic fails, thumbnails must remain completely untouched.
            with mock.patch(
                "cs_review.save_plan_atomic", side_effect=UsageError("write refused")
            ):
                failed = _invoke(
                    "update-plan",
                    {
                        "run_dir": str(run_dir),
                        "delete_indices": [0],
                        "toggle_indices": [],
                        "promote_indices": [],
                    },
                )
            self.assertEqual(failed["exit"], 2)
            self.assertEqual((thumbs / "b01_before.jpg").read_bytes(), b"B1-IMG")
            self.assertEqual((thumbs / "r01_before.jpg").read_bytes(), b"REJ1-IMG")

            # If plan save succeeds but thumbnail remapping fails, plan is saved and warning recorded.
            with mock.patch(
                "cs_review.remap_thumbnails_atomic",
                side_effect=OSError("thumbs read-only"),
            ):
                warned = _invoke(
                    "update-plan",
                    {
                        "run_dir": str(run_dir),
                        "delete_indices": [0],
                        "toggle_indices": [],
                        "promote_indices": [],
                    },
                )
            self.assertEqual(warned["exit"], 0)
            warnings = warned["warnings"]
            assert isinstance(warnings, list)
            self.assertTrue(warnings)
            self.assertIn("thumbnails", warnings[0])
            reloaded = cs_plan.load_plan(run_dir / "plan.json")
            self.assertEqual(reloaded.boundaries, ())

    def test_cut_plan_invokes_cut_tape_with_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-01"
            run_dir.mkdir()
            _write_plan(run_dir)
            tape = Path(tmp) / "tape.mp4"
            tape.write_bytes(b"video")
            clips_dir = run_dir / "clips"
            clips_dir.mkdir()
            (clips_dir / "tape_clip01.mp4").write_bytes(b"c1")
            (clips_dir / "tape_clip02.part.mp4").write_bytes(b"partial")
            (clips_dir / "subdir.mp4").mkdir()
            with mock.patch("cs_cut.cut_tape", return_value=clips_dir) as cut_mock:
                reply = _invoke(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(tape),
                        "crf": 20,
                        "preset": "fast",
                        "audio_bitrate": "128k",
                        "clean_mode": "off",
                    },
                )
            self.assertEqual(reply["exit"], 0)
            cut_mock.assert_called_once()
            result = reply["result"]
            assert isinstance(result, dict)
            self.assertEqual(result["clips_dir"], str(clips_dir))
            self.assertEqual(result["clip_count"], 1)

    def test_doctor_and_setup_models_actions(self) -> None:
        import cd_doctor
        import cd_setup_models

        fake_checks = [
            cd_doctor.CheckResult("bin-ffmpeg", "ffmpeg", "ok", "/bin/ffmpeg")
        ]
        with mock.patch("cd_doctor.run_doctor", return_value=(0, fake_checks)):
            reply = _invoke("doctor", {})
        self.assertEqual(reply["exit"], 0)
        res = reply["result"]
        assert isinstance(res, dict)
        self.assertIs(res["ok"], True)
        self.assertEqual(len(res["checks"]), 1)

        fake_models = [cd_setup_models.SetupResult("m.bin", "present", "ok")]
        with mock.patch(
            "cd_setup_models.run_setup_models", return_value=(0, fake_models)
        ) as setup_mock:
            reply2 = _invoke(
                "setup-models",
                {"whisper_model": "/tmp/w.bin", "vad_model": "/tmp/v.bin"},
            )
            self.assertEqual(
                setup_mock.call_args.kwargs["whisper_model"], Path("/tmp/w.bin")
            )
            self.assertEqual(
                setup_mock.call_args.kwargs["vad_model"], Path("/tmp/v.bin")
            )
        self.assertEqual(reply2["exit"], 0)
        res2 = reply2["result"]
        assert isinstance(res2, dict)
        self.assertIs(res2["ok"], True)
        self.assertEqual(res2["ready"], 1)

    def test_validation_rejects_bad_requests(self) -> None:
        self.assertEqual(_invoke("load-run", {"bad": 1})["exit"], 2)
        self.assertEqual(_invoke("load-run", {"run_dir": 123})["exit"], 2)
        self.assertEqual(
            _invoke("load-run", {"run_dir": "/nonexistent-cs-run"})["exit"], 2
        )
        self.assertEqual(
            _invoke("update-plan", {"run_dir": "/nope", "delete_indices": "bad"})[
                "exit"
            ],
            2,
        )
        self.assertEqual(
            _invoke("update-plan", {"run_dir": "/nonexistent-cs-run"})["exit"], 2
        )
        self.assertEqual(
            _invoke("cut-plan", {"run_dir": "/nope", "tape": "/nope", "crf": 99})[
                "exit"
            ],
            2,
        )
        self.assertEqual(
            _invoke(
                "cut-plan", {"run_dir": "/nope", "tape": "/nope", "preset": "bogus"}
            )["exit"],
            2,
        )
        self.assertEqual(
            _invoke(
                "cut-plan",
                {"run_dir": "/nope", "tape": "/nope", "audio_bitrate": "bad"},
            )["exit"],
            2,
        )
        self.assertEqual(
            _invoke(
                "cut-plan", {"run_dir": "/nope", "tape": "/nope", "audio_bitrate": 192}
            )["exit"],
            2,
        )
        self.assertEqual(_invoke("doctor", {"work": 123})["exit"], 2)
        self.assertEqual(_invoke("doctor", {"caption_model": ""})["exit"], 2)
        self.assertEqual(_invoke("doctor", {"caption_model": "--flag"})["exit"], 2)
        self.assertEqual(
            _invoke("doctor", {"caption_model": "../etc/passwd"})["exit"], 2
        )
        self.assertEqual(_invoke("setup-models", {"caption_model": ""})["exit"], 2)
        self.assertEqual(
            _invoke("setup-models", {"caption_model": "--flag"})["exit"], 2
        )

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir()
            _write_plan(run_dir)
            other = Path(tmp) / "other.html"
            other.write_text("x", encoding="utf-8", newline="\n")
            (run_dir / "report.html").symlink_to(other)
            self.assertEqual(
                _invoke("update-plan", {"run_dir": str(run_dir)})["exit"], 2
            )
            (run_dir / "report.html").unlink()
            self.assertEqual(
                _invoke(
                    "update-plan", {"run_dir": str(run_dir), "delete_indices": [9]}
                )["exit"],
                2,
            )

        with mock.patch("csa_actions.dispatch", side_effect=OSError("disk error")):
            reply_os = _invoke("doctor", {})
            self.assertEqual(reply_os["schema"], 1)
            self.assertEqual(reply_os["exit"], 1)

        with mock.patch("cd_doctor.run_doctor", return_value=(0, [])) as doc_mock:
            self.assertEqual(_invoke("doctor", {"work": "/tmp"})["exit"], 0)
            self.assertEqual(doc_mock.call_args.kwargs["work"], Path("/tmp"))

        from cs_errors import UsageError

        with mock.patch("cs_cut.cut_tape", side_effect=UsageError("bad tape")):
            reply = _invoke("cut-plan", {"run_dir": "/tmp", "tape": "/tmp/t.mp4"})
            self.assertEqual(reply["exit"], 1)

    def test_symlink_and_invalid_json_request_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text("{}", encoding="utf-8", newline="\n")
            link = Path(tmp) / "link.json"
            link.symlink_to(real)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cs_app.main(["--action", "doctor", "--request", str(link)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(buf.getvalue())["exit"], 2)

            # Missing request file hits OSError on open across all platforms.
            buf_missing = io.StringIO()
            with redirect_stdout(buf_missing):
                cs_app.main(
                    ["--action", "doctor", "--request", str(Path(tmp) / "missing.json")]
                )
            self.assertEqual(json.loads(buf_missing.getvalue())["exit"], 2)

            # Directory is not a regular file (and non-regular fd via fstat).
            buf_dir = io.StringIO()
            with redirect_stdout(buf_dir):
                cs_app.main(["--action", "doctor", "--request", tmp])
            self.assertEqual(json.loads(buf_dir.getvalue())["exit"], 2)

            buf_nonreg = io.StringIO()
            with (
                mock.patch.object(cs_app.stat, "S_ISREG", return_value=False),
                redirect_stdout(buf_nonreg),
            ):
                cs_app.main(["--action", "doctor", "--request", str(real)])
            self.assertEqual(json.loads(buf_nonreg.getvalue())["exit"], 2)

            # Oversize request file (> 64 KiB).
            big = Path(tmp) / "big.json"
            big.write_bytes(b" " * (cs_app.MAX_REQUEST_BYTES + 10))
            buf_big = io.StringIO()
            with redirect_stdout(buf_big):
                cs_app.main(["--action", "doctor", "--request", str(big)])
            self.assertEqual(json.loads(buf_big.getvalue())["exit"], 2)

            # Non-object JSON (list).
            arr = Path(tmp) / "arr.json"
            arr.write_text("[]", encoding="utf-8", newline="\n")
            buf_arr = io.StringIO()
            with redirect_stdout(buf_arr):
                cs_app.main(["--action", "doctor", "--request", str(arr)])
            self.assertEqual(json.loads(buf_arr.getvalue())["exit"], 2)

            bad = Path(tmp) / "bad.json"
            bad.write_text("not-json", encoding="utf-8", newline="\n")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                cs_app.main(["--action", "doctor", "--request", str(bad)])
            self.assertEqual(json.loads(buf2.getvalue())["exit"], 2)

    def test_read_request_uses_o_binary_when_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "req.json"
            req.write_bytes(b'{"a": 1}\r\n')
            fake_binary = 1 << 20
            seen_flags: list[int] = []
            real_open = os.open

            def _spy_open(path: Path, flags: int) -> int:
                seen_flags.append(flags)
                return real_open(path, flags & ~fake_binary)

            with (
                mock.patch.object(cs_app.os, "O_BINARY", fake_binary, create=True),
                mock.patch.object(cs_app.os, "open", side_effect=_spy_open),
            ):
                parsed = cs_app._read_request(req)
            self.assertEqual(parsed, {"a": 1})
            self.assertEqual(len(seen_flags), 1)
            self.assertTrue(seen_flags[0] & fake_binary)

    def test_cut_plan_ignores_symlink_and_hidden_mp4_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run-01"
            clips_dir = run_dir / "clips"
            clips_dir.mkdir(parents=True)
            real_clip = clips_dir / "tape_clip01.mp4"
            real_clip.write_bytes(b"real")
            hidden_clip = clips_dir / "._tape_clip01.mp4"
            hidden_clip.write_bytes(b"appledouble")
            link_clip = clips_dir / "tape_clip02.mp4"
            link_clip.write_bytes(b"sym-placeholder")
            real_is_symlink = Path.is_symlink

            def fake_is_symlink(self_p: Path) -> bool:
                return True if self_p == link_clip else real_is_symlink(self_p)

            with (
                mock.patch.object(
                    csa_actions.cs_cut, "cut_tape", return_value=clips_dir
                ),
                mock.patch.object(Path, "is_symlink", fake_is_symlink),
            ):
                reply = csa_actions.dispatch(
                    "cut-plan",
                    {
                        "run_dir": str(run_dir),
                        "tape": str(root / "tape.mp4"),
                        "clean_mode": "off",
                    },
                )
            self.assertEqual(reply["exit"], 0)
            result = reply["result"]
            assert isinstance(result, dict)
            self.assertEqual(result["clip_count"], 1)


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: this file's own tests, plus every suite in tests/."""
    suite_dir = _HERE / "tests"
    tests.addTests(loader.discover(str(suite_dir), top_level_dir=str(suite_dir)))
    return tests


if __name__ == "__main__":  # pragma: no cover - direct test execution
    unittest.main()
