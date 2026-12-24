"""A stand-in Ollama server for the suites: a loopback HTTP server with canned answers.

`OllamaDouble` answers each path with the reply a test set, notes every request, and can
hold an answer back, so a timeout can be shown. It listens on 127.0.0.1 only and holds
no tests.
"""

from __future__ import annotations

import http.server
import json
import threading
from dataclasses import dataclass, field
from typing import Any

#: Seconds the serving thread is given to stop when the double closes.
STOP_WAIT_S = 5.0
#: Seconds between the serving loop's checks for a stop: closing waits out one of them,
#: and the standard library's half second would be paid by every test that uses a double.
POLL_S = 0.02
#: The answer to a path no test set.
NOT_FOUND = b'{"error": "not found"}'


@dataclass
class Reply:
    """One canned answer: its HTTP status, body, extra headers, and a delay before it."""

    status: int = 200
    body: bytes = b"{}"
    headers: dict[str, str] = field(default_factory=dict)
    delay_s: float = 0.0
    trickle_s: float = 0.0


@dataclass(frozen=True)
class Seen:
    """One request the double received."""

    method: str
    path: str
    body: bytes


class OllamaDouble:
    """A loopback server answering by path; use it as a context manager."""

    def __init__(self) -> None:
        """Bind a free loopback port; serving starts on entering the context."""
        self.replies: dict[str, Reply] = {}
        self.seen: list[Seen] = []
        # Set on close, so a held answer stops waiting and its thread ends at once.
        self.closing = threading.Event()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.server.block_on_close = False
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": POLL_S},
            daemon=True,
        )

    def answer(self, path: str, doc: object, status: int = 200) -> None:
        """Answer `path` with `doc` as JSON, and `status`."""
        self.replies[path] = Reply(status, json.dumps(doc).encode("utf-8"))

    def _handler(self) -> type[http.server.BaseHTTPRequestHandler]:
        """The request handler class, bound to this double."""
        double = self

        class Handler(http.server.BaseHTTPRequestHandler):
            """Note the request, wait out any delay, and send the canned reply."""

            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                double.seen.append(Seen(self.command, self.path, body))
                reply = double.replies.get(self.path, Reply(404, NOT_FOUND))
                double.closing.wait(reply.delay_s)
                self.send_response(reply.status)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(reply.body)))
                self.end_headers()
                if reply.trickle_s > 0:
                    for offset in range(len(reply.body)):
                        if double.closing.wait(reply.trickle_s):
                            return
                        try:
                            self.wfile.write(reply.body[offset : offset + 1])
                            self.wfile.flush()
                        except OSError:
                            return
                else:
                    self.wfile.write(reply.body)

            def do_GET(self) -> None:
                """Answer a GET."""
                self._serve()

            def do_POST(self) -> None:
                """Answer a POST."""
                self._serve()

            def log_message(self, format: str, *args: Any) -> None:
                """Print nothing: a suite's output stays its own."""

        return Handler

    def __enter__(self) -> OllamaDouble:
        """Start serving."""
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        """Release held answers, stop serving, and close the port."""
        self.closing.set()
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=STOP_WAIT_S)
