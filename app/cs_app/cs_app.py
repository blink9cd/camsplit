#!/usr/bin/env python3
"""Backend CLI for Camsplit Review's PageAppLive actions.

Reads one JSON request file (capped at 2 MiB, refusing symlinks), dispatches the named
action (``load-run``, ``update-plan``, ``cut-plan``, ``clean-clips``,
``categorize-clips``, ``replan-run``, ``compare-clip``, ``keep-outputs``, ``doctor``,
``setup-models``, ``load-library``, ``preview-recategorize``, ``apply-recategorize``,
or ``compile-library``), and prints one schema-1 JSON reply envelope
(``{schema, exit, report, warnings, result}``) to stdout.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_HERE = Path(__file__).resolve().parent
_PROJECT = _HERE.parents[1]
for _p in (str(_HERE / "src"), str(_PROJECT / "src"), str(_PROJECT / "dock" / "src")):
    sys.path.insert(0, _p)

import cs_stdio_path  # noqa: E402, F401 - puts stdio_utf8 on sys.path
import cs_commands  # noqa: E402 - camsplit src/
import csa_actions  # noqa: E402 - beside this file in src/
import stdio_utf8  # noqa: E402 - on sys.path via cs_stdio_path

#: Maximum JSON request file size accepted (2 MiB, matching loopback server).
MAX_REQUEST_BYTES: Final = 2 * 1024 * 1024
#: Chunk size for bounded request reads.
_READ_CHUNK_BYTES: Final = 16 * 1024
EPILOG: Final = (
    "Prerequisites: Python 3.12+ with camsplit's dependencies, and a JSON request file"
    " written by the Camsplit Review PageAppLive host. Always prints one JSON envelope"
    " to stdout and exits 0 when an answer was produced."
)


def build_parser() -> argparse.ArgumentParser:
    """Build the named-options CLI parser for the PageAppLive backend."""
    parser = stdio_utf8.EscapingArgumentParser(
        description="Run one Camsplit Review PageAppLive backend action.",
        epilog=EPILOG,
        formatter_class=cs_commands.HelpFormatter,
    )
    parser.add_argument(
        "--action",
        required=True,
        choices=sorted(csa_actions.ACTIONS),
        help="the declared action to execute",
    )
    parser.add_argument(
        "--request",
        required=True,
        type=Path,
        help="path to the JSON request file",
    )
    return parser


def _read_request(path: Path) -> dict[str, object]:
    """Read and parse a regular non-symlinked JSON object file up to MAX_REQUEST_BYTES."""
    if path.is_symlink():
        raise csa_actions.BadRequest("cannot open request file: symbolic link refused")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise csa_actions.BadRequest(
            f"cannot open request file: {exc.strerror or exc}"
        ) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise csa_actions.BadRequest(
                f"request file is not a regular file (errno {errno.EINVAL})"
            )
        chunks: list[bytes] = []
        remaining = MAX_REQUEST_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if len(raw) > MAX_REQUEST_BYTES:
        raise csa_actions.BadRequest("request file exceeds 2 MiB")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise csa_actions.BadRequest(f"invalid JSON request: {exc}") from exc
    if not isinstance(parsed, dict):
        raise csa_actions.BadRequest("request body must be a JSON object")
    return parsed


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, run the requested action, and print its JSON envelope."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        body = _read_request(args.request)
        reply = csa_actions.dispatch(args.action, body)
    except csa_actions.BadRequest as exc:
        reply = csa_actions.error_reply(2, str(exc))
    except OSError as exc:
        reply = csa_actions.error_reply(1, f"I/O error: {exc.strerror or exc}")
    print(json.dumps(reply, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
