"""Tests for the wait that sees the Ollama server exit without reaping it.

Python 3.12 on macOS has no `os.waitid`, so kqueue stands in for it there. These tests
hide `os.waitid` where the interpreter has it, and time real child processes: an exit
ends the wait at once, a running child holds it for the whole grace, and neither is
reaped, since an unreaped child's pid cannot be reused before its tree is killed.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_ollama_server  # noqa: E402 - import follows the sys.path bootstrap above
import cs_proc  # noqa: E402 - same bootstrap
from cs_ollama_server import Server  # noqa: E402 - same bootstrap

#: A grace no test should ever wait out, and one short enough to wait out.
_LONG_GRACE_S, _SHORT_GRACE_S = 60.0, 0.5
#: The return code of a child its own SIGTERM ended.
_TERMINATED = -signal.SIGTERM
#: A child that says it is ready, then exits when its input closes.
_UNTIL_TOLD = "print('up', flush=True); input()"


@unittest.skipUnless(sys.platform == "darwin", "kqueue stands in on macOS alone")
class WaitWithoutWaitidTest(unittest.TestCase):
    """`_wait_unreaped` and `Server.stop` on a macOS Python with no `os.waitid`."""

    def setUp(self) -> None:
        patcher = mock.patch.object(os, "waitid", None, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def child(self) -> subprocess.Popen[bytes]:
        """A running child in its own group, killed and reaped when the test ends."""
        process = subprocess.Popen(
            [sys.executable, "-c", _UNTIL_TOLD],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        assert process.stdout is not None  # a pipe was asked for
        self.assertEqual(process.stdout.readline().strip(), b"up")
        return process

    def waited(self, process: subprocess.Popen[bytes], grace: float) -> float:
        """The seconds one wait on `process` took, once it is seen to reap nothing."""
        started = time.monotonic()
        cs_ollama_server._wait_unreaped(process, grace)
        took = time.monotonic() - started
        self.assertIsNone(process.returncode)
        return took

    def test_an_exit_ends_the_wait_and_is_left_to_reap(self) -> None:
        process = self.child()
        process.terminate()
        self.assertLess(self.waited(process, _LONG_GRACE_S), _LONG_GRACE_S / 2)
        # Already exited, so it cannot be watched; the wait still returns at once.
        self.assertLess(self.waited(process, _LONG_GRACE_S), _LONG_GRACE_S / 2)
        # The exit event can arrive just before the child is ready to be reaped.
        self.assertEqual(process.wait(timeout=cs_proc.REAP_GRACE_S), _TERMINATED)

    def test_a_running_child_holds_the_wait_for_the_whole_grace(self) -> None:
        process = self.child()
        self.assertGreaterEqual(self.waited(process, _SHORT_GRACE_S), _SHORT_GRACE_S)
        self.assertIsNone(process.poll())

    def test_stop_lets_the_server_end_itself_then_kills_before_reaping(self) -> None:
        process = self.child()
        reaped_at_kill: list[int | None] = []
        with mock.patch.object(
            cs_proc,
            "kill_tree",
            side_effect=lambda _pid: reaped_at_kill.append(process.returncode),
        ):
            Server(process, 0, Path("unused")).stop(grace=_LONG_GRACE_S)
        self.assertEqual(reaped_at_kill, [None])
        self.assertEqual(process.returncode, _TERMINATED)

    def test_a_kqueue_that_cannot_be_opened_still_kills_the_tree(self) -> None:
        process = self.child()
        with (
            mock.patch.object(select, "kqueue", side_effect=OSError("no descriptors")),
            mock.patch.object(cs_proc, "kill_tree") as kill_tree,
        ):
            Server(process, 0, Path("unused")).stop(grace=_LONG_GRACE_S)
        kill_tree.assert_called_once_with(process.pid)


if __name__ == "__main__":
    unittest.main()
