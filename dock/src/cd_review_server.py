"""Loopback-only browser pop-out server for Camsplit.app's Review boundaries action.

Serves `app/web/` on `127.0.0.1:0` with a per-session CSRF token (`X-Review-Token`)
injected into `index.html`, validates `Host`, `Origin`, and `Sec-Fetch-Site` headers,
pins `run_dir` and `tape` to the launched session, and dispatches actions to
`csa_actions.dispatch` so the Dock app provides interactive boundary review without a
second macOS app or Dock icon.

Trust boundary: `Host`, `Origin`, `Sec-Fetch-Site`, CSP, and token checks protect against
websites, clickjacking, and DNS rebinding while the review tab is open. Same-machine
multi-user isolation is out of scope for this single-user personal desktop app (matching
camsplit's loopback Ollama server).
"""

from __future__ import annotations

import hmac
import http.server
import json
import os
import secrets
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from email.message import Message
from pathlib import Path
from typing import Final

import cd_review_tape

_PROJECT: Final = Path(__file__).resolve().parents[2]
_WEB_ROOT: Final = _PROJECT / "app" / "web"
_APP_SRC: Final = _PROJECT / "app" / "cs_app" / "src"

#: Actions accepted over POST /api/action (matching csa_actions.ACTIONS + choose-tape).
ALLOWED_ACTIONS: Final = frozenset(
    {
        "load-run",
        "update-plan",
        "cut-plan",
        "clean-clips",
        "categorize-clips",
        "replan-run",
        "compare-clip",
        "keep-outputs",
        "choose-tape",
        "doctor",
        "setup-models",
    }
)
#: Actions that require `request["run_dir"]` to match the session's run folder.
_RUN_SCOPED_ACTIONS: Final = frozenset(
    {
        "load-run",
        "update-plan",
        "cut-plan",
        "clean-clips",
        "categorize-clips",
        "replan-run",
        "compare-clip",
        "keep-outputs",
    }
)
#: Actions that also require `request["tape"]` to match the session's pinned tape.
_TAPE_SCOPED_ACTIONS: Final = frozenset({"cut-plan", "compare-clip"})
#: Keys allowed in server-pinned global defaults forwarded to doctor / setup-models.
_DOCTOR_DEFAULT_KEYS: Final = frozenset(
    {"work", "whisper_model", "vad_model", "ollama_models", "caption_model"}
)
_SETUP_DEFAULT_KEYS: Final = frozenset(
    {"whisper_model", "vad_model", "ollama_models", "caption_model"}
)
#: Static asset subdirectories and their fixed MIME types (no active HTML/SVG serving).
_ASSET_MIME: Final[dict[tuple[str, str], str]] = {
    ("css", ".css"): "text/css; charset=utf-8",
    ("js", ".js"): "text/javascript; charset=utf-8",
}
#: Maximum JSON request body accepted by POST /api/action (2 MiB).
MAX_BODY_BYTES: Final = 2 * 1024 * 1024
#: Maximum static asset byte size served from app/web/ (2 MiB).
MAX_ASSET_BYTES: Final = 2 * 1024 * 1024
#: Per-connection socket timeout so stalled clients cannot pin handler threads.
SOCKET_TIMEOUT_SECONDS: Final = 10
#: Header carrying the per-session CSRF token.
TOKEN_HEADER: Final = "X-Review-Token"
#: Strict CSP for the served review page (inline data: JPEG thumbnails only, no framing).
_CSP: Final = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

type Dispatcher = Callable[[str, Mapping[str, object]], dict[str, object]]
type Opener = Callable[[Sequence[str]], object]


inject_meta: Final = cd_review_tape.inject_meta


def is_valid_host(host: str | None, port: int) -> bool:
    """True only when HTTP `Host` matches `127.0.0.1:<port>` (blocks DNS rebinding)."""
    return host == f"127.0.0.1:{port}"


def is_valid_fetch_site(fetch_site: str | None) -> bool:
    """True when `Sec-Fetch-Site` is absent or strictly same-origin / direct navigation."""
    return fetch_site is None or fetch_site in ("same-origin", "none")


def is_valid_post_origin(origin: str | None, fetch_site: str | None, port: int) -> bool:
    """True when `Origin` and `Sec-Fetch-Site` headers (if present) match loopback."""
    if origin is not None and origin != f"http://127.0.0.1:{port}":
        return False
    return is_valid_fetch_site(fetch_site)


def tokens_match(given: str | None, expected: str) -> bool:
    """Constant-time token check safe against non-ASCII Latin-1 header values."""
    if given is None:
        return False
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def _single_header(headers: Message, name: str) -> tuple[bool, str | None]:
    """Return `(ok, value)` for *name*; `ok` is False when duplicate headers are sent."""
    values = headers.get_all(name)
    if not values:
        return True, None
    if len(values) > 1:
        return False, None
    return True, values[0]


