"""Async background compile-library job manager for the loopback review server.

Runs ``compile-library`` in an isolated child process group outside the HTTP
server's ``dispatch_lock`` so ``/api/action``, ``/api/clip``, and ``/api/close``
remain responsive, and supports live status polling plus ``SIGINT`` cancellation.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

_PROJECT: Final = Path(__file__).resolve().parents[2]
_CS_APP: Final = _PROJECT / "app" / "cs_app" / "cs_app.py"
#: Maximum time a background compile-library subprocess may run (seconds).
COMPILE_TIMEOUT_SECONDS: Final = 3600
#: Grace period after SIGINT before escalating to a forced process-tree kill (seconds).
CANCEL_GRACE_SECONDS: Final = 2.0

type ProcessFactory = Callable[[list[str]], subprocess.Popen[str]]
type TreeKiller = Callable[[int], None]


def _default_kill_tree(pid: int) -> None:  # pragma: no cover - live subprocess seam
    """Kill *pid* and its entire descendant tree via `bounded_run.kill_tree`."""
    src_dir = str(_PROJECT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    import cs_proc  # noqa: F401 - puts bounded_run on sys.path
    import bounded_run

    bounded_run.kill_tree(pid)


def _default_popen(
    argv: list[str],
) -> subprocess.Popen[str]:  # pragma: no cover - live subprocess seam
    """Start *argv* in its own process group so cancel can signal the whole tree."""
    if os.name == "nt":
        return subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    return subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )


def _signal_group(proc: subprocess.Popen[str]) -> None:
    """Send SIGINT to *proc*'s process group on POSIX or terminate on Windows."""
    killpg = getattr(os, "killpg", None)
    if os.name == "nt" or killpg is None:  # pragma: no cover - Windows-only branch
        proc.terminate()
        return
    try:
        killpg(proc.pid, signal.SIGINT)
    except (ProcessLookupError, PermissionError, OSError):
        proc.terminate()


def _parse_reply(stdout: str, stderr: str, returncode: int) -> dict[str, object]:
    """Decode the child's JSON reply envelope, or synthesize an error envelope."""
    text = stdout.strip()
    if text:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "exit" in parsed:
                return parsed
        except ValueError:
            pass
    detail = (stderr.strip() or f"compile-library exited {returncode}").splitlines()[-1]
    return {
        "schema": 1,
        "exit": 1,
        "report": detail + "\n",
        "warnings": [],
        "result": {"ok": False, "error": detail},
    }


