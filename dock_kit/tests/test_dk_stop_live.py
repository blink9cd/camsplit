"""dk_stop, live: the real drainer runs a real tool, and the real stop ends its whole group.

The tool is a short script written into a temporary folder: it starts a grandchild that
sleeps 60 s, prints one progress line, and on SIGINT finishes the write it has in hand
before exiting 130, as a tool saving files in place does. The drainer runs it in a
thread through the real streamed seam, so the tool leads a process group of its own; the
test stops it with SIGINT and a 5 s grace, then proves the group is gone, the write is
whole, the history holds a stop, and neither state file is left. ``HOME`` points at the
temporary folder throughout, notifications go to a recorder, every wait is bounded, and
once the group is known a cleanup kills it, so a test failing before the stop leaves
nothing running.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stop  # noqa: E402 - on sys.path once _dk_seams is imported

#: How long any one wait in this test may take before it fails.
_WAIT_SECONDS = 20.0
#: The stop's grace: far past the tool's 0.3 s finishing write, far short of its sleep.
_GRACE_SECONDS = 5.0

_TOOL = """\
import pathlib, signal, subprocess, sys, time
item = pathlib.Path(sys.argv[1])
stopping = []
signal.signal(signal.SIGINT, lambda signum, frame: stopping.append(signum))
grandchild = subprocess.Popen(["/bin/sleep", "60"])
(item / "grandchild.pid").write_text(str(grandchild.pid))
print("step 1 of 2", flush=True)
(item / "ready").write_text("")
deadline = time.monotonic() + 30
while not stopping and time.monotonic() < deadline:
    time.sleep(0.05)
time.sleep(0.3)  # the write in hand when the stop came
(item / "written").write_text("whole")
sys.exit(130)
"""

_MANIFEST = {
    "name": "stop-check",
    "action_title": "Stop check",
    "accepts": {"folders": True, "extensions": []},
    "actions": {
        "run": {
            "label": "Run",
            "command": ["{python}", "./stop_tool.py", "{item}"],
            "timeout_seconds": 60,
            "summary": {"pattern": "^never$", "sums": {}, "template": "never"},
            "progress": {
                "pattern": "^step (?P<done>\\d+) of (?P<total>\\d+)$",
                "template": "step {done} of {total}",
            },
            "stop": {"signal": "SIGINT", "grace_seconds": _GRACE_SECONDS},
        }
    },
}


def wait_for(check: Callable[[], bool], what: str) -> None:
    """Poll *check* on an escalating schedule until it holds; fail after the bound."""
    deadline = time.monotonic() + _WAIT_SECONDS
    delay = 0.01
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(delay)
        delay = min(delay * 2, 0.5)


def group_gone(pgid: int) -> bool:
    """Whether no process is left in the group *pgid*."""
    if sys.platform == "win32":
        return True
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


@unittest.skipIf(
    sys.platform == "win32", "process groups and SIGINT to a group are POSIX only"
)
class LiveStopTest(unittest.TestCase):
    """A real run, stopped for real, leaves nothing running and nothing behind."""

    def setUp(self) -> None:
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(home)}))
        tool = home / "tool"
        tool.mkdir()
        (tool / "stop_tool.py").write_text(_TOOL, encoding="utf-8", newline="\n")
        path = tool / "manifest.json"
        path.write_text(json.dumps(_MANIFEST), encoding="utf-8", newline="\n")
        self.manifest = dk_manifest.load_manifest(path)
        self.state = home / "state"
        self.item = home / "Album"
        self.item.mkdir()
        self.posted: list[Sequence[str]] = []
        self.group_ended = False

    def kill_group_unless_ended(self, pgid: int) -> None:
        """SIGKILL what is left of the group *pgid*, so a failed test leaves nothing running.

        Skipped once the test has seen the group end, since its id may be reused by then.
        A group already gone, or one answering EPERM because only its unreaped leader is
        left, has nothing to kill.
        """
        if self.group_ended or sys.platform == "win32":
            return
        try:  # pragma: no cover - runs only when the test fails before the group ends
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            return

    def notify(self, argv: Sequence[str]) -> int:
        """Record a notification instead of posting it."""
        self.posted.append(argv)
        return 0

    def start_drain(self) -> tuple[threading.Thread, list[dk_history.Record]]:
        """Queue the item and drain it in a thread; the thread and its records."""
        dk_spool.enqueue(self.state, [self.item], time.time_ns)
        seams = dk_drain.Seams(
            run_item=dk_drain.real_run_item,
            notify=self.notify,
            clock_ns=time.time_ns,
            now_iso=dk_drain.utc_now_iso,
        )
        records: list[dk_history.Record] = []

        def drain() -> None:
            records.extend(
                dk_drain.drain_records(self.manifest, self.state, sys.executable, seams)
            )

        thread = threading.Thread(target=drain, name="live drain", daemon=True)
        thread.start()
        return thread, records

    def running_with_progress(self) -> dk_running.Running:
        """running.json once the tool has printed its progress line and is ready."""
        found: list[dk_running.Running] = []

        def ready() -> bool:
            running = dk_running.read(self.state)
            if running is None or running.progress is None:
                return False
            found[:] = [running]
            return (self.item / "ready").exists()

        wait_for(ready, "the tool to start and report progress")
        return found[0]

    def test_stop_ends_the_whole_group_after_the_write_in_hand(self) -> None:
        if sys.platform == "win32":
            return
        thread, records = self.start_drain()
        running = self.running_with_progress()
        self.addCleanup(self.kill_group_unless_ended, running.pgid)
        self.assertEqual(running.progress, "step 1 of 2")
        self.assertEqual(running.drainer_pid, os.getpid())
        grandchild = int((self.item / "grandchild.pid").read_text(encoding="utf-8"))
        self.assertEqual(os.getpgid(grandchild), running.pgid)

        spec = self.manifest.actions[dk_actions.RUN].stop
        result = dk_stop.stop(self.state, running.job_id, spec, dk_stop.real_seams())

        self.assertEqual(result, "stopped")
        thread.join(timeout=_WAIT_SECONDS)
        self.assertFalse(thread.is_alive())
        wait_for(lambda: group_gone(running.pgid), "the process group to end")
        self.group_ended = True
        self.assertEqual((self.item / "written").read_text(encoding="utf-8"), "whole")
        (record,) = records
        self.assertEqual(
            (record.exit_code, record.summary),
            (dk_drain.STOPPED_EXIT, dk_drain.STOPPED_SUMMARY),
        )
        self.assertEqual(dk_history.recent(self.state, 5), [record])
        self.assertFalse((self.state / dk_running.RUNNING_NAME).exists())
        self.assertFalse((self.state / dk_running.STOP_NAME).exists())
        self.assertEqual(len(self.posted), 1)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
