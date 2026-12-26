"""dk_drain: the one drainer, run against fake seams.

No test here starts a tool or posts a notification: ``run_item`` and the notifier are
recorders (see ``_dk_seams``). The drain lock is the real ``run_lock`` private lock on a
state folder under a temporary home, so the held-lock and handoff tests exercise the same
lock the CLI takes.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import (  # noqa: E402 - puts the kit and its siblings on sys.path
    COUNTS_STDOUT,
    COUNTS_SUMMARY,
    FAKE_PYTHON,
    FakeNotifier,
    FakeTool,
    counting_clock,
    fake_seams,
    load_manifest,
)
from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported


class DrainCase(StateCase):
    """A temporary state folder, the sample manifest, and fresh fakes."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = load_manifest(self.home / "tool" / "dock")
        self.tool = FakeTool()
        self.notifier = FakeNotifier()

    def queue(self, *names: str) -> list[Path]:
        """Make one item folder per name and enqueue them, in order."""
        items = [self.item(name) for name in names]
        dk_spool.enqueue(self.state, items, counting_clock(self.next_tick()))
        return items

    def next_tick(self) -> int:
        """A clock start past every job queued so far, so later jobs sort after."""
        self._tick = getattr(self, "_tick", 0) + 1000
        return self._tick

    def drain(self, seams: dk_drain.Seams | None = None) -> list[dk_history.Record]:
        """Drain the queue with *seams* (the fakes by default)."""
        chosen = seams or fake_seams(self.tool, self.notifier)
        return dk_drain.drain_records(self.manifest, self.state, FAKE_PYTHON, chosen)

    def history(self) -> list[dk_history.Record]:
        """Every record in the history, oldest first."""
        return dk_history.recent(self.state, 100)


class DrainOrderTest(DrainCase):
    """Items run oldest first, each recorded and notified under its folder's name."""

    def test_two_items_run_in_order_with_two_notifications(self) -> None:
        first, second = self.queue("Album One", "Album Two")
        ran = dk_drain.drain(
            self.manifest,
            self.state,
            FAKE_PYTHON,
            fake_seams(self.tool, self.notifier),
        )
        self.assertEqual(ran, 2)
        self.assertEqual(self.tool.items(), ["Album One", "Album Two"])
        self.assertEqual(
            self.notifier.posted,
            [("Album One", COUNTS_SUMMARY), ("Album Two", COUNTS_SUMMARY)],
        )
        self.assertEqual(
            [record.item for record in self.history()], [str(first), str(second)]
        )
        self.assertEqual(dk_spool.pending_names(self.state), [])
        self.assertEqual(list((self.state / "running").iterdir()), [])

    def test_each_run_gets_the_manifest_argv_and_timeout(self) -> None:
        (item,) = self.queue("Album")
        self.drain()
        expected = dk_manifest.item_argv(self.manifest, item, FAKE_PYTHON)
        self.assertEqual(self.tool.calls, [(expected, self.manifest.timeout_seconds)])

    def test_a_record_holds_the_job_summary_and_times(self) -> None:
        (item,) = self.queue("Album")
        (job_name,) = dk_spool.pending_names(self.state)
        (record,) = self.drain()
        self.assertEqual(record, self.history()[0])
        self.assertEqual(record.job_id, job_name.removesuffix(".json"))
        self.assertEqual(record.item, str(item))
        self.assertEqual(record.exit_code, 0)
        self.assertEqual(record.summary, COUNTS_SUMMARY)
        self.assertEqual(record.started, "2026-01-01T00:00:00Z")
        self.assertEqual(record.ended, "2026-01-01T00:00:01Z")

    def test_a_nonzero_exit_is_rendered_and_recorded(self) -> None:
        self.tool = FakeTool({"Album": (3, COUNTS_STDOUT)})
        self.queue("Album")
        (record,) = self.drain()
        self.assertEqual(record.exit_code, 3)
        self.assertEqual(record.summary, f"{COUNTS_SUMMARY}, exit 3")

    def test_an_empty_queue_runs_nothing(self) -> None:
        self.assertEqual(self.drain(), [])
        self.assertEqual(self.tool.calls, [])
        self.assertEqual(self.history(), [])

    def test_a_failed_notification_does_not_stop_the_queue(self) -> None:
        self.notifier = FakeNotifier(code=1)
        self.queue("One", "Two")
        self.assertEqual(len(self.drain()), 2)
        self.assertEqual(len(self.notifier.posted), 2)


