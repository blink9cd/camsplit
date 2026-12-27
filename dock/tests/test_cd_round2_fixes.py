"""Regression tests for dock job lifecycle, fallback library_dir, and confinement."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
for _p in (str(_DOCK_DIR / "src"), str(_DOCK_DIR / "tests"), str(_PROJECT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_open  # noqa: E402 - bootstrap above
import cd_review_jobs  # noqa: E402 - bootstrap above
import cd_review_media  # noqa: E402 - bootstrap above
import cd_review_server  # noqa: E402 - bootstrap above
import cd_review_tape  # noqa: E402 - bootstrap above


class Round2M2L7JobsTest(unittest.TestCase):
    """Tree-kill on timeout/escalated cancel, lock held across signal, shutdown wait."""

    def test_timeout_calls_kill_tree(self) -> None:
        killed_pids: list[int] = []

        class TimeoutProc:
            pid = 42424
            returncode = -9

            def poll(self) -> int | None:
                return None

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                if timeout is not None:
                    raise subprocess.TimeoutExpired("cmd", timeout)
                return "", ""

            def kill(self) -> None:
                pass

            def terminate(self) -> None:
                pass

        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: TimeoutProc(),  # type: ignore[arg-type, return-value]
            kill_tree=killed_pids.append,
        )
        with mock.patch("os.killpg", return_value=None):
            mgr.start({"categorized_dir": "/w/c"})
            mgr.wait(2.0)
        self.assertEqual(killed_pids, [42424])

    def test_cancel_holds_lock_and_escalates_to_kill_tree_after_grace(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        killed_pids: list[int] = []
        lock_held: list[bool] = []

        class StubbornProc:
            pid = 51515
            returncode = -9

            def poll(self) -> int | None:
                return None

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                started.set()
                gate.wait(2.0)
                return "", ""

            def wait(self, timeout: float | None = None) -> int:
                raise subprocess.TimeoutExpired("cmd", timeout or 0.01)

            def kill(self) -> None:
                gate.set()

            def terminate(self) -> None:
                pass

        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: StubbornProc(),  # type: ignore[arg-type, return-value]
            kill_tree=killed_pids.append,
        )

        def record_lock(_proc: object) -> None:
            lock_held.append(mgr._lock.locked())

        with mock.patch.object(
            cd_review_jobs, "_signal_group", side_effect=record_lock
        ):
            mgr.start({"categorized_dir": "/w/c"})
            started.wait(2.0)
            mgr.cancel(escalate=True, grace_seconds=0.01)
            mgr.wait(2.0)
        self.assertEqual(lock_held, [True])
        self.assertEqual(killed_pids, [51515])

    def test_cancel_escalate_skips_kill_tree_when_proc_exits_in_grace(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        killed_pids: list[int] = []

        class ExitingAfterTimeoutProc:
            pid = 61616
            returncode = 0

            def __init__(self) -> None:
                self._polls = 0

            def poll(self) -> int | None:
                self._polls += 1
                return None if self._polls == 1 else 0

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                started.set()
                gate.wait(2.0)
                return "", ""

            def wait(self, timeout: float | None = None) -> int:
                raise subprocess.TimeoutExpired("cmd", timeout or 0.01)

            def kill(self) -> None:
                pass

            def terminate(self) -> None:
                pass

        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: ExitingAfterTimeoutProc(),  # type: ignore[arg-type, return-value]
            kill_tree=killed_pids.append,
        )
        with mock.patch.object(cd_review_jobs, "_signal_group", return_value=None):
            mgr.start({"categorized_dir": "/w/c"})
            started.wait(2.0)
            mgr.cancel(escalate=True, grace_seconds=0.01)
            gate.set()
            mgr.wait(2.0)
        self.assertEqual(killed_pids, [])

    def test_serve_review_finally_cancels_with_escalate_and_waits(self) -> None:
        fake_jobs = mock.MagicMock()
        with (
            mock.patch.object(
                cd_review_jobs, "CompileJobManager", return_value=fake_jobs
            ),
            mock.patch.object(
                cd_review_server, "_default_dispatcher", return_value=lambda _a, _b: {}
            ),
        ):
            code = cd_review_server.serve_review(
                None,
                None,
                opener=mock.MagicMock(side_effect=OSError("no browser")),
            )
        self.assertEqual(code, 1)
        fake_jobs.cancel.assert_called_once_with(escalate=True)
        fake_jobs.wait.assert_called_once_with(timeout=5.0)


class Round2L4L8DockTest(unittest.TestCase):
    """library_dir=None fallback, relative confine_library_dir, and CR/LF picker."""

    def test_l4_cd_open_library_returns_none_when_no_valid_run_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            (work / "categorized").mkdir(parents=True)
            with mock.patch("cd_review_server.serve_review", return_value=0) as serve:
                cd_open.library(work, lambda _a: None)
            self.assertIsNone(serve.call_args.kwargs["library_dir"])

    def test_l8_confine_library_dir_rejects_relative_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            sub = work / "categorized" / "run-01"
            sub.mkdir(parents=True)
            rel = os.path.relpath(sub, Path.cwd())
            self.assertIsNone(cd_review_media.confine_library_dir(rel, work))
            self.assertEqual(cd_review_media.confine_library_dir(str(sub), work), sub)

    def test_l8_folder_picker_script_rejects_cr_and_lf(self) -> None:
        self.assertIsNone(cd_review_tape._build_folder_script(Path("/tmp/bad\nline")))
        self.assertIsNone(cd_review_tape._build_folder_script(Path("/tmp/bad\rline")))
        self.assertIn("choose folder", cd_review_tape._build_folder_script(None) or "")
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp)
            self.assertIn(
                "default location",
                cd_review_tape._build_folder_script(existing) or "",
            )
            self.assertNotIn(
                "default location",
                cd_review_tape._build_folder_script(existing / "missing") or "",
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
