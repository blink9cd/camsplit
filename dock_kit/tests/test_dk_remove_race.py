"""Removing a waiting job races the drainer's claim, and the filesystem settles it.

A remove unlinks ``pending/<id>.json`` and the drainer's claim moves that same file to
``running/``; exactly one of the two finds it. Remove takes no lock, so a drainer is
never refused the drain lock because a remove is under way. Every state folder is made
under a temporary home (see ``_dk_state``), and no test starts a tool or posts a
notification (see ``_dk_seams``).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import FAKE_PYTHON, FakeTool, counting_clock, fake_seams  # noqa: E402
from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
from test_dk_cli_modes import ModesCase  # noqa: E402 - the CLI case with a fake clock
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported


class RemoveClaimOrderTests(StateCase):
    """Whichever of the unlink and the claim comes first wins; the other finds nothing."""

    def test_a_remove_before_the_claim_wins(self) -> None:
        dk_spool.enqueue(self.state, [self.item("a")], counting_clock())
        (listed,) = dk_spool.pending(self.state)
        self.assertTrue(dk_spool.remove_waiting(self.state, listed.job_id))
        self.assertIsNone(dk_spool.claim_waiting(listed))
        self.assertEqual(list((self.state / "running").iterdir()), [])

    def test_a_claim_before_the_remove_wins(self) -> None:
        dk_spool.enqueue(self.state, [self.item("a")], counting_clock())
        (listed,) = dk_spool.pending(self.state)
        claimed = dk_spool.claim_waiting(listed)
        assert claimed is not None
        self.assertFalse(dk_spool.remove_waiting(self.state, listed.job_id))
        self.assertTrue(claimed.path.is_file())
        self.assertEqual(claimed.path.parent.name, "running")
        self.assertEqual((claimed.job_id, claimed.item), (listed.job_id, listed.item))


class DrainerSkipsARemovedJobTest(DrainCase):
    """A job listed and then removed before its claim is skipped, and the queue goes on."""

    def test_the_drainer_skips_it_and_runs_the_next(self) -> None:
        self.queue("Removed", "Kept")
        real_pending = dk_spool.pending
        calls: list[int] = []

        def list_then_remove(state: Path) -> list[dk_spool.Job]:
            # The first listing goes stale at once: a remove takes its oldest job.
            jobs = real_pending(state)
            calls.append(len(jobs))
            if len(calls) == 1:
                self.assertTrue(dk_spool.remove_waiting(state, jobs[0].job_id))
            return jobs

        with mock.patch.object(dk_spool, "pending", side_effect=list_then_remove):
            records = self.drain()
        (record,) = records
        self.assertTrue(record.item.endswith("Kept"))
        self.assertEqual(self.tool.items(), ["Kept"])
        self.assertEqual([title for title, _ in self.notifier.posted], ["Kept"])
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(dk_spool.pending_names(self.state), [])
        self.assertEqual(list((self.state / "running").iterdir()), [])


class RemoveTakesNoLockTest(ModesCase):
    """--mode remove never takes the drain lock, so no drainer is ever refused it."""

    def test_remove_never_tries_the_lock(self) -> None:
        job = self.queue("Album")
        tries: list[Path] = []

        def record_try(path: Path) -> dk_drain.HeldLock | None:
            tries.append(path)
            return None

        seams = fake_seams(FakeTool(), self.notifier, acquire=record_try)
        code = self.run_modes("--mode", "remove", "--job", job.job_id, seams=seams)
        self.assertEqual(code, 0)
        self.assertEqual(tries, [])
        self.assertEqual(self.clock.sleeps, [])

    def test_a_drainer_during_a_remove_takes_the_lock_and_runs_a_new_job(self) -> None:
        job = self.queue("Album")
        real_remove = dk_spool.remove_waiting
        tool = FakeTool()

        def drain_then_remove(state: Path, job_id: str) -> bool:
            # Mid-remove, a new drop arrives and its drainer tries the lock: it must win
            # it and run the queue, never leave the new job stranded in pending/.
            self.queue("Late")
            manifest = dk_manifest.load_manifest(self.manifest_path)
            seams = fake_seams(tool, self.notifier)
            dk_drain.drain_records(manifest, state, FAKE_PYTHON, seams)
            return real_remove(state, job_id)

        with mock.patch.object(
            dk_spool, "remove_waiting", side_effect=drain_then_remove
        ):
            code = self.run_modes("--mode", "remove", "--job", job.job_id)
        # The drainer claimed the job first, so the remove finds it gone.
        self.assertEqual(code, 1)
        # Both were queued at the same fake tick, so their order is the ids' random tails.
        self.assertCountEqual(tool.items(), ["Album", "Late"])
        self.assertEqual(dk_spool.pending_names(self.kit_state), [])


if __name__ == "__main__":
    unittest.main()