def safe_asset(root: Path, rel: str) -> tuple[Path, str] | None:
    """Resolve an allowlisted static asset (`css/*.css`, `js/*.js`) inside *root*, or None."""
    if "\x00" in rel or "\\" in rel:
        return None
    parts = [p for p in rel.lstrip("/").split("/") if p]
    if len(parts) != 2 or parts[0] in (".", "..") or parts[1] in (".", ".."):
        return None
    folder, filename = parts
    suffix = Path(filename).suffix.lower()
    ctype = _ASSET_MIME.get((folder, suffix))
    if ctype is None:
        return None
    candidate = root / folder / filename
    if candidate.is_symlink():
        return None
    real_root = Path(os.path.realpath(root))
    target = Path(os.path.realpath(candidate))
    if not target.is_relative_to(real_root) or not target.is_file():
        return None
    return target, ctype


def _reject_json_constant(token: str) -> object:
    """Reject non-standard JSON constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"invalid JSON constant: {token}")


def _read_regular_bytes(path: Path) -> bytes | None:
    """Read *path* up to MAX_ASSET_BYTES without following symlinks or blocking on FIFOs."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            data = stream.read(MAX_ASSET_BYTES + 1)
            return None if len(data) > MAX_ASSET_BYTES else data
    finally:
        if fd >= 0:
            os.close(fd)


def _pinned_global_body(
    action: str, global_defaults: Mapping[str, object] | None
) -> dict[str, object]:
    """Filter server-pinned *global_defaults* down to the keys *action* accepts."""
    if not global_defaults:
        return {}
    allowed = _DOCTOR_DEFAULT_KEYS if action == "doctor" else _SETUP_DEFAULT_KEYS
    return {k: v for k, v in global_defaults.items() if k in allowed and v is not None}


def handle_action(
    *,
    token: str,
    given_token: str | None,
    payload: Mapping[str, object],
    dispatcher: Dispatcher,
    run_dir: Path,
    tape: Path,
    global_defaults: Mapping[str, object] | None = None,
    session_tape: list[Path] | None = None,
    tape_picker: Callable[[], Path | None] = cd_review_tape.pick_tape_native,
) -> tuple[int, dict[str, object]]:
    """Validate CSRF token, action, and session scope; dispatch and return `(status, body)`."""
    msg_id = payload.get("id")
    if not tokens_match(given_token, token):
        return 403, {
            "id": msg_id,
            "ok": False,
            "error": {"kind": "native", "detail": "invalid review token"},
        }
    action = payload.get("action")
    request = payload.get("request")
    if not isinstance(action, str) or action not in ALLOWED_ACTIONS:
        return 200, {
            "id": msg_id,
            "ok": False,
            "error": {
                "kind": "unknown-action",
                "detail": f"unknown action {action!r}",
            },
        }
    if action == "choose-tape":
        return cd_review_tape.handle_choose_tape(msg_id, session_tape, tape_picker)
    current_tape = session_tape[0] if session_tape else tape
    body: Mapping[str, object] = request if isinstance(request, Mapping) else {}
    if action in _RUN_SCOPED_ACTIONS:
        if body.get("run_dir") != str(run_dir):
            return 403, {
                "id": msg_id,
                "ok": False,
                "error": {"kind": "native", "detail": "run_dir does not match session"},
            }
        if action in _TAPE_SCOPED_ACTIONS and body.get("tape") != str(current_tape):
            return 403, {
                "id": msg_id,
                "ok": False,
                "error": {"kind": "native", "detail": "tape does not match session"},
            }
        if action == "keep-outputs" and (
            not global_defaults or not global_defaults.get("keep_dest")
        ):
            return 403, {
                "id": msg_id,
                "ok": False,
                "error": {
                    "kind": "native",
                    "detail": "keep destination is not configured",
                },
            }
        body = cd_review_tape.apply_session_defaults(action, body, global_defaults)
    else:
        # Global actions (`doctor`, `setup-models`) use only server-pinned defaults.
        body = _pinned_global_body(action, global_defaults)
    try:
        reply = dispatcher(action, body)
    except Exception:  # noqa: BLE001 - sanitize unexpected backend failures in bridge envelope
        return 200, {
            "id": msg_id,
            "ok": False,
            "error": {"kind": "backend", "detail": "backend error"},
        }
    return 200, {"id": msg_id, "ok": True, "reply": reply}


