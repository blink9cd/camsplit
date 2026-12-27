"""Regression tests for Dock & loopback review hardening and confinement."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
for _p in (str(_DOCK_DIR / "src"), str(_DOCK_DIR / "tests"), str(_PROJECT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_cli  # noqa: E402 - bootstrap above
import cd_review_media  # noqa: E402 - bootstrap above
import cd_review_server  # noqa: E402 - bootstrap above
import cd_review_tape  # noqa: E402 - bootstrap above
import cd_route  # noqa: E402 - bootstrap above
import cd_setup_models  # noqa: E402 - bootstrap above


class AuditH7ConfinementTest(unittest.TestCase):
    """Library actions confined to work dir and matched to session_library."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.lib1 = self.work / "categorized" / "run-01"
        self.lib2 = self.work / "categorized" / "run-02"
        self.outside = self.root / "outside"
        for folder in (self.lib1, self.lib2, self.outside):
            folder.mkdir(parents=True)
        self.run_dir = self.work / "tape" / "run-01"
        self.run_dir.mkdir(parents=True)
        self.tape = self.root / "tape.mp4"

    def test_load_library_rejects_outside_or_missing_work(self) -> None:
        self.assertIsNone(cd_review_media.confine_library_dir(str(self.lib1), None))
        self.assertIsNone(cd_review_media.confine_library_dir("bad\x00", self.work))
        dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        # Missing work in global_defaults -> 403
        code, body = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "1",
                "action": "load-library",
                "request": {"categorized_dir": str(self.lib1)},
            },
            dispatcher=dispatch,
            run_dir=self.run_dir,
            tape=self.tape,
            global_defaults=None,
            session_library=[None],
        )
        self.assertEqual(code, 403)
        self.assertFalse(body["ok"])

        # Outside work -> 403
        code2, body2 = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "2",
                "action": "load-library",
                "request": {"categorized_dir": str(self.outside)},
            },
            dispatcher=dispatch,
            run_dir=self.run_dir,
            tape=self.tape,
            global_defaults={"work": str(self.work)},
            session_library=[None],
        )
        self.assertEqual(code2, 403)
        self.assertFalse(body2["ok"])
        dispatch.assert_not_called()

    def test_mutating_library_actions_require_loaded_matching_session_library(
        self,
    ) -> None:
        dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        for act in ("preview-recategorize", "apply-recategorize", "compile-library"):
            with self.subTest(action=act, case="unloaded"):
                code, _ = cd_review_server.handle_action(
                    token="t",
                    given_token="t",
                    payload={
                        "id": "1",
                        "action": act,
                        "request": {"categorized_dir": str(self.lib1)},
                    },
                    dispatcher=dispatch,
                    run_dir=self.run_dir,
                    tape=self.tape,
                    global_defaults={"work": str(self.work)},
                    session_library=[None],
                )
                self.assertEqual(code, 403)
            with self.subTest(action=act, case="mismatched"):
                code2, _ = cd_review_server.handle_action(
                    token="t",
                    given_token="t",
                    payload={
                        "id": "2",
                        "action": act,
                        "request": {"categorized_dir": str(self.lib2)},
                    },
                    dispatcher=dispatch,
                    run_dir=self.run_dir,
                    tape=self.tape,
                    global_defaults={"work": str(self.work)},
                    session_library=[self.lib1],
                )
                self.assertEqual(code2, 403)
        dispatch.assert_not_called()


