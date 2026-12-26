"""dk_stop: stopping the running job, with every process effect faked.

``stop`` signals a process group named in a file, so it refuses unless five checks agree
the file is current, writes the stop request before any signal, and escalates to SIGKILL
only once the action's grace has passed. No test here signals a process: ``killpg`` and
the liveness probes are recorders, and the clock is fake (the live test is
``test_dk_stop_live``). Every state folder is made under a temporary folder.
"""

from __future__ import annotations

import errno
import signal
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_seams import counting_clock  # noqa: E402 - puts the kit and siblings on sys.path
from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
import dk_actions  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stop  # noqa: E402 - on sys.path once _dk_seams is imported
import run_lock  # noqa: E402 - on sys.path once _dk_seams is imported

_PGID = 4242
_DRAINER = 4141
_SIGINT_SPEC = dk_actions.StopSpec(dk_actions.StopSignal.SIGINT, 5.0)
_SIGKILL = getattr(signal, "SIGKILL", 9)
_POSIX_STOP = "process groups and SIGKILL are POSIX only"


class FakeProcesses:
    """Fake stop seams: a group that ends after *ends_after* seconds of the fake clock.

    None keeps it alive for ever. ``killpg`` records each (pgid, signal) and may raise.
    """

    def __init__(self, ends_after: float | None = 0.0) -> None:
        self.now = 0.0
        self.ends_after = ends_after
        self.kills: list[tuple[int, int]] = []
        self.sleeps: list[float] = []
        self.kill_errors: list[BaseException | None] = []
        self.lock = True
        self.drainer = True
        self.on_kill: Callable[[], None] = lambda: None

    def killpg(self, pgid: int, sig: int) -> None:
        self.on_kill()
        self.kills.append((pgid, sig))
        error = self.kill_errors.pop(0) if self.kill_errors else None
        if error is not None:
            raise error

    def group_alive(self, pgid: int) -> bool:
        assert pgid == _PGID
        return self.ends_after is None or self.now < self.ends_after

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def seams(self) -> dk_stop.StopSeams:
        """StopSeams over these fakes."""
        return dk_stop.StopSeams(
            killpg=self.killpg,
            group_alive=self.group_alive,
            pid_alive=lambda pid: pid == _DRAINER and self.drainer,
            lock_held=lambda state: self.lock,
            sleep=self.sleep,
            monotonic=lambda: self.now,
        )


class StopCase(StateCase):
    """A state folder whose one job is claimed and named in running.json."""

    def setUp(self) -> None:
        super().setUp()
        (job,) = dk_spool.enqueue(self.state, [self.item("Album")], counting_clock())
        self.job = dk_spool.claim(job)
        self.job_id = job.job_id
        dk_running.write(self.state, self.running(self.job_id))
        self.processes = FakeProcesses()

    @staticmethod
    def running(job_id: str) -> dk_running.Running:
        """running.json's contents for *job_id*."""
        return dk_running.Running(
            job_id, "run", "/items/Album", "2026-01-01T00:00:00Z", _PGID, _DRAINER, None
        )

    def stop(
        self, job_id: str | None = None, spec: dk_actions.StopSpec = _SIGINT_SPEC
    ) -> str:
        """Stop *job_id* (the claimed job by default) through the fakes."""
        chosen = self.job_id if job_id is None else job_id
        return dk_stop.stop(self.state, chosen, spec, self.processes.seams())


