"""The requests camsplit makes of the Ollama server it started, over loopback only.

Every request goes to http://127.0.0.1:<port> through the standard library's urllib, with
an opener that ignores every proxy setting and follows no redirect, so nothing it sends
can be routed off this machine. Each call takes its own timeout, which bounds the whole
request across connect and chunked reads by a wall-clock deadline, so a trickling server
cannot outlast it. Each answer is read up to MAX_RESPONSE_BYTES, and every way a call can
fail (no answer, a timeout, an HTTP error, a body that is not the JSON expected) raises
ServiceError. A model's answer is untrusted text: the caller cleans it.
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import IO

import cs_clip_txt
from cs_errors import ServiceError

#: The only address camsplit sends a request to.
LOOPBACK = "127.0.0.1"
#: The highest TCP port number.
MAX_PORT = 65535
#: The most bytes of one answer read: a caption, a version, or a model list is far less.
MAX_RESPONSE_BYTES = 1 << 20
#: Chunk size for bounded deadline reads.
_READ_CHUNK_BYTES = 64 * 1024
#: The most characters of an error answer's text a ServiceError carries.
ERROR_TAIL_CHARS = 300
#: The bytes of an error answer read to find those characters, at most four per one.
ERROR_READ_BYTES = ERROR_TAIL_CHARS * 4
#: The three endpoints camsplit uses.
VERSION_PATH, TAGS_PATH, GENERATE_PATH = "/api/version", "/api/tags", "/api/generate"
JSON_TYPE = "application/json"
#: The context, in tokens, a caption request asks the model for. Five frames at the
#: caption width come to about 5,500 tokens, and many vision models default to a 4,096
#: token context, which the server refuses such a request against.
CONTEXT_TOKENS = 8192


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so no answer can send a request elsewhere."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """None, so urllib raises the redirect as an HTTPError instead of following it."""
        return None


def _opener() -> urllib.request.OpenerDirector:
    """An opener with no proxy and no redirects, built for one request.

    An empty ProxyHandler mapping means no proxy, whatever the environment's proxy
    variables say. It is built per request rather than once at import, so a test that
    sets those variables reaches the opener a request actually uses.
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def url(port: int, path: str) -> str:
    """The loopback URL of `path` on `port`; ValueError for a port no server can hold."""
    if not 0 < port <= MAX_PORT:
        raise ValueError(f"a server port is 1 to {MAX_PORT}, not {port}")
    return f"http://{LOOPBACK}:{port}{path}"


def _set_remaining(stream: object, remaining: float) -> None:
    """Shrink `stream`'s underlying socket timeout to `remaining` seconds, when present."""
    fp = getattr(stream, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if isinstance(sock, socket.socket):
        sock.settimeout(remaining)


def _read_bounded(stream: IO[bytes], limit: int, deadline: float) -> bytes:
    """Read up to `limit` bytes from `stream` before `deadline`; TimeoutError past it."""
    read_chunk = (
        stream.read1 if isinstance(stream, http.client.HTTPResponse) else stream.read
    )
    chunks: list[bytes] = []
    received = 0
    while received < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out")
        _set_remaining(stream, remaining)
        chunk = read_chunk(min(_READ_CHUNK_BYTES, limit - received))
        if not chunk:
            break
        chunks.append(chunk)
        received += len(chunk)
    return b"".join(chunks)


def _read(port: int, path: str, *, timeout: float, body: bytes | None) -> bytes:
    """The raw answer to a GET (no body) or a POST of `body`; ServiceError on failure."""
    deadline = time.monotonic() + timeout
    request = urllib.request.Request(
        url(port, path), data=body, method="GET" if body is None else "POST",
        headers={} if body is None else {"Content-Type": JSON_TYPE},
    )  # fmt: skip
    try:
        with _opener().open(request, timeout=timeout) as response:
            raw = _read_bounded(response, MAX_RESPONSE_BYTES + 1, deadline)
    except urllib.error.HTTPError as exc:
        raise ServiceError(_refused(path, exc, deadline)) from exc
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        raise ServiceError(
            f"Ollama did not answer {path}: {cs_clip_txt.one_line(str(reason))}"
        ) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ServiceError(
            f"Ollama's answer to {path} is over {MAX_RESPONSE_BYTES} bytes"
        )
    return raw


def _refused(path: str, exc: urllib.error.HTTPError, deadline: float) -> str:
    """An HTTP error answer in words: its status and the sanitized start of its text."""
    with exc:
        stream: IO[bytes] = exc.fp if exc.fp is not None else exc
        try:
            raw = _read_bounded(stream, ERROR_READ_BYTES, deadline)
        except (OSError, http.client.HTTPException):
            raw = b""
    text = raw.decode("utf-8", errors="replace")
    start = cs_clip_txt.one_line(text)[:ERROR_TAIL_CHARS]
    return f"Ollama answered {path} with HTTP {exc.code}: {start}"


def _json(port: int, path: str, *, timeout: float, body: bytes | None = None) -> object:
    """The answer to one request, parsed as JSON; ServiceError when it is not JSON."""
    raw = _read(port, path, timeout=timeout, body=body)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        # ValueError covers a bad encoding and bad JSON; RecursionError, absurd nesting.
        raise ServiceError(f"Ollama's answer to {path} is not JSON") from exc


def version(port: int, *, timeout: float) -> str:
    """The running server's version, from GET /api/version."""
    doc = _json(port, VERSION_PATH, timeout=timeout)
    found = doc.get("version") if isinstance(doc, dict) else None
    if not isinstance(found, str):
        raise ServiceError(f"Ollama's answer to {VERSION_PATH} names no version")
    return found


def models(port: int, *, timeout: float) -> tuple[str, ...]:
    """The name of every model the server holds, from GET /api/tags."""
    doc = _json(port, TAGS_PATH, timeout=timeout)
    listed = doc.get("models") if isinstance(doc, dict) else None
    if not isinstance(listed, list):
        raise ServiceError(f"Ollama's answer to {TAGS_PATH} lists no models")
    names: list[str] = []
    for item in listed:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str):
            raise ServiceError(f"Ollama's answer to {TAGS_PATH} holds a nameless model")
        names.append(name)
    return tuple(names)


def generate(
    port: int, *, model: str, prompt: str, images: Sequence[bytes], timeout: float
) -> str:
    """The model's answer to `prompt` about `images`, asked once, at temperature 0.

    The images go base64-encoded in one request with streaming off, so the answer comes
    back whole, and with a context of CONTEXT_TOKENS, so all of them fit; `timeout`
    bounds each blocking step of the request, the model's first load included.
    """
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "images": [base64.b64encode(image).decode("ascii") for image in images],
            "stream": False,
            "options": {"temperature": 0, "num_ctx": CONTEXT_TOKENS},
        }
    ).encode("utf-8")
    doc = _json(port, GENERATE_PATH, timeout=timeout, body=body)
    answer = doc.get("response") if isinstance(doc, dict) else None
    if not isinstance(answer, str):
        raise ServiceError(f"Ollama's answer to {GENERATE_PATH} holds no response text")
    return answer
