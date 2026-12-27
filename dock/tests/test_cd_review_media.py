"""Tests for safe `<video>` streaming and library scoping in the loopback review server."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
for _p in (str(_DOCK_DIR / "src"), str(_PROJECT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_review_media  # noqa: E402 - import follows sys.path bootstrap
import cd_review_server  # noqa: E402 - same bootstrap


class ReviewMediaTests(unittest.TestCase):
    """Path-jail, symlink, extension, and HTTP Range tests for `cd_review_media`."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lib_dir = self.root / "categorized" / "run-01"
        clip = self.lib_dir / "by_year" / "1986" / "sample.mp4"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"0123456789abcdef")
        self.clip = clip

    def test_safe_clip_accepts_regular_mp4_inside_library(self) -> None:
        got = cd_review_media.safe_clip(self.lib_dir, "by_year/1986/sample.mp4")
        self.assertEqual(got, self.clip.resolve())

    def test_safe_clip_rejects_traversal_symlink_non_mp4_and_none(self) -> None:
        self.assertIsNone(cd_review_media.safe_clip(None, "by_year/1986/sample.mp4"))
        self.assertIsNone(cd_review_media.safe_clip(self.lib_dir, "../escape.mp4"))
        self.assertIsNone(cd_review_media.safe_clip(self.lib_dir, "/abs/sample.mp4"))
        self.assertIsNone(
            cd_review_media.safe_clip(self.lib_dir, "by_year\\1986\\a.mp4")
        )
        self.assertIsNone(cd_review_media.safe_clip(self.lib_dir, "by_year/1986/a.txt"))
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"secret")
        link = self.lib_dir / "by_year" / "1986" / "link.mp4"
        os.symlink(outside, link)
        self.assertIsNone(
            cd_review_media.safe_clip(self.lib_dir, "by_year/1986/link.mp4")
        )

    def test_parse_byte_range_valid_and_invalid(self) -> None:
        self.assertEqual(cd_review_media.parse_byte_range("bytes=0-3", 16), (0, 3))
        self.assertEqual(cd_review_media.parse_byte_range("bytes=4-", 16), (4, 15))
        self.assertEqual(cd_review_media.parse_byte_range("bytes=-4", 16), (12, 15))
        self.assertEqual(cd_review_media.parse_byte_range("bytes=0-99", 16), (0, 15))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=20-25", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=8-4", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("items=0-3", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=0-1,2-3", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=-0", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=-", 16))

    def test_handle_action_allows_library_actions_and_tracks_session_dir(self) -> None:
        session_lib: list[Path | None] = [None]

        def fake_dispatch(action: str, body: Mapping[str, object]) -> dict[str, object]:
            return {
                "schema": 1,
                "exit": 0,
                "report": "",
                "warnings": [],
                "result": {"categorized_dir": str(self.lib_dir.resolve()), "clips": []},
            }

        code, body = cd_review_server.handle_action(
            token="tok",
            given_token="tok",
            payload={
                "id": "r-1",
                "action": "load-library",
                "request": {"categorized_dir": str(self.lib_dir)},
            },
            dispatcher=fake_dispatch,
            run_dir=self.root / "run-01",
            tape=self.root / "tape.mp4",
            global_defaults={"work": str(self.root)},
            session_library=session_lib,
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(session_lib[0], self.lib_dir.resolve())

    def test_handle_action_allows_compile_library(self) -> None:
        self.assertIn("compile-library", cd_review_server.ALLOWED_ACTIONS)
        self.assertIn("compile-library", cd_review_media.LIBRARY_ACTIONS)
        seen: list[tuple[str, Mapping[str, object]]] = []

        def fake_dispatch(action: str, body: Mapping[str, object]) -> dict[str, object]:
            seen.append((action, body))
            return {
                "schema": 1,
                "exit": 0,
                "report": "Compiled 2 unit(s)\n",
                "warnings": [],
                "result": {"ok": True, "passed": 2, "failed": 0, "units": []},
            }

        code, body = cd_review_server.handle_action(
            token="tok",
            given_token="tok",
            payload={
                "id": "r-2",
                "action": "compile-library",
                "request": {
                    "categorized_dir": str(self.lib_dir),
                    "groups": ["day", "year"],
                    "overlay": "date-card",
                    "chapters": True,
                    "year": "",
                },
            },
            dispatcher=fake_dispatch,
            run_dir=self.root / "run-01",
            tape=self.root / "tape.mp4",
            global_defaults={"work": str(self.root)},
            session_library=[self.lib_dir],
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(seen[0][0], "compile-library")

    def test_parse_byte_range_and_record_loaded_library_edge_cases(self) -> None:
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=0-1", 0))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=-abc", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=abc-5", 16))
        self.assertIsNone(cd_review_media.parse_byte_range("bytes=0-abc", 16))
        self.assertIsNone(
            cd_review_media.safe_clip(self.lib_dir, "by_year/1986/missing.mp4")
        )
        holder: list[Path | None] = [None]
        cd_review_media.record_loaded_library("doctor", {"exit": 0}, holder)
        self.assertIsNone(holder[0])
        cd_review_media.record_loaded_library(
            "load-library", {"exit": 0, "result": "bad"}, holder
        )
        self.assertIsNone(holder[0])
        cd_review_media.record_loaded_library(
            "load-library", {"exit": 0, "result": {"categorized_dir": ""}}, holder
        )
        self.assertIsNone(holder[0])

    def test_serve_clip_request_full_range_and_errors(self) -> None:
        import io
        from email.message import Message
        from unittest import mock

        class FakeHandler:
            def __init__(self, range_hdr: str | None = None) -> None:
                self.headers = Message()
                if range_hdr is not None:
                    self.headers["Range"] = range_hdr
                self.status: int | None = None
                self.resp_headers: dict[str, str] = {}
                self.wfile = io.BytesIO()

            def send_response(self, code: int) -> None:
                self.status = code

            def send_header(self, key: str, val: str) -> None:
                self.resp_headers[key] = val

            def end_headers(self) -> None:
                return

        errors: list[tuple[int, bytes, str]] = []

        def send_err(code: int, body: bytes, ctype: str) -> None:
            errors.append((code, body, ctype))

        # 403 bad token
        h1 = FakeHandler()
        cd_review_media.serve_clip_request(
            h1,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=wrong",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(errors[-1][0], 403)

        # 404 missing clip
        h2 = FakeHandler()
        cd_review_media.serve_clip_request(
            h2,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/nope.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(errors[-1][0], 404)

        # 200 full clip
        h3 = FakeHandler()
        cd_review_media.serve_clip_request(
            h3,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(h3.status, 200)
        self.assertEqual(h3.wfile.getvalue(), b"0123456789abcdef")

        # 206 partial Range
        h4 = FakeHandler("bytes=4-7")
        cd_review_media.serve_clip_request(
            h4,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(h4.status, 206)
        self.assertEqual(h4.wfile.getvalue(), b"4567")

        # 416 unsatisfiable Range
        h5 = FakeHandler("bytes=99-100")
        cd_review_media.serve_clip_request(
            h5,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(h5.status, 416)

        # 404 on OSError during open and non-regular file
        with mock.patch("os.open", side_effect=OSError("gone")):
            cd_review_media.serve_clip_request(
                FakeHandler(),  # type: ignore[arg-type]
                raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
                expected_token="tok",
                library_dir=self.lib_dir,
                tokens_match_fn=cd_review_server.tokens_match,
                send_error_fn=send_err,
            )
        self.assertEqual(errors[-1][0], 404)

        fake_stat = mock.Mock(st_mode=0o040755)
        with mock.patch("os.fstat", return_value=fake_stat):
            cd_review_media.serve_clip_request(
                FakeHandler(),  # type: ignore[arg-type]
                raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
                expected_token="tok",
                library_dir=self.lib_dir,
                tokens_match_fn=cd_review_server.tokens_match,
                send_error_fn=send_err,
            )
        self.assertEqual(errors[-1][0], 404)

        # Exercise /api/clip dispatch inside cd_review_server Handler.do_GET
        handler_cls = cd_review_server.make_handler(
            token="tok",
            port=9999,
            index_bytes=b"<html/>",
            web_root=self.root,
            run_dir=self.root,
            tape=self.root / "t.mp4",
            dispatcher=lambda _a, _b: {},
            session_library=[self.lib_dir],
        )
        inst = handler_cls.__new__(handler_cls)
        inst.headers = Message()
        inst.headers["Host"] = "127.0.0.1:9999"
        inst.path = "/api/clip?path=by_year/1986/sample.mp4&token=tok"
        inst.wfile = io.BytesIO()
        inst.send_response = mock.Mock()  # type: ignore[method-assign]
        inst.send_header = mock.Mock()  # type: ignore[method-assign]
        inst.end_headers = mock.Mock()  # type: ignore[method-assign]
        inst.do_GET()  # type: ignore[attr-defined]
        inst.send_response.assert_called_with(200)
        self.assertEqual(inst.wfile.getvalue(), b"0123456789abcdef")

    def test_serve_clip_request_rejects_duplicate_range_and_supports_mapping_headers(
        self,
    ) -> None:
        import io
        from email.message import Message

        class DupHandler:
            def __init__(self, headers: object) -> None:
                self.headers = headers
                self.status: int | None = None
                self.resp_headers: dict[str, str] = {}
                self.wfile = io.BytesIO()

            def send_response(self, code: int) -> None:
                self.status = code

            def send_header(self, key: str, val: str) -> None:
                self.resp_headers[key] = val

            def end_headers(self) -> None:
                return

        errors: list[tuple[int, bytes, str]] = []

        def send_err(code: int, body: bytes, ctype: str) -> None:
            errors.append((code, body, ctype))

        dup_headers = Message()
        dup_headers.add_header("Range", "bytes=0-3")
        dup_headers.add_header("Range", "bytes=4-7")
        h_dup = DupHandler(dup_headers)
        cd_review_media.serve_clip_request(
            h_dup,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(errors[-1][0], 400)

        h_dict = DupHandler({"Range": "bytes=0-3"})
        cd_review_media.serve_clip_request(
            h_dict,  # type: ignore[arg-type]
            raw_path="/api/clip?path=by_year/1986/sample.mp4&token=tok",
            expected_token="tok",
            library_dir=self.lib_dir,
            tokens_match_fn=cd_review_server.tokens_match,
            send_error_fn=send_err,
        )
        self.assertEqual(h_dict.status, 206)
        self.assertEqual(h_dict.wfile.getvalue(), b"0123")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