@unittest.skipIf(sys.platform == "win32", _POSIX_STOP)
class StopRefusalTests(StopCase):
    """Each of the five checks refuses alone, before any request or signal."""

    def assert_refused(self, reason: str, job_id: str | None = None) -> None:
        """Stopping *job_id* is refused with *reason*, and nothing was sent or written."""
        with self.assertRaises(dk_stop.StopRefused) as caught:
            self.stop(job_id)
        self.assertEqual(str(caught.exception), reason)
        self.assertEqual(self.processes.kills, [])
        self.assertFalse((self.state / dk_running.STOP_NAME).exists())

    def test_a_malformed_job_id(self) -> None:
        self.assert_refused("not a job id: '../x'", "../x")

    def test_running_json_absent_or_naming_another_job(self) -> None:
        dk_running.clear(self.state)
        self.assert_refused(f"{self.job_id} is not running")
        other = "00000000000000000001-0123abcd"
        dk_running.write(self.state, self.running(other))
        self.assert_refused(f"{self.job_id} is not running")

    def test_no_claimed_job_file(self) -> None:
        dk_spool.finish(self.job)
        self.assert_refused(f"{self.job_id} is not claimed by a drainer")

    def test_no_drainer_holds_the_lock(self) -> None:
        self.processes.lock = False
        self.assert_refused("no drainer holds the queue")

    def test_the_drainer_is_gone(self) -> None:
        self.processes.drainer = False
        self.assert_refused(f"the drainer running {self.job_id} is gone")


@unittest.skipIf(sys.platform == "win32", _POSIX_STOP)
class StopSignalTests(StopCase):
    """The request comes first, then the action's signal, then SIGKILL past the grace."""

    def test_a_group_ending_inside_the_grace_is_stopped_without_sigkill(self) -> None:
        self.processes.ends_after = 0.25
        requested: list[bool] = []
        self.processes.on_kill = lambda: requested.append(
            dk_running.stop_requested(self.state, self.job_id)
        )
        self.assertEqual(self.stop(), "stopped")
        self.assertEqual(self.processes.kills, [(_PGID, signal.SIGINT)])
        self.assertEqual(requested, [True])
        self.assertEqual(self.processes.sleeps, [0.1, 0.2])

    def test_a_group_outliving_the_grace_is_killed(self) -> None:
        self.processes.ends_after = None
        self.assertEqual(self.stop(), "killed after 5 s")
        self.assertEqual(
            self.processes.kills,
            [(_PGID, signal.SIGINT), (_PGID, _SIGKILL)],
        )
        # An escalating poll, doubling and then cut to the grace left.
        sleeps = self.processes.sleeps
        self.assertEqual(sleeps[:5], [0.1, 0.2, 0.4, 0.8, 1.6])
        self.assertAlmostEqual(sleeps[5], 1.9)
        self.assertAlmostEqual(sum(sleeps), 5.0)

    def test_the_poll_interval_stops_doubling_at_two_seconds(self) -> None:
        self.processes.ends_after = None
        spec = dk_actions.StopSpec(dk_actions.StopSignal.SIGTERM, 10.0)
        self.assertEqual(self.stop(spec=spec), "killed after 10 s")
        self.assertEqual(self.processes.kills[0], (_PGID, signal.SIGTERM))
        self.assertEqual(max(self.processes.sleeps), 2.0)

    def test_a_group_already_gone_is_stopped(self) -> None:
        self.processes.kill_errors = [ProcessLookupError()]
        self.assertEqual(self.stop(), "stopped")
        self.assertEqual(self.processes.sleeps, [])

    def test_a_group_gone_at_the_kill_is_stopped(self) -> None:
        self.processes.ends_after = None
        self.processes.kill_errors = [None, ProcessLookupError()]
        self.assertEqual(self.stop(), "stopped")
        self.assertEqual(len(self.processes.kills), 2)


