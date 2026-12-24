"""dk_drain: a job stranded in running/ is recorded as stopped, never run again.

A job is left in ``running/`` only when its drainer was stopped mid-run: Stop from
Finder's gear, or a crash. The next drainer, just past the lock, records each such job
with its own exit code and one notification, and removes it; the tool is not run on it.
No test here starts a tool or posts a notification (see ``_dk_seams``).
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import COUNTS_SUMMARY  # noqa: E402 - puts the kit and its siblings on sys.path
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported

#: The summary every stranded job is recorded and notified with.
STOPPED_SUMMARY = "stopped before it finished"


class StrandedCase(DrainCase):
    """A drainer case that can leave jobs in running/, as a stopped drainer would."""

    def strand(self, *names: str) -> list[dk_spool.Job]:
        """Queue one job per name and claim each, leaving them all in running/."""
        self.queue(*names)
        return [dk_spool.claim(job) for job in dk_spool.pending(self.state)]

    def running(self) -> list[Path]:
        """Every entry left in running/."""
        return list((self.state / "running").iterdir())


class StrandedJobTest(StrandedCase):
    """Each stranded job is recorded with exit -4, notified once, and removed."""

    def test_the_stopped_exit_code_is_minus_four(self) -> None:
        self.assertEqual(dk_drain.STOPPED_EXIT, -4)

    def test_a_stranded_job_is_recorded_not_run(self) -> None:
        (job,) = self.strand("Stopped")
        (record,) = self.drain()
        self.assertEqual(self.tool.calls, [])
        self.assertEqual(record.job_id, job.job_id)
        self.assertEqual(record.item, str(job.item))
        self.assertEqual(record.exit_code, dk_drain.STOPPED_EXIT)
        self.assertEqual(record.summary, STOPPED_SUMMARY)
        self.assertEqual(self.history(), [record])
        self.assertEqual(self.notifier.posted, [("Stopped", STOPPED_SUMMARY)])
        self.assertEqual(self.running(), [])

    def test_its_item_need_not_exist_any_more(self) -> None:
        (job,) = self.strand("Gone")
        assert job.item is not None
        job.item.rmdir()
        (record,) = self.drain()
        self.assertEqual(record.summary, STOPPED_SUMMARY)

    def test_stranded_jobs_are_recorded_before_the_queue_runs(self) -> None:
        self.strand("Stopped One", "Stopped Two")
        self.queue("Waiting")
        records = self.drain()
        self.assertEqual(
            [(Path(r.item).name, r.exit_code) for r in records],
            [("Stopped One", -4), ("Stopped Two", -4), ("Waiting", 0)],
        )
        self.assertEqual(self.tool.items(), ["Waiting"])
        self.assertEqual(self.notifier.posted[-1], ("Waiting", COUNTS_SUMMARY))
        self.assertEqual(self.running(), [])

    def test_a_later_drain_does_not_record_it_again(self) -> None:
        self.strand("Stopped")
        self.drain()
        self.assertEqual(self.drain(), [])
        self.assertEqual(len(self.history()), 1)


class StrandedRecordTest(StrandedCase):
    """A stranded job keeps the record its running.json named, and only its own."""

    def leave_running(self, job_id: str) -> None:
        """Write running.json for *job_id*, naming a record, as its drainer left it."""
        running = dk_running.Running(
            job_id, "run", "/items/x", "t", 4242, 4141, "track 2 of 3", ".r/1/m.json"
        )
        dk_running.write(self.state, running)

    def test_a_stranded_job_keeps_the_record_running_json_named(self) -> None:
        (job,) = self.strand("Stopped")
        self.leave_running(job.job_id)
        (record,) = self.drain()
        self.assertEqual(record.record, ".r/1/m.json")
        self.assertEqual(self.history(), [record])
        self.assertFalse((self.state / dk_running.RUNNING_NAME).exists())

    def test_a_stranded_job_keeps_the_record_and_its_base(self) -> None:
        (job,) = self.strand("Stopped")
        left = dk_running.Running(
            job.job_id, "run", "/items/x", "t", 4242, 4141, None, ".r/1/m.json"
        )
        dk_running.write(self.state, replace(left, record_base="/work"))
        (record,) = self.drain()
        self.assertEqual((record.record, record.record_base), (".r/1/m.json", "/work"))
        self.assertEqual(self.history(), [record])

    def test_a_base_without_a_record_is_not_kept(self) -> None:
        (job,) = self.strand("Stopped")
        left = dk_running.Running(job.job_id, "run", "/items/x", "t", 4242, 4141, None)
        dk_running.write(self.state, replace(left, record_base="/work"))
        (record,) = self.drain()
        self.assertEqual((record.record, record.record_base), (None, None))
        self.assertEqual(self.history(), [record])

    def test_a_stranded_job_of_another_id_takes_no_record(self) -> None:
        (job,) = self.strand("Stopped")
        self.leave_running("00000000000000000001-0123abcd")
        (record,) = self.drain()
        self.assertEqual(record.job_id, job.job_id)
        self.assertIsNone(record.record)


class StrandedFaultTest(StrandedCase):
    """A failure recording one stranded job stops neither the others nor the queue."""

    def test_a_failed_record_leaves_that_job_and_goes_on(self) -> None:
        first, _second = self.strand("First", "Second")
        self.queue("Waiting")
        real_append = dk_history.append
        calls: list[dk_history.Record] = []

        def fail_first(state: Path, record: dk_history.Record) -> None:
            calls.append(record)
            if len(calls) == 1:
                raise OSError(28, "full")
            real_append(state, record)

        err = io.StringIO()
        with (
            mock.patch.object(dk_history, "append", side_effect=fail_first),
            contextlib.redirect_stderr(err),
        ):
            records = self.drain()
        self.assertEqual([Path(r.item).name for r in records], ["Second", "Waiting"])
        # The one whose record failed stays where the next drainer will find it.
        self.assertEqual(self.running(), [first.path])
        self.assertFalse(run_lock.is_held(dk_drain.lock_path(self.state), private=True))
        # Said, not swallowed: the job's id and the error's type, never its text.
        self.assertIn(
            f"could not record stranded {first.job_id}: OSError\n", err.getvalue()
        )

    def test_a_file_that_cannot_be_removed_is_not_notified(self) -> None:
        (job,) = self.strand("Stuck")
        err = io.StringIO()
        refuse = PermissionError(13, "Permission denied")
        with (
            mock.patch.object(dk_spool, "finish", side_effect=refuse),
            contextlib.redirect_stderr(err),
        ):
            self.drain()
        # Removed before notified: a file that cannot be removed is recorded again by
        # each drainer, but never notified again and again.
        self.assertEqual(self.notifier.posted, [])
        self.assertEqual(self.running(), [job.path])
        self.assertIn(
            f"could not record stranded {job.job_id}: PermissionError", err.getvalue()
        )

    def test_a_job_that_vanished_is_skipped(self) -> None:
        (job,) = self.strand("Vanishing")
        real_append = dk_history.append

        def remove_then_append(state: Path, record: dk_history.Record) -> None:
            real_append(state, record)
            job.path.unlink()

        with mock.patch.object(dk_history, "append", side_effect=remove_then_append):
            (record,) = self.drain()
        self.assertEqual(record.exit_code, dk_drain.STOPPED_EXIT)
        self.assertEqual(self.running(), [])
        # Already gone is as good as removed: it is still notified, once.
        self.assertEqual(self.notifier.posted, [("Vanishing", STOPPED_SUMMARY)])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