def make_handler(
    *,
    token: str,
    port: int,
    index_bytes: bytes,
    web_root: Path,
    run_dir: Path,
    tape: Path,
    dispatcher: Dispatcher,
    dispatch_lock: threading.Lock | None = None,
    close_event: threading.Event | None = None,
    global_defaults: Mapping[str, object] | None = None,
    session_tape: list[Path] | None = None,
    tape_picker: Callable[[], Path | None] = cd_review_tape.pick_tape_native,
) -> type[http.server.BaseHTTPRequestHandler]:
    """Build a request handler class bound to one loopback review session."""
    lock = dispatch_lock if dispatch_lock is not None else threading.Lock()
    close_started = close_event if close_event is not None else threading.Event()
    tape_holder = session_tape if session_tape is not None else [tape]

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = SOCKET_TIMEOUT_SECONDS

        def log_message(self, format: str, *args: object) -> None:
            return

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", _CSP)
            self.end_headers()
            self.wfile.write(body)

        def _check_host(self) -> bool:
            ok, host = _single_header(self.headers, "Host")
            if not ok or not is_valid_host(host, port):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_host():
                return
            ok_fs, fetch_site = _single_header(self.headers, "Sec-Fetch-Site")
            if not ok_fs or not is_valid_fetch_site(fetch_site):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, index_bytes, "text/html; charset=utf-8")
                return
            found = safe_asset(web_root, path)
            if found is None:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            asset, ctype = found
            data = _read_regular_bytes(asset)
            if data is None:  # pragma: no cover - TOCTOU disappearance after safe_asset
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            self._send(200, data, ctype)

        def do_POST(self) -> None:
            if not self._check_host():
                return
            ok_org, origin = _single_header(self.headers, "Origin")
            ok_fs, fetch_site = _single_header(self.headers, "Sec-Fetch-Site")
            if (
                not ok_org
                or not ok_fs
                or not is_valid_post_origin(origin, fetch_site, port)
            ):
                self._send(403, b"{}", "application/json")
                return
            ok_tok, given = _single_header(self.headers, TOKEN_HEADER)
            if not ok_tok or not tokens_match(given, token):
                self._send(403, b"{}", "application/json")
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/close":
                self._send(200, b'{"ok":true}', "application/json")
                if not close_started.is_set():
                    close_started.set()
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if path != "/api/action":
                self._send(404, b"{}", "application/json")
                return
            if self.headers.get("Transfer-Encoding") is not None:
                self._send(400, b"{}", "application/json")
                return
            ok_len, raw_len = _single_header(self.headers, "Content-Length")
            if (
                not ok_len
                or raw_len is None
                or not (raw_len.isascii() and raw_len.isdigit())
            ):
                self._send(400, b"{}", "application/json")
                return
            length = int(raw_len)
            if length > MAX_BODY_BYTES:
                self._send(413, b"{}", "application/json")
                return
            raw = self.rfile.read(length)
            try:
                payload = json.loads(
                    raw.decode("utf-8"), parse_constant=_reject_json_constant
                )
            except (ValueError, RecursionError):
                self._send(400, b"{}", "application/json")
                return
            if not isinstance(payload, Mapping):
                self._send(400, b"{}", "application/json")
                return
            with lock:
                if close_started.is_set():
                    self._send(503, b"{}", "application/json")
                    return
                code, reply = handle_action(
                    token=token,
                    given_token=given,
                    payload=payload,
                    dispatcher=dispatcher,
                    run_dir=run_dir,
                    tape=tape,
                    global_defaults=global_defaults,
                    session_tape=tape_holder,
                    tape_picker=tape_picker,
                )
            try:
                encoded = json.dumps(reply, allow_nan=False).encode("utf-8")
            except ValueError:
                self._send(500, b"{}", "application/json")
                return
            self._send(code, encoded, "application/json")

    return Handler


def _default_dispatcher() -> Dispatcher:  # pragma: no cover - live backend loader
    """Import `csa_actions.dispatch` lazily so pure unit tests need no app bootstrap."""
    if str(_APP_SRC) not in sys.path:
        sys.path.insert(0, str(_APP_SRC))
    import csa_actions

    return csa_actions.dispatch


def serve_review(
    run_dir: Path,
    tape: Path,
    opener: Opener,
    *,
    open_bin: str = "/usr/bin/open",
    global_defaults: Mapping[str, object] | None = None,
) -> int:  # pragma: no cover - live browser launch and server lifecycle seam
    """Start a loopback review server for *run_dir* / *tape*, open in browser, serve until stop."""
    token = secrets.token_hex(32)
    dispatcher = _default_dispatcher()
    dispatch_lock = threading.Lock()
    index_src = (_WEB_ROOT / "index.html").read_text(encoding="utf-8")
    raw_keep = global_defaults.get("keep_dest") if global_defaults else None
    keep_dest = raw_keep if isinstance(raw_keep, str) and raw_keep else None
    index_bytes = inject_meta(
        index_src, token=token, run_dir=run_dir, tape=tape, keep_dest=keep_dest
    ).encode("utf-8")
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), http.server.BaseHTTPRequestHandler
    )
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(
        token=token,
        port=port,
        index_bytes=index_bytes,
        web_root=_WEB_ROOT,
        run_dir=run_dir,
        tape=tape,
        dispatcher=dispatcher,
        dispatch_lock=dispatch_lock,
        global_defaults=global_defaults,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        try:
            opener([open_bin, "--", url])
        except (OSError, subprocess.SubprocessError) as error:
            print(f"open: {error}", file=sys.stderr)
            return 1
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Drain any in-flight backend write before closing and returning to exit.
        with dispatch_lock:
            server.server_close()
    print("reviewed 1", file=sys.stdout)
    return 0