@unittest.skipIf(sys.platform == "win32", _POSIX_STOP)
class StopPermissionTests(StopCase):
    """EPERM from a real signal means the group is still there, never an escaped error.

    macOS answers ``killpg`` with EPERM while a group's only member is its unreaped
    zombie leader, so Stop keeps to its schedule: it waits after the first signal and
    reports the kill after SIGKILL, with the stop request already written.
    """

    @staticmethod
    def eperm() -> PermissionError:
        """The error ``killpg`` raises for a group it may not signal."""
        return PermissionError(errno.EPERM, "zombie leader")

    def test_eperm_on_the_first_signal_still_waits_for_the_group(self) -> None:
        self.processes.ends_after = 0.25
        self.processes.kill_errors = [self.eperm()]
        self.assertEqual(self.stop(), "stopped")
        self.assertEqual(self.processes.kills, [(_PGID, signal.SIGINT)])
        self.assertEqual(self.processes.sleeps, [0.1, 0.2])

    def test_eperm_on_the_first_signal_escalates_past_the_grace(self) -> None:
        self.processes.ends_after = None
        self.processes.kill_errors = [self.eperm(), None]
        self.assertEqual(self.stop(), "killed after 5 s")
        self.assertEqual(
            self.processes.kills,
            [(_PGID, signal.SIGINT), (_PGID, _SIGKILL)],
        )

    def test_eperm_on_the_kill_is_reported_as_the_kill(self) -> None:
        self.processes.ends_after = None
        self.processes.kill_errors = [self.eperm(), self.eperm()]
        self.assertEqual(self.stop(), "killed after 5 s")
        self.assertEqual(len(self.processes.kills), 2)
        self.assertTrue(dk_running.stop_requested(self.state, self.job_id))


class IsClaimedTests(StopCase):
    """dk_spool.is_claimed answers for running/ alone and refuses a bad id unread."""

    def test_claimed_then_finished(self) -> None:
        self.assertTrue(dk_spool.is_claimed(self.state, self.job_id))
        dk_spool.finish(self.job)
        self.assertFalse(dk_spool.is_claimed(self.state, self.job_id))

    def test_a_bad_id_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            dk_spool.is_claimed(self.state, "../running/x")


@unittest.skipIf(sys.platform == "win32", _POSIX_STOP)
class RealSeamsTests(StopCase):
    """The real probes: signal 0 only, and the real lock on a temporary state folder."""

    def test_the_real_killpg_signals_the_group(self) -> None:
        self.assertIs(dk_stop.real_seams().killpg, dk_stop.signal_group)
        with mock.patch.object(dk_stop.os, "killpg") as killpg:
            dk_stop.signal_group(_PGID, signal.SIGINT)
        killpg.assert_called_once_with(_PGID, signal.SIGINT)

    def test_group_alive_reads_the_probe(self) -> None:
        cases: list[tuple[BaseException | None, bool]] = [
            (None, True),
            (PermissionError(errno.EPERM, "not ours"), True),
            (ProcessLookupError(), False),
        ]
        for error, alive in cases:
            with (
                self.subTest(error=error),
                mock.patch.object(dk_stop.os, "killpg", side_effect=error) as probe,
            ):
                self.assertIs(dk_stop.real_seams().group_alive(_PGID), alive)
                probe.assert_called_once_with(_PGID, 0)

    def test_pid_alive_reads_the_probe(self) -> None:
        cases: list[tuple[BaseException | None, bool]] = [
            (None, True),
            (PermissionError(errno.EPERM, "not ours"), True),
            (ProcessLookupError(), False),
        ]
        for error, alive in cases:
            with (
                self.subTest(error=error),
                mock.patch.object(dk_stop.os, "kill", side_effect=error) as probe,
            ):
                self.assertIs(dk_stop.real_seams().pid_alive(_DRAINER), alive)
                probe.assert_called_once_with(_DRAINER, 0)

    def test_lock_held_probes_the_drain_lock(self) -> None:
        lock_held = dk_stop.real_seams().lock_held
        self.assertFalse(lock_held(self.state))
        held = run_lock.acquire(dk_drain.lock_path(self.state), private=True)
        assert held is not None
        try:
            self.assertTrue(lock_held(self.state))
        finally:
            held.release()
        self.assertFalse(lock_held(self.state))

    def test_a_lock_that_cannot_be_probed_is_not_held(self) -> None:
        lock = dk_drain.lock_path(self.state)
        lock.symlink_to(self.state / "elsewhere")
        self.assertFalse(dk_stop.real_seams().lock_held(self.state))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