class CompileJobManager:
    """Thread-safe manager for one async ``compile-library`` subprocess per session."""

    def __init__(
        self,
        *,
        popen: ProcessFactory = _default_popen,
        kill_tree: TreeKiller = _default_kill_tree,
        python: str = sys.executable,
        cs_app_py: Path = _CS_APP,
    ) -> None:
        """Initialize idle compile job state with injectable process seams."""
        self._lock = threading.Lock()
        self._popen = popen
        self._kill_tree = kill_tree
        self._python = python
        self._cs_app_py = cs_app_py
        self._job_id = 0
        self._status = "idle"
        self._proc: subprocess.Popen[str] | None = None
        self._canceled = False
        self._closing = False
        self._reply: dict[str, object] | None = None
        self._thread: threading.Thread | None = None

    def start(self, body: Mapping[str, object]) -> dict[str, object]:
        """Launch a background compile job unless one is already running or closing."""
        with self._lock:
            if self._closing:
                return {
                    "schema": 1,
                    "exit": 1,
                    "report": "session is closing\n",
                    "warnings": [],
                    "result": {
                        "ok": False,
                        "async": True,
                        "running": False,
                        "status": "closing",
                        "job_id": self._job_id,
                    },
                }
            if self._status == "running":
                return {
                    "schema": 1,
                    "exit": 1,
                    "report": "compilation already in progress\n",
                    "warnings": [],
                    "result": {
                        "ok": False,
                        "async": True,
                        "running": True,
                        "status": "running",
                        "job_id": self._job_id,
                    },
                }
            self._job_id += 1
            job_id = self._job_id
            self._status = "running"
            self._canceled = False
            self._reply = None
            req_copy = dict(body)
            worker = threading.Thread(
                target=self._run_worker,
                args=(job_id, req_copy),
                daemon=True,
            )
            self._thread = worker
            worker.start()
        return {
            "schema": 1,
            "exit": 0,
            "report": "Compilation started\n",
            "warnings": [],
            "result": {
                "ok": True,
                "async": True,
                "running": True,
                "status": "running",
                "job_id": job_id,
            },
        }

    def status(self) -> dict[str, object]:
        """Return current compile job state and final reply envelope when finished."""
        with self._lock:
            running = self._status == "running"
            result: dict[str, object] = {
                "ok": True,
                "running": running,
                "status": self._status,
                "job_id": self._job_id,
                "canceled": self._canceled,
            }
            if self._reply is not None:
                result["reply"] = self._reply
        return {
            "schema": 1,
            "exit": 0,
            "report": "",
            "warnings": [],
            "result": result,
        }

    def _terminate_tree(self, proc: subprocess.Popen[str]) -> None:
        """Kill *proc*'s entire process tree, falling back to `proc.kill()` on error."""
        with contextlib.suppress(OSError, ValueError):
            self._kill_tree(proc.pid)
        with contextlib.suppress(OSError):
            proc.kill()

    def cancel(
        self,
        *,
        escalate: bool = False,
        grace_seconds: float = CANCEL_GRACE_SECONDS,
        closing: bool = False,
    ) -> dict[str, object]:
        """Send SIGINT to the running compile subprocess group, escalating if requested."""
        with self._lock:
            if closing:
                self._closing = True
            if self._status != "running":
                return {
                    "schema": 1,
                    "exit": 0,
                    "report": "",
                    "warnings": [],
                    "result": {"ok": True, "canceled": False, "status": self._status},
                }
            self._canceled = True
            proc = self._proc
            if proc is not None:
                _signal_group(proc)
        if escalate and proc is not None:
            try:
                proc.wait(timeout=grace_seconds)
            except subprocess.TimeoutExpired:
                with self._lock:
                    if self._proc is proc and proc.returncode is None:
                        self._terminate_tree(proc)
        return {
            "schema": 1,
            "exit": 0,
            "report": "Canceling compilation…\n",
            "warnings": [],
            "result": {"ok": True, "canceled": True, "status": "canceling"},
        }

    def wait(self, timeout: float = 5.0) -> None:
        """Join the current worker thread if one exists (used by tests and shutdown)."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)

    def _run_worker(self, job_id: int, body: dict[str, object]) -> None:
        """Write request JSON to a temp file, run cs_app, and store the outcome."""
        try:
            self._run_worker_body(job_id, body)
        except Exception as exc:  # noqa: BLE001 - guarantee terminal job status on any crash
            self._finish(
                job_id,
                "failed",
                {
                    "schema": 1,
                    "exit": 1,
                    "report": f"compile-library worker failed: {exc}\n",
                    "warnings": [],
                    "result": {"ok": False, "error": str(exc)},
                },
            )

    def _run_worker_body(self, job_id: int, body: dict[str, object]) -> None:
        """Inner worker body: spawn `cs_app --action compile-library` and parse reply."""
        with tempfile.TemporaryDirectory(prefix="camsplit-compile-") as tmp:
            req_path = Path(tmp) / "request.json"
            req_path.write_text(
                json.dumps(body, allow_nan=False), encoding="utf-8", newline="\n"
            )
            argv = [
                self._python,
                "-I",
                str(self._cs_app_py),
                "--action",
                "compile-library",
                "--request",
                str(req_path),
            ]
            try:
                proc = self._popen(argv)
            except OSError as exc:
                self._finish(
                    job_id,
                    "failed",
                    {
                        "schema": 1,
                        "exit": 1,
                        "report": f"could not start compile-library: {exc}\n",
                        "warnings": [],
                        "result": {"ok": False, "error": str(exc)},
                    },
                )
                return
            with self._lock:
                self._proc = proc
                if self._canceled or self._closing:
                    _signal_group(proc)
                    if self._closing:
                        self._terminate_tree(proc)
            try:
                stdout, stderr = proc.communicate(timeout=COMPILE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                _signal_group(proc)
                self._terminate_tree(proc)
                try:
                    proc.communicate(timeout=CANCEL_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    if proc.stdout is not None:
                        with contextlib.suppress(OSError):
                            proc.stdout.close()
                    if proc.stderr is not None:
                        with contextlib.suppress(OSError):
                            proc.stderr.close()
                self._finish(
                    job_id,
                    "failed",
                    {
                        "schema": 1,
                        "exit": 1,
                        "report": "compile-library timed out\n",
                        "warnings": [],
                        "result": {"ok": False, "error": "timed out"},
                    },
                )
                return
            with self._lock:
                was_canceled = self._canceled
            if was_canceled:
                self._finish(
                    job_id,
                    "canceled",
                    {
                        "schema": 1,
                        "exit": 130,
                        "report": "Compilation canceled\n",
                        "warnings": [],
                        "result": {"ok": False, "canceled": True},
                    },
                )
                return
            reply = _parse_reply(stdout, stderr, proc.returncode)
            final_status = "done" if reply.get("exit") == 0 else "failed"
            self._finish(job_id, final_status, reply)

    def _finish(self, job_id: int, status: str, reply: dict[str, object]) -> None:
        """Record completion state for *job_id* and clear the live process handle."""
        with self._lock:
            if self._job_id == job_id:
                self._status = status
                self._reply = reply
                self._proc = None
