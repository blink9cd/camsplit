"""Cross-platform Windows (win32) runtime seams for dock_kit (part 2: stop & app open).

Covers Review Focus #3 (win32 liveness, graceful stop -> poll -> escalate, already-exited
PID) and win32 PageApp resolution/detached launch with reparse-point refusal.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import stat
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import APP as APP_SECTION, write_icons  # noqa: E402
from _dk_seams import counting_clock, load_manifest  # noqa: E402
from _dk_state import StateCase  # noqa: E402
import dk_actions  # noqa: E402
import dk_app_open  # noqa: E402
import dk_drain  # noqa: E402
import dk_manifest  # noqa: E402
import dk_notify  # noqa: E402
import dk_running  # noqa: E402
import dk_spool  # noqa: E402
import dk_stop  # noqa: E402
import run_lock  # noqa: E402

_JOB_ID = "00000000000000001000-0123abcd"
_PGID = 4242
_DRAINER = 4141
_STOP_SPEC = dk_actions.StopSpec(dk_actions.StopSignal.SIGINT, 5.0)


def _app_manifest(folder: Path) -> dk_manifest.Manifest:
    """Write icons and load a sample manifest with an ``app`` section."""
    write_icons(folder)
    return load_manifest(folder, app=APP_SECTION)


class Win32StopTests(StateCase):
    """Review Focus #3: win32 liveness, graceful stop -> poll -> escalate, exited PID."""

    def setUp(self) -> None:
        super().setUp()
        (job,) = dk_spool.enqueue(self.state, [self.item("Album")], counting_clock())
        self.job = dk_spool.claim(job)
        self.job_id = job.job_id
        dk_running.write(
            self.state,
            dk_running.Running(
                self.job_id,
                "run",
                str(self.items / "Album"),
                "2026-01-01T00:00:00Z",
                _PGID,
                _DRAINER,
                None,
            ),
        )

    def test_win32_pid_alive_covers_all_kernel32_outcomes(self) -> None:
        closed: list[int] = []
        self.assertFalse(dk_stop.win32_pid_alive(0))
        self.assertFalse(dk_stop.win32_pid_alive(-5))
        self.assertFalse(
            dk_stop.win32_pid_alive(
                100, open_process=lambda _a, _i, _p: 0, get_last_error=lambda: 87
            )
        )
        self.assertTrue(
            dk_stop.win32_pid_alive(
                100,
                open_process=lambda _a, _i, _p: 0,
                get_last_error=lambda: dk_stop.ERROR_ACCESS_DENIED,
            )
        )
        self.assertTrue(
            dk_stop.win32_pid_alive(
                100,
                open_process=lambda _a, _i, _p: 77,
                get_exit_code=lambda _h: (True, dk_stop.STILL_ACTIVE),
                close_handle=closed.append,
            )
        )
        self.assertFalse(
            dk_stop.win32_pid_alive(
                100,
                open_process=lambda _a, _i, _p: 78,
                get_exit_code=lambda _h: (True, 0),
                close_handle=closed.append,
            )
        )
        self.assertFalse(
            dk_stop.win32_pid_alive(
                100,
                open_process=lambda _a, _i, _p: 79,
                get_exit_code=lambda _h: (False, dk_stop.STILL_ACTIVE),
                close_handle=closed.append,
            )
        )
        self.assertEqual(closed, [77, 78, 79])

    def test_taskkill_path_reads_systemroot_or_fallback(self) -> None:
        self.assertEqual(
            dk_stop.taskkill_path({"SystemRoot": r"D:\Win"}),
            r"D:\Win\System32\taskkill.exe",
        )
        self.assertEqual(dk_stop.taskkill_path({}), r"C:\Windows\System32\taskkill.exe")

    def test_win32_graceful_and_force_kill_helpers(self) -> None:
        sent: list[int] = []
        self.assertTrue(dk_stop.win32_graceful_stop(42, send_ctrl_break=sent.append))
        self.assertEqual(sent, [42])

        def gone(_pid: int) -> None:
            raise ProcessLookupError()

        self.assertFalse(dk_stop.win32_graceful_stop(42, send_ctrl_break=gone))

        def fail_break(_pid: int) -> None:
            raise OSError("no console")

        tk_calls: list[tuple[list[str], float]] = []

        def fake_tk(argv: Sequence[str], timeout: float) -> int:
            tk_calls.append((list(argv), timeout))
            return 0

        self.assertTrue(
            dk_stop.win32_graceful_stop(
                42, send_ctrl_break=fail_break, run_taskkill=fake_tk
            )
        )
        self.assertEqual(tk_calls[0][0][1:], ["/T", "/PID", "42"])
        self.assertEqual(tk_calls[0][1], dk_stop.TASKKILL_TIMEOUT_SECONDS)

        def broken_tk(_argv: Sequence[str], _timeout: float) -> int:
            raise OSError("missing")

        self.assertFalse(
            dk_stop.win32_graceful_stop(
                42, send_ctrl_break=fail_break, run_taskkill=broken_tk
            )
        )
        self.assertTrue(dk_stop.win32_force_kill(42, run_taskkill=fake_tk))
        self.assertEqual(tk_calls[1][0][1:], ["/T", "/F", "/PID", "42"])
        self.assertFalse(dk_stop.win32_force_kill(42, run_taskkill=broken_tk))

    def _seams(
        self,
        *,
        ends_after: float | None,
        graceful_result: bool = True,
        force_result: bool = True,
        lock: bool = True,
        drainer: bool = True,
    ) -> tuple[dk_stop.StopSeams, dict[str, list[object]]]:
        now = [0.0]
        log: dict[str, list[object]] = {"graceful": [], "force": [], "sleeps": []}

        def sleep(seconds: float) -> None:
            log["sleeps"].append(seconds)
            now[0] += seconds

        def alive(pid: int) -> bool:
            assert pid == _PGID
            return ends_after is None or now[0] < ends_after

        def graceful(pid: int) -> bool:
            log["graceful"].append(pid)
            return graceful_result

        def force(pid: int) -> bool:
            log["force"].append(pid)
            return force_result

        seams = dk_stop.StopSeams(
            killpg=lambda _p, _s: None,
            group_alive=alive,
            pid_alive=lambda pid: pid == _DRAINER and drainer,
            lock_held=lambda _s: lock,
            sleep=sleep,
            monotonic=lambda: now[0],
            win_graceful_stop=graceful,
            win_force_kill=force,
        )
        return seams, log

    def test_win32_stop_already_exited_pid_is_stopped_cleanly(self) -> None:
        seams, log = self._seams(ends_after=0.0)
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            result = dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams)
        self.assertEqual(result, dk_stop.STOPPED)
        self.assertEqual((log["graceful"], log["force"]), ([], []))
        self.assertTrue(dk_running.stop_requested(self.state, self.job_id))

    def test_win32_stop_graceful_within_grace_does_not_escalate(self) -> None:
        seams, log = self._seams(ends_after=0.25)
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            result = dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams)
        self.assertEqual(result, dk_stop.STOPPED)
        self.assertEqual(log["graceful"], [_PGID])
        self.assertEqual(log["force"], [])
        self.assertEqual(log["sleeps"], [0.1, 0.2])

    def test_win32_stop_escalates_to_force_kill_after_grace(self) -> None:
        seams, log = self._seams(ends_after=None)
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            result = dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams)
        self.assertEqual(result, "killed after 5 s")
        self.assertEqual((log["graceful"], log["force"]), ([_PGID], [_PGID]))
        self.assertAlmostEqual(sum(float(str(x)) for x in log["sleeps"]), 5.0)

    def test_win32_stop_graceful_or_force_reporting_gone_returns_stopped(self) -> None:
        seams_g, log_g = self._seams(ends_after=None, graceful_result=False)
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertEqual(
                dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams_g),
                dk_stop.STOPPED,
            )
        self.assertEqual(log_g["force"], [])

        seams_f, _ = self._seams(ends_after=None, force_result=False)
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertEqual(
                dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams_f),
                dk_stop.STOPPED,
            )

    def test_win32_stop_refuses_when_checks_fail(self) -> None:
        seams, _ = self._seams(ends_after=None, lock=False)
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            self.assertRaises(dk_stop.StopRefused),
        ):
            dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams)
        seams_drainer, _ = self._seams(ends_after=None, drainer=False)
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            self.assertRaises(dk_stop.StopRefused),
        ):
            dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams_drainer)
        seams_ok, _ = self._seams(ends_after=None)
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            self.assertRaises(dk_stop.StopRefused),
        ):
            dk_stop.stop(self.state, "../bad", _STOP_SPEC, seams_ok)
        dk_spool.finish(self.job)
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            self.assertRaises(dk_stop.StopRefused),
        ):
            dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams_ok)
        dk_running.clear(self.state)
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            self.assertRaises(dk_stop.StopRefused),
        ):
            dk_stop.stop(self.state, self.job_id, _STOP_SPEC, seams_ok)

    def test_real_seams_on_win32_wires_win32_helpers_and_lock_probe(self) -> None:
        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            seams = dk_stop.real_seams()
        self.assertIs(seams.pid_alive, dk_stop.win32_pid_alive)
        self.assertIs(seams.group_alive, dk_stop.win32_pid_alive)
        self.assertIs(seams.win_graceful_stop, dk_stop.win32_graceful_stop)
        self.assertIs(seams.win_force_kill, dk_stop.win32_force_kill)
        self.assertFalse(seams.lock_held(self.state))
        held = run_lock.acquire(dk_drain.lock_path(self.state), private=True)
        assert held is not None
        try:
            self.assertTrue(seams.lock_held(self.state))
        finally:
            held.release()
        with mock.patch.object(run_lock, "is_held", side_effect=OSError("denied")):
            self.assertFalse(seams.lock_held(self.state))


