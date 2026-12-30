"""Unit tests for cd_review_server: meta injection, header guards, asset allowlist, and dispatch."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402, F401 - side effect puts dock/src on sys.path

import cd_review_server  # noqa: E402 - on sys.path through dock_case

_RUN = Path("/work/tape/run-01")
_TAPE = Path("/inputs/tape.mp4")


class ReviewServerHelpersTest(unittest.TestCase):
    def test_inject_meta_escapes_values_before_head_close(self) -> None:
        html = "<html><head><title>R</title></head><body></body></html>"
        run_dir = Path('/tmp/a"b')
        tape = Path("/tmp/c<d>.mp4")
        out = cd_review_server.inject_meta(
            html, token="tok123", run_dir=run_dir, tape=tape
        )
        expected_run = str(run_dir).replace('"', "&quot;")
        expected_tape = str(tape).replace("<", "&lt;").replace(">", "&gt;")
        self.assertIn('name="camsplit-review-token" content="tok123"', out)
        self.assertIn(f'name="camsplit-review-run" content="{expected_run}"', out)
        self.assertIn(f'name="camsplit-review-tape" content="{expected_tape}"', out)
        self.assertIn("</head>", out)

    def test_host_origin_fetch_site_and_token_helpers(self) -> None:
        self.assertTrue(cd_review_server.is_valid_host("127.0.0.1:8123", 8123))
        self.assertFalse(cd_review_server.is_valid_host("attacker.example:8123", 8123))
        self.assertFalse(cd_review_server.is_valid_host("127.0.0.1:9999", 8123))
        self.assertFalse(cd_review_server.is_valid_host(None, 8123))

        self.assertTrue(
            cd_review_server.is_valid_post_origin(
                "http://127.0.0.1:8123", "same-origin", 8123
            )
        )
        self.assertTrue(cd_review_server.is_valid_post_origin(None, "none", 8123))
        self.assertTrue(cd_review_server.is_valid_post_origin(None, None, 8123))
        self.assertFalse(
            cd_review_server.is_valid_post_origin(
                "http://attacker.example", "same-origin", 8123
            )
        )
        self.assertFalse(
            cd_review_server.is_valid_post_origin("null", "same-origin", 8123)
        )
        self.assertFalse(
            cd_review_server.is_valid_post_origin(
                "http://127.0.0.1:9999", "same-origin", 8123
            )
        )
        self.assertFalse(
            cd_review_server.is_valid_post_origin(
                "http://127.0.0.1:8123", "cross-site", 8123
            )
        )
        self.assertFalse(cd_review_server.tokens_match(None, "abc"))
        self.assertFalse(cd_review_server.tokens_match("\xe9", "abc"))
        self.assertTrue(cd_review_server.tokens_match("abc", "abc"))

    def test_safe_asset_allowlist_traversal_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "web"
            (root / "js").mkdir(parents=True)
            (root / "css").mkdir(parents=True)
            js_file = root / "js" / "main.js"
            js_file.write_text("1;\n", encoding="utf-8", newline="\n")
            css_file = root / "css" / "app.css"
            css_file.write_text("body{}\n", encoding="utf-8", newline="\n")
            secret = Path(tmp) / "secret.js"
            secret.write_text("nope\n", encoding="utf-8", newline="\n")
            (root / "js" / "escape.js").symlink_to(secret)
            (root / "index.html").write_text(
                "<p>hi</p>", encoding="utf-8", newline="\n"
            )
            (root / "js" / "subdir").mkdir()
            (root / "js" / "subdir" / "nested.js").write_text(
                "2;\n", encoding="utf-8", newline="\n"
            )
            self.assertEqual(
                cd_review_server.safe_asset(root, "/js/main.js"),
                (js_file.resolve(), "text/javascript; charset=utf-8"),
            )
            self.assertEqual(
                cd_review_server.safe_asset(root, "/css/app.css"),
                (css_file.resolve(), "text/css; charset=utf-8"),
            )
            for bad in (
                "/../secret.js",
                "/js/escape.js",
                "/js/missing.js",
                "/js/subdir/nested.js",
                "/index.html",
                "/./index.html",
                "/js\\main.js",
                "/js/a\x00.js",
                "/js/..",
                "/../js",
                "/css/app.svg",
            ):
                self.assertIsNone(cd_review_server.safe_asset(root, bad), bad)
            self.assertIsNone(cd_review_server._read_regular_bytes(root / "missing"))
            self.assertIsNone(cd_review_server._read_regular_bytes(root / "js"))
            # Character device opens on both Windows and POSIX, exercising fstat non-regular guard.
            self.assertIsNone(cd_review_server._read_regular_bytes(Path(os.devnull)))

    def test_handle_action_checks_token_action_and_session_scope(self) -> None:
        fake_dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        status, body = cd_review_server.handle_action(
            token="expected",
            given_token="wrong",
            payload={"id": "r-1", "action": "doctor", "request": {}},
            dispatcher=fake_dispatch,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        fake_dispatch.assert_not_called()

        status, body = cd_review_server.handle_action(
            token="expected",
            given_token="expected",
            payload={"id": "r-2", "action": "bogus", "request": {}},
            dispatcher=fake_dispatch,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        err = body["error"]
        assert isinstance(err, dict)
        self.assertEqual(err["kind"], "unknown-action")

        for act in ("load-run", "update-plan"):
            status, body = cd_review_server.handle_action(
                token="expected",
                given_token="expected",
                payload={
                    "id": "r-2b",
                    "action": act,
                    "request": {"run_dir": "/other/run"},
                },
                dispatcher=fake_dispatch,
                run_dir=_RUN,
                tape=_TAPE,
            )
            self.assertEqual(status, 403)
            self.assertFalse(body["ok"])
        fake_dispatch.assert_not_called()

        status, body = cd_review_server.handle_action(
            token="expected",
            given_token="expected",
            payload={
                "id": "r-2c",
                "action": "cut-plan",
                "request": {"run_dir": str(_RUN), "tape": "/other/tape.mp4"},
            },
            dispatcher=fake_dispatch,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        fake_dispatch.assert_not_called()

        cut_req = {"run_dir": str(_RUN), "tape": str(_TAPE), "crf": 18}
        status, body = cd_review_server.handle_action(
            token="expected",
            given_token="expected",
            payload={"id": "r-3", "action": "cut-plan", "request": cut_req},
            dispatcher=fake_dispatch,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        fake_dispatch.assert_called_once_with("cut-plan", cut_req)

        for global_act in ("doctor", "setup-models"):
            fake_dispatch.reset_mock()
            status, body = cd_review_server.handle_action(
                token="expected",
                given_token="expected",
                payload={
                    "id": "r-4",
                    "action": global_act,
                    "request": {"work": "/etc", "ollama_models": "/tmp"},
                },
                dispatcher=fake_dispatch,
                run_dir=_RUN,
                tape=_TAPE,
            )
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            fake_dispatch.assert_called_once_with(global_act, {})

    def test_handle_action_sanitizes_backend_exception(self) -> None:
        boom = mock.Mock(side_effect=RuntimeError("sensitive path /secret"))
        status, body = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={"id": "r-5", "action": "doctor", "request": "not-a-map"},
            dispatcher=boom,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        err = body["error"]
        assert isinstance(err, dict)
        self.assertEqual(err["kind"], "backend")
        self.assertEqual(err["detail"], "backend error")

    def test_optional_tape_mismatch_and_post_read_timeout(self) -> None:
        from email.message import Message

        fake_dispatch = mock.Mock(return_value={"schema": 1, "exit": 0, "result": {}})
        status, body = cd_review_server.handle_action(
            token="t",
            given_token="t",
            payload={
                "id": "r-6",
                "action": "clean-clips",
                "request": {"run_dir": str(_RUN), "tape": "/other/tape.mp4"},
            },
            dispatcher=fake_dispatch,
            run_dir=_RUN,
            tape=_TAPE,
        )
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        fake_dispatch.assert_not_called()

        handler_cls = cd_review_server.make_handler(
            token="tok",
            port=8765,
            index_bytes=b"<html></html>",
            web_root=Path("/assets"),
            run_dir=_RUN,
            tape=_TAPE,
            dispatcher=fake_dispatch,
        )
        handler = object.__new__(handler_cls)
        headers = Message()
        headers["Host"] = "127.0.0.1:8765"
        headers["Origin"] = "http://127.0.0.1:8765"
        headers["Sec-Fetch-Site"] = "same-origin"
        headers[cd_review_server.TOKEN_HEADER] = "tok"
        headers["Content-Length"] = "4"
        handler.headers = headers
        handler.path = "/api/action"
        handler.rfile = mock.Mock(read=mock.Mock(side_effect=TimeoutError("slow")))
        handler._send = mock.Mock()  # type: ignore[attr-defined]
        handler.do_POST()  # type: ignore[attr-defined]
        handler._send.assert_not_called()  # type: ignore[attr-defined]


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