class DrainFailureTest(DrainCase):
    """A run that times out, cannot start, or is refused fails that item alone."""

    def test_a_timeout_is_a_failed_record(self) -> None:
        timeout = subprocess.TimeoutExpired(["tool"], 3600)
        self.tool = FakeTool({"Slow": timeout})
        self.queue("Slow", "Fast")
        slow, fast = self.drain()
        self.assertEqual(slow.exit_code, dk_drain.TIMED_OUT_EXIT)
        self.assertEqual(slow.exit_code, -1)
        self.assertEqual(slow.summary, "timed out after 3600 s")
        self.assertEqual(fast.exit_code, 0)
        self.assertEqual(self.notifier.posted[0], ("Slow", "timed out after 3600 s"))

    def test_a_fractional_timeout_is_shown_as_written(self) -> None:
        self.manifest = load_manifest(self.home / "other", timeout_seconds=2.5)
        self.tool = FakeTool({"Slow": subprocess.TimeoutExpired(["tool"], 2.5)})
        self.queue("Slow")
        (record,) = self.drain()
        self.assertEqual(record.summary, "timed out after 2.5 s")

    def test_a_run_that_cannot_start_is_a_failed_record(self) -> None:
        self.tool = FakeTool({"Broken": FileNotFoundError(2, "No such file")})
        self.queue("Broken", "Fine")
        broken, fine = self.drain()
        self.assertEqual(broken.exit_code, dk_drain.COULD_NOT_RUN_EXIT)
        self.assertEqual(broken.exit_code, -2)
        # The type alone: the error's text may hold a path naming the home folder.
        self.assertEqual(broken.summary, "could not run: FileNotFoundError")
        self.assertEqual(fine.exit_code, 0)

    def test_a_refused_item_is_reported_and_the_rest_run(self) -> None:
        self.item("Album One")
        stray = self.items / "notes.txt"
        stray.write_text("x", encoding="utf-8", newline="\n")
        second = self.item("Album Two")
        dk_spool.enqueue(
            self.state,
            [self.items / "Album One", stray, second],
            counting_clock(),
        )
        records = self.drain()
        self.assertEqual(self.tool.items(), ["Album One", "Album Two"])
        refused = records[1]
        self.assertEqual(refused.exit_code, dk_drain.REFUSED_EXIT)
        self.assertEqual(refused.summary, "refused: this tool takes folders, not files")
        self.assertEqual(
            self.notifier.posted[1],
            ("notes.txt", "refused: this tool takes folders, not files"),
        )
        self.assertEqual(dk_spool.pending_names(self.state), [])

    def test_an_item_gone_since_it_was_queued_is_refused(self) -> None:
        (item,) = self.queue("Gone")
        item.rmdir()
        (record,) = self.drain()
        self.assertEqual(record.summary, "refused: it no longer exists")
        self.assertEqual(self.tool.calls, [])


class RefusalReasonTest(DrainCase):
    """Why the manifest does not take an item, worded for a notification."""

    def manifest_taking(
        self, folders: bool, extensions: list[str]
    ) -> dk_manifest.Manifest:
        """The sample manifest taking *folders* and *extensions*."""
        accepts = {"folders": folders, "extensions": extensions}
        return load_manifest(
            self.home / f"m{folders}{len(extensions)}", accepts=accepts
        )

    def file(self, name: str) -> Path:
        """A one-byte file *name* in the items folder."""
        path = self.items / name
        path.write_bytes(b"x")
        return path

    def test_an_accepted_item_has_no_reason(self) -> None:
        self.assertIsNone(dk_drain.refusal_reason(self.manifest, self.item("A")))
        mp3 = self.manifest_taking(False, [".mp3"])
        self.assertIsNone(dk_drain.refusal_reason(mp3, self.file("a.MP3")))

    def test_a_folder_given_to_a_files_only_tool(self) -> None:
        mp3 = self.manifest_taking(False, [".mp3", ".m4a"])
        self.assertEqual(
            dk_drain.refusal_reason(mp3, self.item("A")),
            "this tool takes .mp3 or .m4a files, not folders",
        )

    def test_a_file_of_the_wrong_kind(self) -> None:
        both = self.manifest_taking(True, [".mp3"])
        self.assertEqual(
            dk_drain.refusal_reason(both, self.file("a.txt")),
            "this tool takes folders or .mp3 files",
        )
        mp3 = self.manifest_taking(False, [".mp3"])
        self.assertEqual(
            dk_drain.refusal_reason(mp3, self.file("b.txt")),
            "this tool takes .mp3 files",
        )

    def test_a_missing_item(self) -> None:
        self.assertEqual(
            dk_drain.refusal_reason(self.manifest, self.items / "absent"),
            "it no longer exists",
        )

    def test_something_neither_file_nor_folder(self) -> None:
        # The null device is a character device: it exists, but is neither.
        self.assertEqual(
            dk_drain.refusal_reason(self.manifest, Path(os.devnull)),
            "it is neither a file nor a folder",
        )


