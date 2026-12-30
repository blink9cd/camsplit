#!/usr/bin/env python3
"""Backend CLI bridge for the Windows Dock PageApp (`TrayKit.Shell --page-app`).

Invoked by ``TrayKit.Shell`` with ``python -I dk_page_bridge.py --manifest <path>
--entry <path> --action <name> --request <file>``. Reads the bounded UTF-8 JSON
request file using ``O_BINARY`` (no CRLF translation on Windows), dispatches one
of the ten declared ``dock_kit`` actions via ``dk_page_actions``, and prints one
schema-1 JSON reply envelope to stdout.

Entry point assumptions: may be run under ``python -I`` (isolated mode, no cwd or
script folder on ``sys.path``); bootstraps ``dock_kit/src`` and sibling utilities
from ``__file__``.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final


def _bootstrap_sys_path() -> None:  # pragma: no cover - isolated python -I bootstrap
    """Put ``dock_kit/src`` and sibling utilities on ``sys.path`` under ``python -I``."""
    src_dir = Path(__file__).resolve().parent
    kit_dir = src_dir.parent
    utilities_dir = kit_dir.parent
    candidates = [
        src_dir,
        kit_dir,
        *(
            utilities_dir / name
            for name in (
                "atomic_write",
                "bounded_run",
                "help_formatter",
                "run_lock",
                "status_report",
                "stdio_utf8",
                "tray_kit",
            )
        ),
    ]
    for folder in candidates:
        text = str(folder)
        if folder.is_dir() and text not in sys.path:
            sys.path.insert(0, text)


_bootstrap_sys_path()

import atomic_write  # noqa: E402 - bootstrapped above for python -I
import dk_manifest  # noqa: E402 - bootstrapped above for python -I
import dk_page_actions  # noqa: E402 - bootstrapped above for python -I
import dk_spool  # noqa: E402 - bootstrapped above for python -I
import help_formatter  # noqa: E402 - bootstrapped above for python -I
import stdio_utf8  # noqa: E402 - bootstrapped above for python -I

#: Maximum JSON request file size accepted (64 KiB).
MAX_REQUEST_BYTES: Final = 64 * 1024
#: Chunk size for bounded descriptor reads.
_READ_CHUNK_BYTES: Final = 16 * 1024
#: Open flags for reading request files safely without CRLF translation.
_REQUEST_OPEN_FLAGS: Final = (
    os.O_RDONLY
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
)
#: Help epilog stating prerequisites and reply contract.
EPILOG: Final = (
    "Prerequisites: Python 3.12+, a valid dock manifest JSON file, the tool's"
    " dock.py entry script, and a JSON request file written by TrayKit.Shell."
    " Always prints one schema-1 JSON reply object to stdout and exits 0."
)


def build_parser() -> argparse.ArgumentParser:
    """Build the named-options CLI parser for the Dock PageApp bridge."""
    parser = stdio_utf8.EscapingArgumentParser(
        description="Run one Windows Dock PageApp backend action.",
        epilog=EPILOG,
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="path to the tool's *.dock.json manifest",
    )
    parser.add_argument(
        "--entry",
        required=True,
        type=Path,
        help="path to the tool's dock.py entry script",
    )
    parser.add_argument(
        "--action",
        required=True,
        choices=sorted(dk_page_actions.ACTIONS),
        help="the declared bridge action to run",
    )
    parser.add_argument(
        "--request",
        required=True,
        type=Path,
        help="path to the UTF-8 JSON request file",
    )
    return parser


def read_request_file(path: Path) -> dict[str, object]:
    """Read and parse a regular non-symlink JSON object file using ``O_BINARY``."""
    try:
        info = path.lstat()
    except OSError as exc:
        raise dk_page_actions.BadRequest(
            f"cannot stat request file: {exc.strerror or exc}"
        ) from exc
    if atomic_write.is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise dk_page_actions.BadRequest(
            "cannot open request file: symbolic link or reparse point refused"
        )
    try:
        fd = os.open(path, _REQUEST_OPEN_FLAGS)
    except OSError as exc:
        raise dk_page_actions.BadRequest(
            f"cannot open request file: {exc.strerror or exc}"
        ) from exc
    try:
        opened_info = os.fstat(fd)
        if not stat.S_ISREG(opened_info.st_mode):
            raise dk_page_actions.BadRequest(
                f"request file is not a regular file (errno {errno.EINVAL})"
            )
        if not os.path.samestat(info, opened_info):
            raise dk_page_actions.BadRequest(
                "request file changed between stat and open"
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
        raise dk_page_actions.BadRequest(
            f"request file exceeds {MAX_REQUEST_BYTES} bytes"
        )
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise dk_page_actions.BadRequest(f"invalid JSON request: {exc}") from exc
    if not isinstance(parsed, dict):
        raise dk_page_actions.BadRequest("request body must be a JSON object")
    return parsed


_DRAINER_STARTUP_WAIT_SECONDS = 0.25
_DRAINER_STARTUP_POLL_SECONDS = 0.05


def spawn_drainer(entry: Path) -> None:  # pragma: no cover - real subprocess seam
    """Spawn a detached background ``dock.py --mode drain`` process."""
    argv = [sys.executable, str(entry.resolve()), "--mode", "drain"]
    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + _DRAINER_STARTUP_WAIT_SECONDS
    while True:
        rc = proc.poll()
        if rc is not None:
            if rc != 0:
                raise dk_page_actions.BadRequest(
                    f"drainer exited immediately with status {rc}"
                )
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(_DRAINER_STARTUP_POLL_SECONDS)


def main(
    argv: Sequence[str] | None = None,
    *,
    drainer: Callable[[Path], None] | None = None,
) -> int:
    """Parse arguments, execute the requested bridge action, and print JSON."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        manifest = dk_manifest.load_manifest(args.manifest)
        body = read_request_file(args.request)
        home = Path.home()
        state = dk_spool.state_dir(manifest.name, home)
        ctx = dk_page_actions.BridgeContext(
            manifest=manifest,
            state=state,
            entry=args.entry,
            home=home,
            spawn_drainer=spawn_drainer if drainer is None else drainer,
        )
        reply = dk_page_actions.dispatch(args.action, body, ctx)
    except (
        dk_manifest.ManifestError,
        dk_page_actions.BadRequest,
        OSError,
        RuntimeError,
    ) as exc:
        reply = dk_page_actions.error_reply(str(exc))
    print(json.dumps(reply, ensure_ascii=True, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
