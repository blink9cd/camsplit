"""Regression test: Server.stop always calls kill_tree in finally before tree_killed.set()."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import cs_ollama_server  # noqa: E402 - import follows sys.path bootstrap
import cs_proc  # noqa: E402 - same bootstrap
from cs_ollama_server import Server  # noqa: E402 - same bootstrap


class ServerStopInterruptTests(unittest.TestCase):
    """An interrupt during terminate() or _wait_unreaped() must still kill the tree."""

    def test_interrupt_during_wait_still_calls_kill_tree_before_marking_killed(
        self,
    ) -> None:
        proc = mock.MagicMock(spec=subprocess.Popen)
        proc.pid = 424242
        proc.returncode = None
        server = Server(proc, 11434, Path("ollama.log"))
        order: list[str] = []

        def fake_kill_tree(pid: int) -> None:
            self.assertEqual(pid, 424242)
            self.assertFalse(server.tree_killed.is_set())
            order.append("kill_tree")

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(
                cs_ollama_server,
                "_wait_unreaped",
                side_effect=KeyboardInterrupt("ctrl-c"),
            ),
            mock.patch.object(cs_proc, "kill_tree", side_effect=fake_kill_tree),
            self.assertRaises(KeyboardInterrupt),
        ):
            server.stop(grace=1.0)

        self.assertEqual(order, ["kill_tree"])
        self.assertTrue(server.tree_killed.is_set())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
