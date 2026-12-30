"""Unit tests for cd_review_jobs: async compile-library lifecycle, cancel, and timeout."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
for _p in (str(_DOCK_DIR / "src"), str(_DOCK_DIR / "tests"), str(_PROJECT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_review_jobs  # noqa: E402 - bootstrap above
import cd_review_server  # noqa: E402 - bootstrap above


_OK_REPLY = json.dumps(
    {
        "schema": 1,
        "exit": 0,
        "report": "ok\n",
        "warnings": [],
        "result": {"ok": True},
    }
)


class _FakeProc:
    def __init__(
        self,
        *,
        out: str = "",
        err: str = "",
        rc: int = 0,
        timeout: bool = False,
        with_streams: bool = True,
        gate: threading.Event | None = None,
        started: threading.Event | None = None,
    ) -> None:
        self.pid = 99999
        self.returncode = rc
        self._out = out
        self._err = err
        self._timeout = timeout
        self._gate = gate
        self._started = started
        self.stdout: io.StringIO | None = io.StringIO() if with_streams else None
        self.stderr: io.StringIO | None = io.StringIO() if with_streams else None
        self.killed = False
        self.terminated = False

    def poll(self) -> int | None:
        return None

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if self._started is not None:
            self._started.set()
        if self._timeout and timeout is not None:
            raise subprocess.TimeoutExpired("cmd", timeout)
        if self._gate is not None:
            self._gate.wait(2.0)
        return self._out, self._err

    def kill(self) -> None:
        self.killed = True

    def terminate(self) -> None:
        self.terminated = True


class AuditH9AsyncCompileTest(unittest.TestCase):
    """compile-library runs asynchronously outside dispatch_lock with status/cancel."""

    def test_compile_status_and_cancel_actions_declared(self) -> None:
        self.assertIn("compile-status", cd_review_server.ALLOWED_ACTIONS)
        self.assertIn("cancel-compile", cd_review_server.ALLOWED_ACTIONS)
        for act in ("compile-status", "cancel-compile"):
            code, body = cd_review_server.handle_action(
                token="t",
                given_token="t",
                payload={"id": "1", "action": act, "request": {}},
                dispatcher=lambda _a, _b: {},
                run_dir=Path("/r"),
                tape=Path("/t.mp4"),
            )
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])

    def test_idle_cancel_wait_and_parse_reply(self) -> None:
        mgr_idle = cd_review_jobs.CompileJobManager()
        self.assertEqual(mgr_idle.cancel()["result"]["canceled"], False)  # type: ignore[index]
        mgr_idle.wait(0.1)

        self.assertEqual(cd_review_jobs._parse_reply('{"exit": 0}', "", 0)["exit"], 0)
        self.assertEqual(cd_review_jobs._parse_reply("", "err\n", 1)["exit"], 1)
        self.assertEqual(
            cd_review_jobs._parse_reply("not-json", "boom\n", 1)["exit"], 1
        )
        self.assertEqual(cd_review_jobs._parse_reply("[]", "", 2)["exit"], 1)

    def test_start_rejects_concurrent_and_completes_done(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: _FakeProc(  # type: ignore[arg-type, return-value]
                out=_OK_REPLY, gate=gate, started=started
            )
        )
        r1 = mgr.start({"categorized_dir": "/w/c"})
        self.assertEqual(r1["exit"], 0)
        self.assertTrue(started.wait(2.0))
        r2 = mgr.start({"categorized_dir": "/w/c"})
        self.assertEqual(r2["exit"], 1)
        gate.set()
        mgr.wait(2.0)
        self.assertEqual(mgr.status()["result"]["status"], "done")  # type: ignore[index]

    def test_cancel_running_job_and_early_cancel_before_popen(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        cancel_proc = _FakeProc(out=_OK_REPLY, gate=gate, started=started)
        mgr_cancel = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: cancel_proc  # type: ignore[arg-type, return-value]
        )
        with mock.patch("os.killpg", side_effect=ProcessLookupError, create=True):
            mgr_cancel.start({"categorized_dir": "/w/c"})
            self.assertTrue(started.wait(2.0))
            c_res = mgr_cancel.cancel()
            self.assertIs(c_res["result"]["canceled"], True)  # type: ignore[index]
            self.assertTrue(cancel_proc.terminated)
            gate.set()
            mgr_cancel.wait(2.0)
        self.assertEqual(mgr_cancel.status()["result"]["status"], "canceled")  # type: ignore[index]

        cancel_before = threading.Event()
        p_before = _FakeProc(out=_OK_REPLY)

        def slow_popen(_argv: list[str]) -> object:
            cancel_before.wait(2.0)
            return p_before

        mgr_early = cd_review_jobs.CompileJobManager(popen=slow_popen)  # type: ignore[arg-type]
        with mock.patch("os.killpg", return_value=None, create=True):
            mgr_early.start({"categorized_dir": "/w/c"})
            mgr_early.cancel()
            cancel_before.set()
            mgr_early.wait(2.0)
        self.assertEqual(mgr_early.status()["result"]["status"], "canceled")  # type: ignore[index]

    def test_popen_oserror_and_unexpected_crash_fail_job(self) -> None:
        def fail_popen(_argv: list[str]) -> object:
            raise OSError("no python")

        mgr_os = cd_review_jobs.CompileJobManager(popen=fail_popen)  # type: ignore[arg-type]
        mgr_os.start({"categorized_dir": "/w/c"})
        mgr_os.wait(2.0)
        self.assertEqual(mgr_os.status()["result"]["status"], "failed")  # type: ignore[index]

        def crash_popen(_argv: list[str]) -> object:
            raise RuntimeError("unexpected crash")

        mgr_crash = cd_review_jobs.CompileJobManager(popen=crash_popen)  # type: ignore[arg-type]
        mgr_crash.start({"categorized_dir": "/w/c"})
        mgr_crash.wait(2.0)
        crash_result = mgr_crash.status()["result"]
        assert isinstance(crash_result, dict)
        self.assertEqual(crash_result["status"], "failed")
        self.assertIn("unexpected crash", crash_result["reply"]["report"])

    def test_timeout_kills_tree_closes_streams_and_ignores_stale_finish(self) -> None:
        t_proc = _FakeProc(timeout=True, with_streams=True)
        mgr_to = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: t_proc,  # type: ignore[arg-type, return-value]
            kill_tree=lambda _pid: None,
        )
        with mock.patch("os.killpg", return_value=None, create=True):
            mgr_to.start({"categorized_dir": "/w/c"})
            mgr_to.wait(2.0)
        self.assertTrue(t_proc.killed)
        assert t_proc.stdout is not None and t_proc.stdout.closed
        assert t_proc.stderr is not None and t_proc.stderr.closed
        self.assertEqual(mgr_to.status()["result"]["status"], "failed")  # type: ignore[index]
        mgr_to._finish(999, "done", {})
        self.assertEqual(mgr_to.status()["result"]["status"], "failed")  # type: ignore[index]

        t_proc_none = _FakeProc(timeout=True, with_streams=False)
        mgr_to_none = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: t_proc_none,  # type: ignore[arg-type, return-value]
            kill_tree=lambda _pid: None,
        )
        with mock.patch("os.killpg", return_value=None, create=True):
            mgr_to_none.start({"categorized_dir": "/w/c"})
            mgr_to_none.wait(2.0)
        self.assertTrue(t_proc_none.killed)
        to_result = mgr_to_none.status()["result"]
        assert isinstance(to_result, dict)
        self.assertEqual(to_result["status"], "failed")
        self.assertIn("timed out", to_result["reply"]["report"])

    def test_closing_rejects_start_and_kills_in_flight_popen(self) -> None:
        mgr_closed = cd_review_jobs.CompileJobManager()
        mgr_closed.cancel(closing=True)
        res_closed = mgr_closed.start({"categorized_dir": "/w/c"})
        self.assertEqual(res_closed["result"]["status"], "closing")  # type: ignore[index]

        close_gate = threading.Event()
        popen_entered = threading.Event()
        p_close = _FakeProc(out=_OK_REPLY)

        def close_race_popen(_argv: list[str]) -> object:
            popen_entered.set()
            close_gate.wait(2.0)
            return p_close

        mgr_close_race = cd_review_jobs.CompileJobManager(
            popen=close_race_popen,  # type: ignore[arg-type]
            kill_tree=lambda _pid: None,
        )
        with mock.patch("os.killpg", return_value=None, create=True):
            mgr_close_race.start({"categorized_dir": "/w/c"})
            self.assertTrue(popen_entered.wait(2.0))
            mgr_close_race.cancel(closing=True)
            close_gate.set()
            mgr_close_race.wait(2.0)
        self.assertTrue(p_close.killed)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
