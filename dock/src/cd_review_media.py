"""Safe path-jailed `.mp4` clip streaming for the loopback review server.

Resolves clip relative paths strictly inside the active library folder (refusing
symlinks, path traversal, and non-`.mp4` files) and parses single HTTP `Range` headers
so `<video controls>` playback and scrubbing work cleanly over loopback.
"""

from __future__ import annotations

import http.server
import os
import stat
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import parse_qs, urlsplit

#: Chunk size for streaming video bytes to the HTTP response socket (64 KiB).
STREAM_CHUNK_BYTES: Final = 64 * 1024
#: Maximum decimal digits accepted for HTTP Range / Content-Length integers.
MAX_INT_DIGITS: Final = 20
#: Library actions forwarded through the loopback review server.
LIBRARY_ACTIONS: Final = frozenset(
    {"load-library", "preview-recategorize", "apply-recategorize", "compile-library"}
)
#: Library actions that require `categorized_dir` to match the currently loaded library.
_SESSION_BOUND_LIBRARY_ACTIONS: Final = frozenset(
    {"preview-recategorize", "apply-recategorize", "compile-library"}
)


def parse_bounded_uint(raw: str) -> int | None:
    """Parse an ASCII unsigned integer with at most ``MAX_INT_DIGITS`` digits, or None."""
    if not raw or len(raw) > MAX_INT_DIGITS or not (raw.isascii() and raw.isdigit()):
        return None
    return int(raw)


def confine_library_dir(raw_dir: object, work_dir: Path | None) -> Path | None:
    """Resolve *raw_dir* strictly inside *work_dir*, or return None."""
    if (
        work_dir is None
        or not isinstance(raw_dir, str)
        or not raw_dir.strip()
        or "\x00" in raw_dir
        or "\x00" in str(work_dir)
        or not Path(raw_dir).is_absolute()
    ):
        return None
    real_work = Path(os.path.realpath(work_dir))
    real_target = Path(os.path.realpath(raw_dir))
    if real_target == real_work or not real_target.is_relative_to(real_work):
        return None
    return real_target


def validate_library_request(
    action: str,
    body: Mapping[str, object],
    work_dir: Path | None,
    session_library: list[Path | None] | None,
) -> tuple[bool, str]:
    """Enforce work-folder confinement and loaded-library matching for *action*."""
    if work_dir is None:
        return False, "work folder is not configured"
    confined = confine_library_dir(body.get("categorized_dir"), work_dir)
    if confined is None:
        return False, "categorized_dir is outside the work folder"
    if action in _SESSION_BOUND_LIBRARY_ACTIONS:
        loaded = session_library[0] if session_library else None
        if loaded is None or Path(os.path.realpath(loaded)) != confined:
            return False, "categorized_dir does not match loaded library"
    return True, ""


def safe_clip(library_dir: Path | None, rel_raw: str) -> Path | None:
    """Resolve a regular non-symlink `.mp4` inside *library_dir*, or return None."""
    if (
        library_dir is None
        or not rel_raw
        or "\x00" in rel_raw
        or "\\" in rel_raw
        or ":" in rel_raw
    ):
        return None
    rel = PurePosixPath(rel_raw)
    if rel.is_absolute() or ".." in rel.parts or "." in rel.parts:
        return None
    if rel.suffix.lower() != ".mp4":
        return None
    real_root = Path(os.path.realpath(library_dir))
    cur = library_dir
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    target = Path(os.path.realpath(cur))
    if not target.is_relative_to(real_root) or not target.is_file():
        return None
    return target


