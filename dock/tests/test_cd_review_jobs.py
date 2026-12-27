"""Unit tests for cd_review_jobs: async compile-library lifecycle, cancel, and timeout."""

from __future__ import annotations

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

    def test_compile_job_manager_lifecycle_cancel_timeout_and_errors(self) -> None:
        mgr_idle = cd_review_jobs.CompileJobManager()
        self.assertEqual(mgr_idle.cancel()["result"]["canceled"], False)  # type: ignore[index]
        mgr_idle.wait(0.1)

        self.assertEqual(cd_review_jobs._parse_reply('{"exit": 0}', "", 0)["exit"], 0)
        self.assertEqual(cd_review_jobs._parse_reply("", "err\n", 1)["exit"], 1)
        self.assertEqual(
            cd_review_jobs._parse_reply("not-json", "boom\n", 1)["exit"], 1
        )
        self.assertEqual(cd_review_jobs._parse_reply("[]", "", 2)["exit"], 1)

        gate = threading.Event()
        started = threading.Event()

        class FakeProc:
            def __init__(
                self,
                out: str = "",
                err: str = "",
                rc: int = 0,
                timeout: bool = False,
            ) -> None:
                self.pid = 99999
                self.returncode = rc
                self._out = out
                self._err = err
                self._timeout = timeout
                self.killed = False
                self.terminated = False

            def poll(self) -> int | None:
                return None

            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                started.set()
                if self._timeout and timeout is not None:
                    raise subprocess.TimeoutExpired("cmd", timeout)
                gate.wait(2.0)
                return self._out, self._err

            def kill(self) -> None:
                self.killed = True

            def terminate(self) -> None:
                self.terminated = True

        ok_reply = json.dumps(
            {
                "schema": 1,
                "exit": 0,
                "report": "ok\n",
                "warnings": [],
                "result": {"ok": True},
            }
        )
        mgr = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: FakeProc(out=ok_reply)  # type: ignore[arg-type, return-value]
        )
        r1 = mgr.start({"categorized_dir": "/w/c"})
        self.assertEqual(r1["exit"], 0)
        started.wait(2.0)
        r2 = mgr.start({"categorized_dir": "/w/c"})
        self.assertEqual(r2["exit"], 1)
        gate.set()
        mgr.wait(2.0)
        st = mgr.status()
        self.assertEqual(st["result"]["status"], "done")  # type: ignore[index]

        gate.clear()
        started.clear()
        cancel_proc = FakeProc(out=ok_reply)
        mgr_cancel = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: cancel_proc  # type: ignore[arg-type, return-value]
        )
        with mock.patch("os.killpg", side_effect=ProcessLookupError):
            mgr_cancel.start({"categorized_dir": "/w/c"})
            started.wait(2.0)
            c_res = mgr_cancel.cancel()
            self.assertIs(c_res["result"]["canceled"], True)  # type: ignore[index]
            self.assertTrue(cancel_proc.terminated)
            gate.set()
            mgr_cancel.wait(2.0)
        self.assertEqual(mgr_cancel.status()["result"]["status"], "canceled")  # type: ignore[index]

        cancel_before = threading.Event()
        p_before = FakeProc(out=ok_reply)

        def slow_popen(_argv: list[str]) -> object:
            cancel_before.wait(2.0)
            return p_before

        mgr_early = cd_review_jobs.CompileJobManager(popen=slow_popen)  # type: ignore[arg-type]
        with mock.patch("os.killpg", return_value=None):
            mgr_early.start({"categorized_dir": "/w/c"})
            mgr_early.cancel()
            cancel_before.set()
            gate.set()
            mgr_early.wait(2.0)
        self.assertEqual(mgr_early.status()["result"]["status"], "canceled")  # type: ignore[index]

        def fail_popen(_argv: list[str]) -> object:
            raise OSError("no python")

        mgr_os = cd_review_jobs.CompileJobManager(popen=fail_popen)  # type: ignore[arg-type]
        mgr_os.start({"categorized_dir": "/w/c"})
        mgr_os.wait(2.0)
        self.assertEqual(mgr_os.status()["result"]["status"], "failed")  # type: ignore[index]

        t_proc = FakeProc(timeout=True)
        mgr_to = cd_review_jobs.CompileJobManager(
            popen=lambda _argv: t_proc,  # type: ignore[arg-type, return-value]
            kill_tree=lambda _pid: None,
        )
        with mock.patch("os.killpg", return_value=None):
            mgr_to.start({"categorized_dir": "/w/c"})
            mgr_to.wait(2.0)
        self.assertTrue(t_proc.killed)
        self.assertEqual(mgr_to.status()["result"]["status"], "failed")  # type: ignore[index]
        mgr_to._finish(999, "done", {})
        self.assertEqual(mgr_to.status()["result"]["status"], "failed")  # type: ignore[index]


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
