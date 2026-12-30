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

            def __init__(self) -> None:
                self.returncode: int | None = None
                self._killed = False

            def poll(self) -> int | None:
                return self.returncode

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                if not self._killed:
                    raise subprocess.TimeoutExpired("cmd", timeout or 0.01)
                self.returncode = -9
                return "", ""

            def kill(self) -> None:
                self._killed = True

            def terminate(self) -> None:
                pass

        timeout_proc = TimeoutProc()
        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: timeout_proc,  # type: ignore[arg-type, return-value]
            kill_tree=killed_pids.append,
        )
        with mock.patch("os.killpg", return_value=None):
            mgr.start({"categorized_dir": "/w/c"})
            mgr.wait(2.0)
        self.assertEqual(killed_pids, [42424])
        self.assertEqual(timeout_proc.returncode, -9)
        result = mgr.status()["result"]
        assert isinstance(result, dict)
        self.assertEqual(result["status"], "failed")
        reply = result["reply"]
        assert isinstance(reply, dict)
        reply_result = reply["result"]
        assert isinstance(reply_result, dict)
        self.assertEqual(reply_result["error"], "timed out")

    def test_cancel_holds_lock_and_escalates_to_kill_tree_after_grace(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        killed_pids: list[int] = []
        lock_held: list[bool] = []

        class StubbornProc:
            pid = 51515

            def __init__(self) -> None:
                self.returncode: int | None = None
                self._killed = False

            def poll(self) -> int | None:
                return self.returncode

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                started.set()
                gate.wait(2.0)
                if self._killed:
                    self.returncode = -9
                return "", ""

            def wait(self, timeout: float | None = None) -> int:
                raise subprocess.TimeoutExpired("cmd", timeout or 0.01)

            def kill(self) -> None:
                self._killed = True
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
            self.assertTrue(started.wait(2.0))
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

            def __init__(self) -> None:
                self.returncode: int | None = None

            def poll(self) -> int | None:
                return self.returncode

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                started.set()
                gate.wait(2.0)
                return "", ""

            def wait(self, timeout: float | None = None) -> int:
                # Simulate the child being reaped between TimeoutExpired and re-acquiring _lock.
                self.returncode = 0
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
            self.assertTrue(started.wait(2.0))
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
        fake_jobs.cancel.assert_called_once_with(escalate=True, closing=True)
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

    def test_list_categorized_dirs_returns_empty_on_iterdir_permission_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            (work / "categorized").mkdir()
            with mock.patch.object(
                Path, "iterdir", side_effect=PermissionError("denied")
            ):
                self.assertEqual(cd_review_tape.list_categorized_dirs(work), [])

    def test_l2_replan_empty_last_line_and_write_pointer_oserror(self) -> None:
        from types import SimpleNamespace
        import cd_job
        import cd_record
        import cd_route
        import cd_stages

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            tape = Path(tmp) / "tape.mp4"
            run_dir = work / "tape" / "run-01"
            run_dir.mkdir(parents=True)
            (run_dir / "signals.json").write_text("{}", encoding="utf-8", newline="\n")
            fake_done = SimpleNamespace(code=0, lines=["   "], errors=[])
            with (
                mock.patch.object(cd_stages, "_latest_run_dir", return_value=run_dir),
                mock.patch.object(cd_job, "run_child", return_value=fake_done),
                mock.patch.object(
                    cd_stages, "_replan_allowed_options", return_value=frozenset()
                ),
                self.assertRaises(cd_job.JobFailed),
            ):
                cd_stages._stage_replan(
                    tape, work, cd_route.Routed(work, [], []), ["py", "cs.py"]
                )
            with (
                mock.patch.object(
                    cd_record, "write_record", side_effect=OSError("disk full")
                ),
                self.assertRaises(cd_job.JobFailed),
            ):
                cd_stages._write_pointer_record(work, tape, run_dir, run_dir, [])

    def test_n2_inject_meta_keep_retire_flag(self) -> None:
        html_src = "<html><head></head><body></body></html>"
        with_true = cd_review_tape.inject_meta(
            html_src, token="t", run_dir=None, tape=None, keep_retire=True
        )
        self.assertIn(
            '<meta name="camsplit-review-keep-retire" content="true">', with_true
        )
        with_false = cd_review_tape.inject_meta(
            html_src, token="t", run_dir=None, tape=None, keep_retire=False
        )
        self.assertIn(
            '<meta name="camsplit-review-keep-retire" content="false">', with_false
        )
        with_none = cd_review_tape.inject_meta(
            html_src, token="t", run_dir=None, tape=None
        )
        self.assertNotIn("camsplit-review-keep-retire", with_none)
        with_clean = cd_review_tape.inject_meta(
            html_src, token="t", run_dir=None, tape=None, clean_mode="video+audio"
        )
        self.assertIn(
            '<meta name="camsplit-review-clean-mode" content="video+audio">', with_clean
        )
        self.assertEqual(cd_review_tape._run_sort_key(Path("run-abc")), (-1, "run-abc"))

    def test_cd_cli_global_defaults_ignores_negative_clean_int(self) -> None:
        import cd_cli
        import cd_route

        defaults = cd_cli._global_defaults(
            cd_route.Routed(None, [], [], clean_args=("--crf=-1",))
        )
        self.assertNotIn("crf", defaults)

    def test_cd_job_run_child_skips_stderr_close_when_drain_alive(self) -> None:
        import io
        import cd_job

        class FakeProc:
            def __init__(self) -> None:
                self.stdout = io.StringIO("line\n")
                self.stderr = mock.Mock()
                self.returncode = 0

            def wait(self, timeout: float | None = None) -> int:
                return 0

        class AliveDrain:
            ident = 1

            def start(self) -> None:
                pass

            def join(self, timeout: float | None = None) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        fake_proc = FakeProc()
        with (
            mock.patch.object(cd_job.subprocess, "Popen", return_value=fake_proc),
            mock.patch.object(cd_job.threading, "Thread", return_value=AliveDrain()),
        ):
            finished = cd_job.run_child(["echo"], "split")
        self.assertEqual(finished.code, 0)
        fake_proc.stderr.close.assert_not_called()

    def test_cd_stages_run_sort_key_and_iterdir_permission_errors(self) -> None:
        import cd_job
        import cd_stages

        self.assertEqual(cd_stages._run_sort_key(Path("run-abc")), (-1, "run-abc"))
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            tape = Path(tmp) / "tape.mp4"
            (work / "tape").mkdir(parents=True)
            with (
                mock.patch.object(Path, "iterdir", side_effect=PermissionError("no")),
                self.assertRaises(cd_job.JobFailed),
            ):
                cd_stages._latest_run_dir(work, tape, required_file="plan.json")
            with mock.patch.object(Path, "iterdir", side_effect=PermissionError("no")):
                self.assertEqual(cd_stages.count_mp4s(work / "tape"), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
