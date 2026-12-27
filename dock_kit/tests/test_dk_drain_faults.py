"""dk_drain: no single item may block the queue, and a stopped queue says so.

An error while handling one job fails that job alone: it is recorded, notified and
finished, and the next job runs. An error outside any one job (the lock, the listing, the
history) stops the drain with the lock released and one notification. Every fault here
is injected through a patched seam on a temporary state folder; no tool runs and no
notification is shown.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import fake_seams  # noqa: E402 - puts the kit and its siblings on sys.path
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported

_REAL_IS_DIR: Callable[[Path], bool] = Path.is_dir


def unreadable(name: str) -> Callable[[Path], bool]:
    """An ``is_dir`` that raises PermissionError for the item called *name* alone."""

    def is_dir(path: Path) -> bool:
        if path.name == name:
            raise PermissionError(13, "Permission denied")
        return _REAL_IS_DIR(path)

    return is_dir


class OneJobFaultTest(DrainCase):
    """An error raised while handling one job is that job's failed record."""

    def test_an_unreadable_item_fails_and_the_next_runs(self) -> None:
        self.queue("Locked", "Open")
        with mock.patch.object(
            Path, "is_dir", autospec=True, side_effect=unreadable("Locked")
        ):
            locked, opened = self.drain()
        self.assertEqual(
            (locked.exit_code, locked.summary), (-2, "could not run: PermissionError")
        )
        self.assertEqual(self.notifier.posted, [])
        self.assertEqual(opened.exit_code, 0)
        self.assertEqual(self.tool.items(), ["Open"])
        self.assertEqual(list((self.state / "running").iterdir()), [])
        self.assertEqual(dk_spool.pending_names(self.state), [])

    def test_a_later_drain_is_not_jammed_by_it(self) -> None:
        self.queue("Locked")
        with mock.patch.object(
            Path, "is_dir", autospec=True, side_effect=unreadable("Locked")
        ):
            self.drain()
        self.queue("Later")
        (record,) = self.drain()
        self.assertTrue(record.item.endswith("Later"))


class QueueStoppedTest(DrainCase):
    """An error outside any one job stops the drain, said once, with the lock freed."""

    def stopped(self) -> dk_drain.DrainStopped:
        """The DrainStopped a drain raises; the lock must be free afterward."""
        with self.assertRaises(dk_drain.DrainStopped) as caught:
            self.drain()
        lock = dk_drain.lock_path(self.state)
        self.assertFalse(run_lock.is_held(lock, private=True))
        return caught.exception

    def test_a_history_failure_posts_one_queue_stopped_notification(self) -> None:
        self.queue("Album", "Next")
        with mock.patch.object(dk_history, "append", side_effect=OSError(28, "full")):
            error = self.stopped()
        self.assertEqual(
            self.notifier.posted, [("Find lyrics", "queue stopped: OSError")]
        )
        self.assertIsInstance(error.cause, OSError)
        self.assertEqual(error.records, [])

    def test_the_items_run_before_the_stop_are_kept(self) -> None:
        self.queue("First", "Second")
        real_append = dk_history.append
        calls: list[dk_history.Record] = []

        def append_once(state: Path, record: dk_history.Record) -> None:
            calls.append(record)
            if len(calls) > 1:
                raise OSError(28, "full")
            real_append(state, record)

        with mock.patch.object(dk_history, "append", side_effect=append_once):
            error = self.stopped()
        self.assertEqual([Path(r.item).name for r in error.records], ["First"])
        self.assertEqual(
            self.notifier.posted, [("Find lyrics", "queue stopped: OSError")]
        )
        self.assertTrue(str(error).startswith("queue stopped: OSError"))

    def test_a_lock_failure_posts_one_queue_stopped_notification(self) -> None:
        self.queue("Album")

        def refuse(_path: Path) -> dk_drain.HeldLock | None:
            raise OSError(5, "I/O error")

        with self.assertRaises(dk_drain.DrainStopped):
            self.drain(fake_seams(self.tool, self.notifier, refuse))
        self.assertEqual(
            self.notifier.posted, [("Find lyrics", "queue stopped: OSError")]
        )
        self.assertEqual(self.tool.calls, [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
