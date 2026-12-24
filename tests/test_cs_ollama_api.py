"""Tests for cs_ollama_api against a loopback double: every request, answer, and failure.

The host's proxy settings are pointed at a documentation address no request can reach,
so a test passes only when the client ignores them, as it must.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_ollama_api  # noqa: E402 - import follows the sys.path bootstrap above
from _ollama_double import OllamaDouble, Reply  # noqa: E402 - same bootstrap
from cs_errors import ServiceError  # noqa: E402 - same bootstrap

#: A proxy no request may go to: an RFC 5737 documentation address.
UNREACHABLE_PROXY = "http://192.0.2.1:9"
TIMEOUT_S = 5.0


class UrlTests(unittest.TestCase):
    def test_every_url_is_loopback(self) -> None:
        self.assertEqual(
            cs_ollama_api.url(11434, "/api/tags"), "http://127.0.0.1:11434/api/tags"
        )

    def test_a_port_no_server_can_hold_is_refused(self) -> None:
        for port in (0, -1, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                cs_ollama_api.url(port, "/api/tags")


class ApiCase(unittest.TestCase):
    def setUp(self) -> None:
        self.double = self.enterContext(OllamaDouble())
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "http_proxy": UNREACHABLE_PROXY,
                    "HTTP_PROXY": UNREACHABLE_PROXY,
                    "all_proxy": UNREACHABLE_PROXY,
                    "no_proxy": "",
                    "NO_PROXY": "",
                },
            )  # fmt: skip
        )


class VersionTests(ApiCase):
    def test_returns_the_version_ignoring_every_proxy_setting(self) -> None:
        self.double.answer(cs_ollama_api.VERSION_PATH, {"version": "0.12.3"})
        got = cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)
        self.assertEqual(got, "0.12.3")
        self.assertEqual(
            [(s.method, s.path) for s in self.double.seen], [("GET", "/api/version")]
        )

    def test_an_answer_naming_no_version_is_refused(self) -> None:
        docs: tuple[object, ...] = ({}, [], {"version": 3})
        for doc in docs:
            self.double.answer(cs_ollama_api.VERSION_PATH, doc)
            with (
                self.subTest(doc=doc),
                self.assertRaisesRegex(ServiceError, "names no version"),
            ):
                cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)


class ModelsTests(ApiCase):
    def test_lists_each_models_name(self) -> None:
        self.double.answer(
            cs_ollama_api.TAGS_PATH,
            {"models": [{"name": "qwen2.5vl:3b", "size": 1}, {"name": "llava:latest"}]},
        )
        self.assertEqual(
            cs_ollama_api.models(self.double.port, timeout=TIMEOUT_S),
            ("qwen2.5vl:3b", "llava:latest"),
        )

    def test_a_malformed_list_is_refused(self) -> None:
        docs: tuple[object, ...] = (
            {}, {"models": {}}, {"models": [{"size": 1}]}, {"models": ["x"]},
        )  # fmt: skip
        for doc in docs:
            self.double.answer(cs_ollama_api.TAGS_PATH, doc)
            with self.subTest(doc=doc), self.assertRaises(ServiceError):
                cs_ollama_api.models(self.double.port, timeout=TIMEOUT_S)


class GenerateTests(ApiCase):
    def test_sends_one_request_with_every_image_and_returns_the_answer(self) -> None:
        self.double.answer(
            cs_ollama_api.GENERATE_PATH,
            {"response": "A child plays in a yard.", "done": True},
        )
        images = [b"\x89PNG one", b"\x89PNG two"]
        got = cs_ollama_api.generate(
            self.double.port, model="m:1", prompt="say", images=images,
            timeout=TIMEOUT_S,
        )  # fmt: skip
        self.assertEqual(got, "A child plays in a yard.")
        [seen] = self.double.seen
        self.assertEqual((seen.method, seen.path), ("POST", "/api/generate"))
        self.assertEqual(
            json.loads(seen.body),
            {"model": "m:1", "prompt": "say",
             "images": [base64.b64encode(i).decode("ascii") for i in images],
             "stream": False,
             "options": {"temperature": 0,
                         "num_ctx": cs_ollama_api.CONTEXT_TOKENS}},
        )  # fmt: skip

    def test_an_answer_with_no_response_text_is_refused(self) -> None:
        for doc in ({}, {"response": None}, ["x"]):
            self.double.answer(cs_ollama_api.GENERATE_PATH, doc)
            with (
                self.subTest(doc=doc),
                self.assertRaisesRegex(ServiceError, "holds no response text"),
            ):
                cs_ollama_api.generate(
                    self.double.port, model="m", prompt="p", images=[],
                    timeout=TIMEOUT_S,
                )  # fmt: skip


class FailureTests(ApiCase):
    def test_an_http_error_names_its_status_and_the_start_of_its_text(self) -> None:
        self.double.answer(
            cs_ollama_api.GENERATE_PATH,
            {"error": "model runner has unexpectedly stopped"},
            status=500,
        )
        with self.assertRaises(ServiceError) as caught:
            cs_ollama_api.generate(
                self.double.port, model="m", prompt="p", images=[], timeout=TIMEOUT_S
            )
        self.assertIn("HTTP 500", str(caught.exception))
        self.assertIn("unexpectedly stopped", str(caught.exception))

    def test_a_redirect_is_never_followed(self) -> None:
        self.double.replies[cs_ollama_api.TAGS_PATH] = Reply(
            302, b"", {"Location": "http://192.0.2.1/api/tags"}
        )
        with self.assertRaisesRegex(ServiceError, "HTTP 302"):
            cs_ollama_api.models(self.double.port, timeout=TIMEOUT_S)
        self.assertEqual(len(self.double.seen), 1)

    def test_a_slow_answer_times_out(self) -> None:
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(delay_s=30.0)
        with self.assertRaisesRegex(ServiceError, "did not answer"):
            cs_ollama_api.version(self.double.port, timeout=0.2)

    def test_a_port_nobody_listens_on_is_no_answer(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        with self.assertRaisesRegex(ServiceError, "did not answer"):
            cs_ollama_api.version(port, timeout=TIMEOUT_S)

    def test_a_broken_body_while_reading_is_no_answer(self) -> None:
        # A chunked answer whose chunk size is not hex: http.client raises an
        # HTTPException from the read itself, after the status line was accepted.
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(
            body=b"zz\r\n", headers={"Transfer-Encoding": "chunked"}
        )
        with self.assertRaisesRegex(ServiceError, "did not answer") as caught:
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)
        self.assertIsInstance(caught.exception.__cause__, http.client.HTTPException)

    def test_a_connection_dropped_while_reading_is_no_answer(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value.read.side_effect = ConnectionResetError(
            "reset by peer"
        )
        with (
            mock.patch.object(cs_ollama_api, "_opener") as opener,
            self.assertRaisesRegex(
                ServiceError, "did not answer /api/version: reset by peer"
            ) as caught,
        ):
            opener.return_value.open.return_value = response
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)
        self.assertIsInstance(caught.exception.__cause__, ConnectionResetError)
        self.assertEqual(self.double.seen, [])

    def test_a_body_that_is_not_json_is_refused(self) -> None:
        for body in (b"<html>", b"\xff\xfe"):
            self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(body=body)
            with (
                self.subTest(body=body),
                self.assertRaisesRegex(ServiceError, "is not JSON"),
            ):
                cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)

    def test_deep_nesting_never_crashes_the_client(self) -> None:
        # One interpreter parses this nesting and another runs out of recursion on it;
        # either way the client raises its own error, never anything else.
        body = b"[" * 100_000 + b"]" * 100_000
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(body=body)
        with self.assertRaises(ServiceError):
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)

    def test_nesting_too_deep_to_parse_is_refused(self) -> None:
        # How deep a parse may go depends on the interpreter, so the parser's
        # RecursionError is raised here rather than provoked. Only the client's own
        # reference to json is replaced, never json.loads for the whole process.
        self.double.answer(cs_ollama_api.VERSION_PATH, {"version": "0.12.3"})
        stand_in = mock.Mock(spec=["loads"])
        stand_in.loads.side_effect = RecursionError("too deep")
        with (
            mock.patch.object(cs_ollama_api, "json", stand_in),
            self.assertRaisesRegex(ServiceError, "is not JSON") as caught,
        ):
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)
        self.assertIsInstance(caught.exception.__cause__, RecursionError)

    def test_an_oversized_answer_is_refused(self) -> None:
        self.double.answer(cs_ollama_api.VERSION_PATH, {"version": "0.12.3"})
        with (
            mock.patch.object(cs_ollama_api, "MAX_RESPONSE_BYTES", 8),
            self.assertRaisesRegex(ServiceError, "is over 8 bytes"),
        ):
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)

    def test_a_trickling_body_still_hits_the_overall_deadline(self) -> None:
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(
            body=b'{"version":"0.12.3"}', trickle_s=0.04
        )
        with self.assertRaisesRegex(ServiceError, "did not answer"):
            cs_ollama_api.version(self.double.port, timeout=0.15)

    def test_a_trickling_error_body_still_hits_the_overall_deadline(self) -> None:
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(
            status=500, body=b'{"error":"slow error body"}', trickle_s=0.04
        )
        with self.assertRaisesRegex(ServiceError, "HTTP 500"):
            cs_ollama_api.version(self.double.port, timeout=0.15)

    def test_expired_deadline_stops_bounded_read_immediately(self) -> None:
        with self.assertRaises(TimeoutError):
            cs_ollama_api._read_bounded(io.BytesIO(b"abc"), 10, time.monotonic() - 1.0)

    def test_http_error_escapes_control_and_format_characters(self) -> None:
        self.double.replies[cs_ollama_api.VERSION_PATH] = Reply(
            status=500, body="bad \x1b[31mred\u202e!".encode()
        )
        with self.assertRaises(ServiceError) as caught:
            cs_ollama_api.version(self.double.port, timeout=TIMEOUT_S)
        message = str(caught.exception)
        self.assertNotIn("\x1b", message)
        self.assertNotIn("\u202e", message)
        self.assertIn("\\x1b", message)
        self.assertIn("\\u202e", message)


if __name__ == "__main__":
    unittest.main()