def parse_byte_range(header: str, total_size: int) -> tuple[int, int] | None:
    """Parse one single `bytes=start-end` Range header against *total_size*, or None."""
    if total_size <= 0 or not header.startswith("bytes="):
        return None
    spec = header[len("bytes=") :].strip()
    if "," in spec or "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    if not start_s and not end_s:
        return None
    if not start_s:
        suffix = parse_bounded_uint(end_s)
        if suffix is None or suffix <= 0:
            return None
        start = max(0, total_size - suffix)
        return start, total_size - 1
    start_val = parse_bounded_uint(start_s)
    if start_val is None or start_val >= total_size:
        return None
    if not end_s:
        return start_val, total_size - 1
    end_val = parse_bounded_uint(end_s)
    if end_val is None:
        return None
    end = min(end_val, total_size - 1)
    if end < start_val:
        return None
    return start_val, end


def record_loaded_library(
    action: str,
    reply: Mapping[str, object],
    session_library: list[Path | None] | None,
) -> None:
    """Update *session_library* when `load-library` succeeds."""
    if action != "load-library" or session_library is None or reply.get("exit") != 0:
        return
    result = reply.get("result")
    if isinstance(result, Mapping):
        raw_dir = result.get("categorized_dir")
        if isinstance(raw_dir, str) and raw_dir:
            session_library[0] = Path(os.path.realpath(raw_dir))


def _send_clip_security_headers(handler: http.server.BaseHTTPRequestHandler) -> None:
    """Attach defensive response headers to `/api/clip` responses."""
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Security-Policy", "default-src 'none'")


def serve_clip_request(
    handler: http.server.BaseHTTPRequestHandler,
    *,
    raw_path: str,
    expected_token: str,
    library_dir: Path | None,
    tokens_match_fn: object,
    send_error_fn: object,
    head_only: bool = False,
) -> None:
    """Serve `GET`/`HEAD /api/clip?path=<rel>&token=<tok>` with optional HTTP Range support."""
    query = parse_qs(urlsplit(raw_path).query, keep_blank_values=True)
    tok_vals = query.get("token")
    path_vals = query.get("path")
    given_tok = tok_vals[0] if tok_vals and len(tok_vals) == 1 else None
    rel_raw = path_vals[0] if path_vals and len(path_vals) == 1 else ""
    assert callable(tokens_match_fn) and callable(send_error_fn)
    if not tokens_match_fn(given_tok, expected_token):
        send_error_fn(403, b"forbidden", "text/plain; charset=utf-8")
        return
    target = safe_clip(library_dir, rel_raw)
    if target is None:
        send_error_fn(404, b"not found", "text/plain; charset=utf-8")
        return
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(target, flags)
    except OSError:
        send_error_fn(404, b"not found", "text/plain; charset=utf-8")
        return
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            send_error_fn(404, b"not found", "text/plain; charset=utf-8")
            return
        total = info.st_size
        get_all = getattr(handler.headers, "get_all", None)
        if callable(get_all):
            range_vals = get_all("Range")
            if range_vals and len(range_vals) > 1:
                send_error_fn(400, b"bad request", "text/plain; charset=utf-8")
                return
            range_hdr: str | None = range_vals[0] if range_vals else None
        else:
            range_hdr = handler.headers.get("Range")
        if range_hdr is not None:
            parsed = parse_byte_range(range_hdr, total)
            if parsed is None:
                handler.send_response(416)
                handler.send_header("Content-Range", f"bytes */{total}")
                _send_clip_security_headers(handler)
                handler.end_headers()
                return
            start, end = parsed
            length = end - start + 1
            handler.send_response(206)
            handler.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        else:
            start, length = 0, total
            handler.send_response(200)
        handler.send_header("Content-Type", "video/mp4")
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Length", str(length))
        _send_clip_security_headers(handler)
        handler.end_headers()
        if head_only:
            return
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            stream.seek(start)
            remaining = length
            while remaining > 0:
                chunk = stream.read(min(STREAM_CHUNK_BYTES, remaining))
                if not chunk:  # pragma: no cover - concurrent truncation
                    break
                try:
                    handler.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    return
                remaining -= len(chunk)
    finally:
        if fd >= 0:
            os.close(fd)
