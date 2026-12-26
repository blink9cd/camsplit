"""Real loopback HTTP security tests for cd_review_server.make_handler."""

from __future__ import annotations

import http.client
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402, F401 - side effect puts dock/src on sys.path

import cd_review_server  # noqa: E402 - on sys.path through dock_case

_RUN = Path("/work/tape/run-01")
_TAPE = Path("/inputs/tape.mp4")


class ReviewServerLoopbackTest(unittest.TestCase):
    """Real loopback HTTP tests exercising make_handler end to end."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.web_root = Path(self._tmp.name) / "web"
        (self.web_root / "js").mkdir(parents=True)
        (self.web_root / "css").mkdir(parents=True)
        (self.web_root / "js" / "app.js").write_text(
            "console.log('ok');\n", encoding="utf-8", newline="\n"
        )
        (self.web_root / "css" / "app.css").write_text(
            "body{}\n", encoding="utf-8", newline="\n"
        )
        # Real file outside web_root plus a symlink inside js/ pointing to it.
        self.outside = Path(self._tmp.name) / "outside.js"
        self.outside.write_text("SECRET\n", encoding="utf-8", newline="\n")
        (self.web_root / "js" / "escape.js").symlink_to(self.outside)
        self.token = "session-secret-token"
        self.run_dir = _RUN
        self.tape = _TAPE
        self.dispatcher = mock.Mock(
            return_value={
                "schema": 1,
                "exit": 0,
                "result": {
                    "boundaries": [{"thumb_before": "data:image/jpeg;base64,AAAA"}]
                },
            }
        )
        index_bytes = cd_review_server.inject_meta(
            "<html><head></head><body>ok</body></html>",
            token=self.token,
            run_dir=self.run_dir,
            tape=self.tape,
        ).encode("utf-8")
        self.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), http.server.BaseHTTPRequestHandler
        )
        self.port = self.server.server_address[1]
        self.close_event = threading.Event()
        self.server.RequestHandlerClass = cd_review_server.make_handler(
            token=self.token,
            port=self.port,
            index_bytes=index_bytes,
            web_root=self.web_root,
            run_dir=self.run_dir,
            tape=self.tape,
            dispatcher=self.dispatcher,
            close_event=self.close_event,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: list[tuple[str, str]] | dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True)
            items = (
                list(headers.items())
                if isinstance(headers, dict)
                else list(headers or [])
            )
            has_cl = any(k.lower() == "content-length" for k, _ in items)
            for key, value in items:
                conn.putheader(key, value)
            if body is not None and not has_cl:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def _good_host(self) -> str:
        return f"127.0.0.1:{self.port}"

    def _assert_rejected_post(
        self,
        path: str,
        *,
        headers: list[tuple[str, str]] | dict[str, str],
        body: bytes | None = None,
    ) -> None:
        try:
            status, _, _ = self._request("POST", path, headers=headers, body=body)
        except (ConnectionResetError, ConnectionAbortedError):
            # Windows may reset the loopback socket when the server rejects a POST
            # before draining its request body.
            return
        self.assertEqual(status, 403)

    def test_host_and_fetch_site_validation_on_get_and_post(self) -> None:
        host = self._good_host()
        bad_hosts: list[list[tuple[str, str]]] = [
            [],
            [("Host", f"example.com:{self.port}")],
            [("Host", "127.0.0.1:1")],
            [("Host", host), ("Host", "example.com")],
        ]
        for hdrs in bad_hosts:
            for path in ("/", "/js/app.js"):
                status, _, _ = self._request("GET", path, headers=hdrs)
                self.assertEqual(status, 403)
            for path in ("/api/action", "/api/close"):
                self._assert_rejected_post(
                    path,
                    headers=[*hdrs, ("X-Review-Token", self.token)],
                    body=b"{}",
                )
        status, _, _ = self._request(
            "GET", "/", headers={"Host": host, "Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(status, 403)

    def test_post_origin_and_token_guards_on_action_and_close(self) -> None:
        host = self._good_host()
        for path in ("/api/action", "/api/close"):
            for bad_origin in ("http://example.com", "null", "http://127.0.0.1:9999"):
                self._assert_rejected_post(
                    path,
                    headers={
                        "Host": host,
                        "Origin": bad_origin,
                        "X-Review-Token": self.token,
                    },
                    body=b"{}",
                )
            self._assert_rejected_post(
                path,
                headers={
                    "Host": host,
                    "Sec-Fetch-Site": "cross-site",
                    "X-Review-Token": self.token,
                },
                body=b"{}",
            )
            for bad_tok in (
                [],
                [("X-Review-Token", "wrong")],
                [("X-Review-Token", "\xe9")],
            ):
                self._assert_rejected_post(
                    path,
                    headers=[
                        ("Host", host),
                        ("Content-Length", "not-a-number"),
                        *bad_tok,
                    ],
                )

    def test_get_page_reload_assets_headers_and_traversal_block(self) -> None:
        host = self._good_host()
        for path in ("/", "/index.html", "/"):
            status, hdrs, data = self._request("GET", path, headers={"Host": host})
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get("Cache-Control"), "no-store")
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
            self.assertEqual(hdrs.get("Cross-Origin-Resource-Policy"), "same-origin")
            self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
            self.assertEqual(hdrs.get("Content-Security-Policy"), cd_review_server._CSP)
            self.assertIn(self.token.encode("utf-8"), data)
        status, hdrs, data = self._request("GET", "/js/app.js", headers={"Host": host})
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("Content-Type"), "text/javascript; charset=utf-8")
        self.assertIn(b"console.log", data)
        status, hdrs, _ = self._request("GET", "/css/app.css", headers={"Host": host})
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("Content-Type"), "text/css; charset=utf-8")
        self.assertTrue(self.outside.is_file())
        for bad in (
            "/../outside.js",
            "/js/escape.js",
            "/js/missing.js",
            "/./index.html",
        ):
            status, _, data = self._request("GET", bad, headers={"Host": host})
            self.assertEqual(status, 404, bad)
            self.assertNotIn(b"SECRET", data)

    def test_post_action_errors_scope_sanitization_and_close(self) -> None:
        host = self._good_host()
        base = {
            "Host": host,
            "Origin": f"http://{host}",
            "Sec-Fetch-Site": "same-origin",
            "X-Review-Token": self.token,
        }
        status, _, _ = self._request("POST", "/api/unknown", headers=base, body=b"{}")
        self.assertEqual(status, 404)
        status, _, _ = self._request(
            "POST",
            "/api/action",
            headers={**base, "Transfer-Encoding": "chunked"},
        )
        self.assertEqual(status, 400)
        for bad_cl in (
            [("Content-Length", "abc")],
            [("Content-Length", "-1")],
            [("Content-Length", "+2")],
            [("Content-Length", "2"), ("Content-Length", "2")],
        ):
            status, _, _ = self._request(
                "POST",
                "/api/action",
                headers=[*base.items(), *bad_cl],
            )
            self.assertEqual(status, 400)
        status, _, _ = self._request(
            "POST",
            "/api/action",
            headers={
                **base,
                "Content-Length": str(cd_review_server.MAX_BODY_BYTES + 1),
            },
        )
        self.assertEqual(status, 413)
        for bad_body in (
            b"{not json",
            b"[1, 2]",
            (b"[" * 2000) + (b"]" * 2000),
        ):
            status, _, _ = self._request(
                "POST", "/api/action", headers=base, body=bad_body
            )
            self.assertEqual(status, 400)
        for req in (
            {"id": "1", "action": "load-run", "request": {"run_dir": "/other/run"}},
            {"id": "2", "action": "update-plan", "request": {"run_dir": "/other/run"}},
            {
                "id": "3",
                "action": "cut-plan",
                "request": {"run_dir": str(self.run_dir), "tape": "/other/tape.mp4"},
            },
        ):
            status, _, _ = self._request(
                "POST",
                "/api/action",
                headers=base,
                body=json.dumps(req).encode("utf-8"),
            )
            self.assertEqual(status, 403)
        for global_act in ("doctor", "setup-models"):
            self.dispatcher.reset_mock()
            status, _, _ = self._request(
                "POST",
                "/api/action",
                headers=base,
                body=json.dumps(
                    {"id": "g", "action": global_act, "request": {"work": "/etc"}}
                ).encode("utf-8"),
            )
            self.assertEqual(status, 200)
            self.dispatcher.assert_called_once_with(global_act, {})
        status, _, data = self._request(
            "POST",
            "/api/action",
            headers=base,
            body=json.dumps(
                {
                    "id": "4",
                    "action": "load-run",
                    "request": {"run_dir": str(self.run_dir)},
                }
            ).encode("utf-8"),
        )
        self.assertEqual(status, 200)
        parsed = json.loads(data.decode("utf-8"))
        self.assertTrue(parsed["ok"])
        self.assertEqual(
            parsed["reply"]["result"]["boundaries"][0]["thumb_before"],
            "data:image/jpeg;base64,AAAA",
        )
        self.dispatcher.side_effect = RuntimeError("secret /private/path")
        status, _, data = self._request(
            "POST",
            "/api/action",
            headers=base,
            body=json.dumps({"id": "5", "action": "doctor", "request": {}}).encode(
                "utf-8"
            ),
        )
        self.assertEqual(status, 200)
        self.assertNotIn(b"private", data)
        self.close_event.set()
        self.dispatcher.reset_mock()
        status, _, _ = self._request(
            "POST",
            "/api/action",
            headers=base,
            body=json.dumps({"id": "6", "action": "doctor", "request": {}}).encode(
                "utf-8"
            ),
        )
        self.assertEqual(status, 503)
        self.dispatcher.assert_not_called()
        status, _, data = self._request("POST", "/api/close", headers=base, body=b"")
        self.assertEqual(status, 200)
        self.assertTrue(self.thread.is_alive())
        self.close_event.clear()
        status, _, data = self._request("POST", "/api/close", headers=base, body=b"")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data.decode("utf-8")), {"ok": True})
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(
            cd_review_server._read_regular_bytes(self.web_root / "css" / "app.css"),
            b"body{}\n",
        )


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