class AuditH10DockLibraryTest(unittest.TestCase):
    """Library action, meta injection of categorize_run/tab, and loopback choose-folder."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.cat_dir = self.work / "categorized" / "run-01"
        self.cat_dir.mkdir(parents=True)
        (self.cat_dir / "categorize.json").write_text(
            "{}", encoding="utf-8", newline="\n"
        )

    def test_inject_meta_includes_library_and_initial_tab(self) -> None:
        html = "<html><head></head><body></body></html>"
        out = cd_review_tape.inject_meta(
            html,
            token="tok",
            run_dir=None,
            tape=None,
            library_dir=self.cat_dir,
            initial_tab="library",
        )
        self.assertIn('name="camsplit-review-library"', out)
        self.assertIn('name="camsplit-review-tab" content="library"', out)
        self.assertNotIn('name="camsplit-review-run"', out)

    def test_cd_open_library_and_cli_subcommand(self) -> None:
        self.assertIn("library", cd_cli.GLOBAL_COMMANDS)
        with mock.patch("cd_review_server.serve_review", return_value=0) as serve:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cd_cli.main(
                    ["library", "--work", str(self.work)],
                    opener=lambda _argv: None,
                )
        self.assertEqual(code, 0, err.getvalue())
        serve.assert_called_once()
        self.assertEqual(serve.call_args.kwargs["library_dir"], self.cat_dir)
        self.assertEqual(serve.call_args.kwargs["initial_tab"], "library")

    def test_choose_folder_and_list_categorized_dirs_actions(self) -> None:
        self.assertIn("choose-folder", cd_review_server.ALLOWED_ACTIONS)
        self.assertIn("list-categorized-dirs", cd_review_server.ALLOWED_ACTIONS)
        code, body = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={"id": "1", "action": "list-categorized-dirs", "request": {}},
            dispatcher=lambda _a, _b: {},
            run_dir=self.work,
            tape=Path(""),
            global_defaults={"work": str(self.work)},
        )
        self.assertEqual(code, 200)
        reply = body["reply"]
        assert isinstance(reply, dict)
        result = reply["result"]
        assert isinstance(result, dict)
        self.assertEqual(result["dirs"], [str(self.cat_dir)])

        # Exercise list_categorized_dirs edge cases (None, missing categorized, symlink)
        self.assertEqual(cd_review_tape.list_categorized_dirs(None), [])
        empty_work = self.root / "empty-work"
        empty_work.mkdir()
        self.assertEqual(cd_review_tape.list_categorized_dirs(empty_work), [])
        (self.work / "categorized" / "sym").symlink_to(self.cat_dir)
        (self.work / "categorized" / "not-a-cat").mkdir()
        self.assertEqual(
            cd_review_tape.list_categorized_dirs(self.work), [str(self.cat_dir)]
        )

        # Exercise choose-folder (no work, canceled, symlink/outside, inside)
        s_no_work, _ = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={"id": "c0", "action": "choose-folder", "request": {}},
            dispatcher=lambda _a, _b: {},
            run_dir=self.work,
            tape=None,
            global_defaults=None,
        )
        self.assertEqual(s_no_work, 403)
        s_none, b_none = cd_review_tape.handle_choose_folder(
            "c1", self.work, lambda _d: None
        )
        self.assertEqual((s_none, b_none["reply"]["exit"]), (200, 1))  # type: ignore[index]
        s_sym, b_sym = cd_review_tape.handle_choose_folder(
            "c2", self.work, lambda _d: self.work / "categorized" / "sym"
        )
        self.assertEqual((s_sym, b_sym["reply"]["exit"]), (200, 2))  # type: ignore[index]
        s_out, b_out = cd_review_tape.handle_choose_folder(
            "c3", self.work, lambda _d: self.root
        )
        self.assertEqual((s_out, b_out["reply"]["exit"]), (200, 2))  # type: ignore[index]
        s_ok, b_ok = cd_review_tape.handle_choose_folder(
            "c4", self.work, lambda _d: self.cat_dir
        )
        self.assertEqual((s_ok, b_ok["reply"]["exit"]), (200, 0))  # type: ignore[index]

        # Exercise library CLI without --work and cd_open.library fallbacks
        import cd_open

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cd_cli.main(["library"], opener=lambda _a: None), 2)
        with mock.patch("cd_review_server.serve_review", return_value=0) as serve:
            cd_open.library(empty_work, lambda _a: None)
            self.assertIsNone(serve.call_args.kwargs["library_dir"])
            (empty_work / "categorized").mkdir()
            cd_open.library(empty_work, lambda _a: None)
            self.assertIsNone(serve.call_args.kwargs["library_dir"])


class AuditM1M2HttpHardeningTest(unittest.TestCase):
    """Range/Content-Length digit cap, HEAD support, security headers, broken pipe."""

    def test_huge_range_digits_return_none_without_value_error(self) -> None:
        huge = "9" * 5000
        self.assertIsNone(cd_review_media.parse_byte_range(f"bytes=0-{huge}", 100))
        self.assertIsNone(cd_review_media.parse_byte_range(f"bytes={huge}-", 100))
        self.assertIsNone(cd_review_media.parse_byte_range(f"bytes=-{huge}", 100))

    def test_clip_response_has_security_headers_and_handles_broken_pipe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "cat"
            clip = lib / "by_year" / "1990" / "a.mp4"
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b"0123456789")

            class BrokenWfile:
                def write(self, _data: bytes) -> int:
                    raise BrokenPipeError("client closed")

            class FakeHandler:
                def __init__(self) -> None:
                    self.headers = Message()
                    self.status: int | None = None
                    self.resp_headers: dict[str, str] = {}
                    self.wfile = BrokenWfile()

                def send_response(self, code: int) -> None:
                    self.status = code

                def send_header(self, k: str, v: str) -> None:
                    self.resp_headers[k] = v

                def end_headers(self) -> None:
                    return

            h = FakeHandler()
            cd_review_media.serve_clip_request(
                h,  # type: ignore[arg-type]
                raw_path="/api/clip?path=by_year/1990/a.mp4&token=tok",
                expected_token="tok",
                library_dir=lib,
                tokens_match_fn=cd_review_server.tokens_match,
                send_error_fn=lambda *_a: None,
            )
            self.assertEqual(h.status, 200)
            self.assertEqual(h.resp_headers.get("Referrer-Policy"), "no-referrer")
            self.assertEqual(h.resp_headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                h.resp_headers.get("Content-Security-Policy"), "default-src 'none'"
            )

    def test_handler_supports_head_and_rejects_huge_content_length(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cls = cd_review_server.make_handler(
                token="tok",
                port=8111,
                index_bytes=b"<html></html>",
                web_root=root,
                run_dir=root,
                tape=root / "t.mp4",
                dispatcher=lambda _a, _b: {},
            )
            self.assertTrue(hasattr(cls, "do_HEAD"))
            inst = cls.__new__(cls)
            inst.headers = Message()
            inst.headers["Host"] = "127.0.0.1:8111"
            inst.headers["X-Review-Token"] = "tok"
            inst.headers["Content-Length"] = "9" * 5000
            inst.path = "/api/action"
            inst.wfile = io.BytesIO()
            inst.send_response = mock.Mock()  # type: ignore[method-assign]
            inst.send_header = mock.Mock()  # type: ignore[method-assign]
            inst.end_headers = mock.Mock()  # type: ignore[method-assign]
            inst.do_POST()  # type: ignore[attr-defined]
            inst.send_response.assert_called_with(400)

            # Exercise do_HEAD for /, /api/clip, and async compile-status dispatch
            import threading

            import cd_review_jobs

            close_ev = threading.Event()
            cls2 = cd_review_server.make_handler(
                token="tok",
                port=8111,
                index_bytes=b"<html></html>",
                web_root=root,
                run_dir=root,
                tape=root / "t.mp4",
                dispatcher=lambda _a, _b: {},
                close_event=close_ev,
                global_defaults={"work": str(root)},
                session_library=[root / "cat"],
                compile_jobs=cd_review_jobs.CompileJobManager(),
            )
            inst_h = cls2.__new__(cls2)
            inst_h.headers = Message()
            inst_h.headers["Host"] = "127.0.0.1:8111"
            inst_h.path = "/"
            inst_h.wfile = io.BytesIO()
            inst_h.send_response = mock.Mock()  # type: ignore[method-assign]
            inst_h.send_header = mock.Mock()  # type: ignore[method-assign]
            inst_h.end_headers = mock.Mock()  # type: ignore[method-assign]
            inst_h.do_HEAD()  # type: ignore[attr-defined]
            inst_h.send_response.assert_called_with(200)
            self.assertEqual(inst_h.wfile.getvalue(), b"")

            # HEAD /api/clip
            clip = root / "cat" / "a.mp4"
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b"1234")
            inst_h.path = "/api/clip?path=a.mp4&token=tok"
            inst_h.do_HEAD()  # type: ignore[attr-defined]
            inst_h.send_response.assert_called_with(200)
            self.assertEqual(inst_h.wfile.getvalue(), b"")

            # Async compile-status via do_POST (both open and closing=503)
            body_bytes = b'{"id":"1","action":"compile-status","request":{}}'
            inst_p = cls2.__new__(cls2)
            inst_p.headers = Message()
            inst_p.headers["Host"] = "127.0.0.1:8111"
            inst_p.headers["X-Review-Token"] = "tok"
            inst_p.headers["Content-Length"] = str(len(body_bytes))
            inst_p.path = "/api/action"
            inst_p.rfile = io.BytesIO(body_bytes)
            inst_p.wfile = io.BytesIO()
            inst_p.send_response = mock.Mock()  # type: ignore[method-assign]
            inst_p.send_header = mock.Mock()  # type: ignore[method-assign]
            inst_p.end_headers = mock.Mock()  # type: ignore[method-assign]
            inst_p.do_POST()  # type: ignore[attr-defined]
            inst_p.send_response.assert_called_with(200)

            close_ev.set()
            inst_p.rfile = io.BytesIO(body_bytes)
            inst_p.do_POST()  # type: ignore[attr-defined]
            inst_p.send_response.assert_called_with(503)

            # Async compile-library through handle_action with compile_jobs
            jobs = cd_review_jobs.CompileJobManager(
                popen=lambda _a: mock.Mock(
                    pid=1,
                    poll=lambda: 0,
                    communicate=lambda timeout=None: ('{"exit":0}', ""),
                    returncode=0,
                )
            )
            code_c, body_c = cd_review_server.handle_action(
                token="tok",
                given_token="tok",
                payload={
                    "id": "c1",
                    "action": "compile-library",
                    "request": {"categorized_dir": str(root / "cat")},
                },
                dispatcher=lambda _a, _b: {},
                run_dir=root,
                tape=None,
                global_defaults={"work": str(root)},
                session_library=[root / "cat"],
                compile_jobs=jobs,
            )
            self.assertEqual(code_c, 200)
            self.assertTrue(body_c["ok"])
            jobs.wait(2.0)


class AuditM6M7SettingsAndSetupTest(unittest.TestCase):
    """Dock clean/categorize defaults forwarded; NUL in ollama_models handled."""

    def test_global_defaults_forwards_clean_and_categorize_settings(self) -> None:
        routed = cd_route.Routed(
            Path("/work"),
            ["--crf=22", "--preset=fast", "--resume"],
            [
                "--language=fr",
                "--no-transcript",
                "--scene",
                "--link",
                "--min-confidence=0.9",
                "--resume",
            ],
            clean="video",
            clean_args=(
                "--deinterlace=on",
                "--band-lines=8",
                "--chroma-shift=2",
                "--denoise=none",
                "--crf=22",
                "--preset=fast",
            ),
        )
        defaults = cd_cli._global_defaults(routed)
        self.assertEqual(defaults["clean_mode"], "video")
        self.assertEqual(defaults["deinterlace"], "on")
        self.assertEqual(defaults["band_lines"], 8)
        self.assertEqual(defaults["language"], "fr")
        self.assertEqual(defaults["transcript"], "off")
        self.assertEqual(defaults["scene"], "require")
        self.assertIs(defaults["link"], True)
        self.assertEqual(defaults["min_confidence"], 0.9)

        # Invalid numeric values in routed options are skipped cleanly
        bad_routed = cd_route.Routed(
            Path("/work"),
            [],
            ["--min-confidence=bad"],
            clean=None,
            clean_args=("--crf=bad",),
        )
        bad_defaults = cd_cli._global_defaults(bad_routed)
        self.assertEqual(bad_defaults["clean_mode"], "off")
        self.assertNotIn("min_confidence", bad_defaults)
        self.assertNotIn("crf", bad_defaults)

        # apply_session_defaults forwards clean and categorize defaults without overwriting explicit body keys
        applied = cd_review_tape.apply_session_defaults(
            "cut-plan",
            {"run_dir": "/work/r", "crf": 15},
            defaults,
        )
        self.assertEqual(applied["crf"], 15)
        self.assertEqual(applied["deinterlace"], "on")
        self.assertEqual(applied["language"], "fr")

    def test_setup_models_catches_nul_in_ollama_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            seams = cd_setup_models.SetupSeams(
                models_dir=lambda: models_dir,
                download=lambda _s, _d: None,
                which=lambda _n: "/usr/bin/ollama",
                ollama_pull=lambda _p, _m: (0, "ok"),
            )
            buf = io.StringIO()
            code, results = cd_setup_models.run_setup_models(
                ollama_models=Path("/bad\x00ollama"),
                manifest=(),
                seams=seams,
                stream=buf,
            )
        self.assertEqual(code, 1)
        self.assertEqual(results[0].status, "failed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