class Win32AppOpenTests(StateCase):
    """dk_app_open resolves and launches the Windows PageApp detached."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = _app_manifest(self.home / "tool" / "dock")
        self.exe_path = self.state / "bin" / "Lyricstool.exe"
        self.page_app_json = self.state / "app" / "page-app.json"
        self.web_root = self.state / "app" / "web"

    def _install_win_app(self) -> None:
        self.exe_path.parent.mkdir(parents=True, exist_ok=True)
        self.exe_path.write_bytes(b"MZ")
        self.web_root.mkdir(parents=True, exist_ok=True)
        self.page_app_json.write_text("{}", encoding="utf-8", newline="\n")

    def test_win32_exe_name_handles_normal_missing_and_special_chars(self) -> None:
        self.assertEqual(dk_app_open.win32_exe_name(self.manifest), "Lyricstool.exe")
        bare = load_manifest(self.home / "bare")
        self.assertIsNone(dk_app_open.win32_exe_name(bare))
        self.assertIsNone(dk_app_open.win32_app_paths(bare, self.state))
        assert self.manifest.app is not None
        odd = dataclasses.replace(
            self.manifest,
            app=dataclasses.replace(self.manifest.app, display_name="***"),
        )
        self.assertEqual(dk_app_open.win32_exe_name(odd), f"{odd.name}.exe")

    def test_show_in_app_launches_with_and_without_focus_job(self) -> None:
        self._install_win_app()
        launched: list[list[str]] = []

        def fake_launch(argv: Sequence[str]) -> bool:
            launched.append(list(argv))
            return True

        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertTrue(
                dk_app_open.show_in_app(
                    self.manifest,
                    self.state,
                    _JOB_ID,
                    dk_notify.real_run,
                    win_launch=fake_launch,
                )
            )
            self.assertTrue(
                dk_app_open.show_in_app(
                    self.manifest,
                    self.state,
                    None,
                    dk_notify.real_run,
                    win_launch=fake_launch,
                )
            )
        self.assertEqual(
            launched[0],
            [
                str(self.exe_path),
                "--page-app",
                str(self.page_app_json),
                str(self.web_root),
                "--focus-job",
                _JOB_ID,
            ],
        )
        self.assertEqual(
            launched[1],
            [
                str(self.exe_path),
                "--page-app",
                str(self.page_app_json),
                str(self.web_root),
            ],
        )

    def test_show_in_app_uses_fake_runner_and_handles_missing_reparse_and_errors(
        self,
    ) -> None:
        err = io.StringIO()
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            contextlib.redirect_stderr(err),
        ):
            self.assertFalse(
                dk_app_open.show_in_app(self.manifest, self.state, _JOB_ID, lambda _: 0)
            )
        self.assertEqual(err.getvalue(), "")

        self._install_win_app()
        seen: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> int:
            seen.append(list(argv))
            return 0

        with mock.patch.object(dk_spool, "is_win32", return_value=True):
            self.assertTrue(
                dk_app_open.show_in_app(
                    self.manifest,
                    self.state,
                    _JOB_ID,
                    fake_runner,
                )
            )
        self.assertEqual(seen[0][0], str(self.exe_path))

        # Reparse-point attribute on exe_path is refused.
        fake_stat = mock.MagicMock()
        fake_stat.st_mode = stat.S_IFREG | 0o644
        fake_stat.st_file_attributes = 0x0400
        real_lstat = os.lstat

        def lstat_reparse(path: os.PathLike[str] | str) -> object:
            return fake_stat if Path(path) == self.exe_path else real_lstat(path)

        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            mock.patch.object(dk_app_open.os, "lstat", side_effect=lstat_reparse),
        ):
            self.assertFalse(
                dk_app_open.show_in_app(self.manifest, self.state, _JOB_ID, lambda _: 0)
            )

        # Bad job id, False launcher, and OSError launcher are logged to stderr.
        err = io.StringIO()
        with (
            mock.patch.object(dk_spool, "is_win32", return_value=True),
            contextlib.redirect_stderr(err),
        ):
            self.assertFalse(
                dk_app_open.show_in_app(
                    self.manifest, self.state, "../bad", lambda _: 0
                )
            )
            self.assertFalse(
                dk_app_open.show_in_app(
                    self.manifest,
                    self.state,
                    _JOB_ID,
                    dk_notify.real_run,
                    win_launch=lambda _a: False,
                )
            )

            def boom(_a: Sequence[str]) -> bool:
                raise OSError("cannot launch")

            self.assertFalse(
                dk_app_open.show_in_app(
                    self.manifest,
                    self.state,
                    _JOB_ID,
                    dk_notify.real_run,
                    win_launch=boom,
                )
            )
        self.assertIn("not a job id", err.getvalue())
        self.assertIn("launch failed", err.getvalue())
        self.assertIn("cannot launch", err.getvalue())

        # On darwin, job_id=None returns False cleanly.
        with mock.patch.object(dk_spool, "is_win32", return_value=False):
            self.assertFalse(
                dk_app_open.show_in_app(self.manifest, self.state, None, lambda _: 0)
            )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