class DrainLockTest(DrainCase):
    """One drainer at a time, and a job is never stranded at the handoff."""

    def test_a_held_lock_runs_nothing(self) -> None:
        self.queue("Album")
        dk_spool.make_private_dir(self.state)
        held = run_lock.acquire(dk_drain.lock_path(self.state), private=True)
        assert held is not None
        self.addCleanup(held.release)
        ran = dk_drain.drain(
            self.manifest,
            self.state,
            FAKE_PYTHON,
            fake_seams(self.tool, self.notifier),
        )
        self.assertEqual(ran, 0)
        self.assertEqual(self.tool.calls, [])
        self.assertEqual(len(dk_spool.pending_names(self.state)), 1)

    def test_the_lock_is_the_private_drain_lock_file(self) -> None:
        self.queue("Album")
        self.drain()
        lock = self.state / "drain.lock"
        self.assertEqual(dk_drain.lock_path(self.state), lock)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
        self.assertFalse(run_lock.is_held(lock, private=True))

    def test_a_job_enqueued_during_a_run_is_run(self) -> None:
        late = self.item("Late")

        def enqueue_once(_argv: Sequence[str]) -> None:
            if len(self.tool.calls) == 1:
                dk_spool.enqueue(self.state, [late], counting_clock(10**15))

        takes: list[Path] = []

        def counted_acquire(path: Path) -> dk_drain.HeldLock | None:
            takes.append(path)
            return dk_drain.acquire_private(path)

        self.tool = FakeTool(during=enqueue_once)
        self.queue("Early")
        seams = fake_seams(self.tool, self.notifier, counted_acquire)
        self.assertEqual(len(self.drain(seams)), 2)
        self.assertEqual(self.tool.items(), ["Early", "Late"])
        # The live drainer saw it: the lock was taken once, with no handoff needed.
        self.assertEqual(len(takes), 1)

    def test_a_job_enqueued_just_after_release_is_run(self) -> None:
        late = self.item("Late")
        acquired: list[str] = []

        def acquire_then_enqueue_on_release(path: Path) -> dk_drain.HeldLock | None:
            acquired.append(path.name)
            lock = run_lock.acquire(path, private=True)
            return _EnqueueOnRelease(lock, self.state, late, len(acquired) == 1)

        self.queue("Early")
        seams = fake_seams(self.tool, self.notifier, acquire_then_enqueue_on_release)
        self.assertEqual(len(self.drain(seams)), 2)
        self.assertEqual(self.tool.items(), ["Early", "Late"])
        self.assertEqual(acquired, ["drain.lock", "drain.lock"])

    def test_a_drainer_that_takes_the_freed_lock_keeps_the_job(self) -> None:
        late = self.item("Late")
        tries: list[Path] = []

        def lose_the_second_try(path: Path) -> dk_drain.HeldLock | None:
            tries.append(path)
            if len(tries) > 1:
                return None
            lock = run_lock.acquire(path, private=True)
            return _EnqueueOnRelease(lock, self.state, late, True)

        self.queue("Early")
        seams = fake_seams(self.tool, self.notifier, lose_the_second_try)
        self.assertEqual(len(self.drain(seams)), 1)
        self.assertEqual(len(dk_spool.pending_names(self.state)), 1)

    def test_an_unexpected_error_fails_that_job_alone(self) -> None:
        self.tool = FakeTool({"Album": RuntimeError("bug")})
        self.queue("Album", "Next")
        failed, after = self.drain()
        self.assertEqual(
            (failed.exit_code, failed.summary), (-2, "could not run: RuntimeError")
        )
        self.assertEqual(self.notifier.posted[0], ("Album", failed.summary))
        self.assertEqual(after.exit_code, 0)
        self.assertFalse(run_lock.is_held(self.state / "drain.lock", private=True))
        self.assertEqual(list((self.state / "running").iterdir()), [])


class _EnqueueOnRelease:
    """A held lock that, once released, enqueues *item* (when *armed*)."""

    def __init__(
        self, lock: run_lock.Lock | None, state: Path, item: Path, armed: bool
    ) -> None:
        assert lock is not None
        self._lock = lock
        self._state = state
        self._item = item
        self._armed = armed

    def release(self) -> None:
        self._lock.release()
        if self._armed:
            self._armed = False
            dk_spool.enqueue(self._state, [self._item], counting_clock(10**15))


class RealSeamsTest(unittest.TestCase):
    """The real seams that do no harm under test."""

    def test_the_utc_clock_is_iso_with_a_z(self) -> None:
        pattern = r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z"
        self.assertRegex(dk_drain.utc_now_iso(), re.compile(pattern))

    def test_the_default_lock_seam_is_the_private_run_lock(self) -> None:
        seams = dk_drain.Seams(
            run_item=FakeTool(),
            notify=FakeNotifier(),
            clock_ns=counting_clock(),
            now_iso=lambda: "",
        )
        self.assertIs(seams.acquire, dk_drain.acquire_private)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
