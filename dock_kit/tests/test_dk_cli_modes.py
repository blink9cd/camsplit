"""dock_kit.main's Phase 2 options and modes: --action, --format, --job, stop and remove.

Every run passes ``home=`` a temporary folder and fake seams (``_dk_seams``), and every
stop passes fake stop seams, so no test signals a process, sleeps, or touches the real
home. The fake clock answers ``sleep`` by moving itself on.
"""

from __future__ import annotations

import dataclasses
import json
import signal
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402
from _dk_seams import counting_clock  # noqa: E402
from test_dk_cli import CliCase  # noqa: E402 - the CLI case: a home and fakes
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_stop  # noqa: E402 - on sys.path once _dk_seams is imported

_PGID = 4242
_DRAINER = 4141
_MISSING_ID = "00000000000000000099-0123abcd"


class FakeClock:
    """A monotonic clock that a sleep moves on, recording each sleep."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def stop_seams(self, killed: list[tuple[int, int]]) -> dk_stop.StopSeams:
        """Stop seams over this clock: a drainer alive, a group that ends at once."""
        return dk_stop.StopSeams(
            killpg=lambda pgid, signum: killed.append((pgid, signum)),
            group_alive=lambda pgid: False,
            pid_alive=lambda pid: pid == _DRAINER,
            lock_held=lambda state: True,
            sleep=self.sleep,
            monotonic=lambda: self.now,
        )


class ModesCase(CliCase):
    """The CLI case with a fake clock and a record of signals sent."""

    def setUp(self) -> None:
        super().setUp()
        self.clock = FakeClock()
        self.killed: list[tuple[int, int]] = []

    def run_modes(self, *argv: str, seams: dk_drain.Seams | None = None) -> int:
        """Run main with *argv*, the fake stop seams and *seams* (fakes by default)."""
        return self.run_cli(
            *argv, seams=seams, stop_seams=self.clock.stop_seams(self.killed)
        )

    def queue(self, name: str, action: str = "run") -> dk_spool.Job:
        """Queue one item folder *name* for *action*; the job."""
        (job,) = dk_spool.enqueue(
            self.kit_state, [self.item(name)], counting_clock(), action=action
        )
        return job


class ActionOptionTest(ModesCase):
    """--action picks the action a queued job runs; run by default."""

    def test_enqueue_queues_the_named_action(self) -> None:
        album = self.item("Album")
        code = self.run_modes(
            "--mode", "enqueue", "--action", "undo", "--items", str(album)
        )
        self.assertEqual(code, 0)
        (job,) = dk_spool.pending(self.kit_state)
        self.assertEqual(job.action, "undo")

    def test_enqueue_and_drain_runs_the_named_action(self) -> None:
        album = self.item("Album")
        args = (
            "--mode",
            "enqueue-and-drain",
            "--action",
            "undo",
            "--items",
            str(album),
        )
        self.assertEqual(self.run_modes(*args), 0)
        (argv, _timeout) = self.tool.calls[0]
        self.assertEqual(argv[-1], "undo")
        self.assertEqual(self.history()[0].action, "undo")

    def test_the_default_is_run(self) -> None:
        album = self.item("Album")
        self.run_modes("--mode", "enqueue", "--items", str(album))
        (job,) = dk_spool.pending(self.kit_state)
        self.assertEqual(job.action, "run")

    def test_an_undeclared_action_is_a_usage_error(self) -> None:
        album = str(self.item("Album"))
        error = self.usage_error(
            "--mode", "enqueue", "--action", "sync", "--items", album
        )
        self.assertIn("no action sync", error)
        self.assertFalse(self.kit_state.exists())

    def test_action_is_refused_beside_any_other_mode(self) -> None:
        for mode in ("status", "drain"):
            with self.subTest(mode=mode):
                error = self.usage_error("--mode", mode, "--action", "run")
                self.assertIn("--action", error)


class FormatOptionTest(ModesCase):
    """--format json prints the status document; text is Phase 1's report."""

    def test_status_json_is_the_document(self) -> None:
        job = self.queue("Album", action="undo")
        self.assertEqual(self.run_modes("--mode", "status", "--format", "json"), 0)
        document = json.loads(self.out)
        self.assertEqual(document["format"], 1)
        self.assertEqual(
            document["waiting"],
            [{"job_id": job.job_id, "item": str(job.item), "action": "undo"}],
        )
        self.assertEqual(self.out.count("\n"), 1)

    def test_status_text_is_the_default(self) -> None:
        self.run_modes("--mode", "status")
        default = self.out
        self.assertEqual(self.run_modes("--mode", "status", "--format", "text"), 0)
        self.assertEqual(self.out, default)
        self.assertIn("pending: 0", self.out)

    def test_rows_limits_the_json_history(self) -> None:
        paths = [str(self.item(f"Album {n}")) for n in range(3)]
        self.run_modes("--mode", "enqueue-and-drain", "--items", *paths)
        self.run_modes("--mode", "status", "--format", "json", "--rows", "2")
        history = json.loads(self.out)["history"]
        names = [Path(each["item"]).name for each in history]
        self.assertEqual(names, ["Album 2", "Album 1"])

    def test_format_is_refused_beside_any_other_mode(self) -> None:
        error = self.usage_error("--mode", "drain", "--format", "json")
        self.assertIn("--format", error)

    def test_an_unknown_format_is_a_usage_error(self) -> None:
        self.assertIn("--format", self.usage_error("--mode", "status", "--format", "x"))


class JobOptionTest(ModesCase):
    """--job goes with stop and remove, and with nothing else."""

    def test_job_is_required_by_stop_and_remove(self) -> None:
        for mode in ("stop", "remove"):
            with self.subTest(mode=mode):
                error = self.usage_error("--mode", mode)
                self.assertIn(f"--job is required by --mode {mode}", error)

    def test_job_is_refused_beside_any_other_mode(self) -> None:
        error = self.usage_error("--mode", "status", "--job", _MISSING_ID)
        self.assertIn("--job goes with --mode forget, remove, or stop only", error)

    def test_stop_and_remove_take_one_job_only(self) -> None:
        for mode in ("stop", "remove"):
            with self.subTest(mode=mode):
                error = self.usage_error(
                    "--mode", mode, "--job", _MISSING_ID, "--job", _MISSING_ID
                )
                self.assertIn(f"--mode {mode} takes one --job", error)


class ForgetModeTest(ModesCase):
    """--mode forget removes the named runs from the history."""

    def record(self, number: int) -> dk_history.Record:
        """An invented finished run numbered *number*."""
        return dk_history.Record(
            job_id=f"{number:020d}-0123abcd",
            item=f"/items/album {number}",
            exit_code=0,
            summary="done",
            started="2026-01-01T00:00:00+00:00",
            ended="2026-01-01T00:01:00+00:00",
        )

    def test_forget_names_each_job_and_counts_them(self) -> None:
        for number in (1, 2, 3):
            dk_history.append(self.kit_state, self.record(number))
        argv = ["--mode", "forget"]
        for number in (1, 3, 9):
            argv += ["--job", self.record(number).job_id]
        self.assertEqual(self.run_modes(*argv), 0)
        self.assertEqual(self.out, "forgot 2\n")
        self.assertEqual(self.history(), [self.record(2)])

    def test_a_forgotten_newest_run_is_reported_and_never_a_bad_line(self) -> None:
        older = self.record(1)
        newest = dataclasses.replace(self.record(2), item=older.item)
        for each in (older, newest):
            dk_history.append(self.kit_state, each)
        self.run_modes("--mode", "forget", "--job", newest.job_id)
        self.assertEqual(self.run_modes("--mode", "status", "--format", "json"), 0)
        self.assertEqual(json.loads(self.out)["cleared_items"], [older.item])
        self.assertEqual(self.run_modes("--mode", "status"), 0)
        self.assertNotIn("not a record", self.out)

    def test_forget_needs_a_job(self) -> None:
        error = self.usage_error("--mode", "forget")
        self.assertIn("--job is required by --mode forget", error)

    def test_a_malformed_id_could_not_run(self) -> None:
        dk_history.append(self.kit_state, self.record(1))
        argv = ("--mode", "forget", "--job", self.record(1).job_id, "--job", "../x")
        self.assertEqual(self.run_modes(*argv), 2)
        self.assertIn("could not run: not a job id", self.err)
        self.assertEqual(self.history(), [self.record(1)])


class RemoveModeTest(ModesCase):
    """--mode remove takes a waiting job out of the queue, without the drain lock."""

    def test_a_waiting_job_is_removed(self) -> None:
        job = self.queue("Album")
        self.assertEqual(self.run_modes("--mode", "remove", "--job", job.job_id), 0)
        self.assertEqual(self.out, f"removed {job.job_id}\n")
        self.assertEqual(dk_spool.pending_names(self.kit_state), [])
        self.assertEqual(self.tool.calls, [])

    def test_a_job_not_waiting_exits_one(self) -> None:
        self.queue("Album")
        self.assertEqual(self.run_modes("--mode", "remove", "--job", _MISSING_ID), 1)
        self.assertIn(f"{_MISSING_ID}: not waiting (already started or gone)", self.err)
        self.assertEqual(len(dk_spool.pending_names(self.kit_state)), 1)

    def test_nothing_is_made_for_a_fresh_home(self) -> None:
        self.assertEqual(self.run_modes("--mode", "remove", "--job", _MISSING_ID), 1)
        self.assertFalse(self.kit_state.exists())

    def test_a_claimed_job_is_not_waiting(self) -> None:
        job = self.queue("Album")
        dk_spool.claim(dk_spool.pending(self.kit_state)[0])
        self.assertEqual(self.run_modes("--mode", "remove", "--job", job.job_id), 1)
        self.assertTrue(dk_spool.is_claimed(self.kit_state, job.job_id))

    def test_a_malformed_id_could_not_run(self) -> None:
        self.assertEqual(self.run_modes("--mode", "remove", "--job", "../x"), 2)
        self.assertIn("could not run: not a job id", self.err)


class StopModeTest(ModesCase):
    """--mode stop stops the running job by its action's own stop rule."""

    def setUp(self) -> None:
        super().setUp()
        tool = self.home / "tool" / "dock"
        write_icons(tool)
        self.manifest_path.write_text(
            json.dumps(phase2_document()), encoding="utf-8", newline="\n"
        )

    def start(self, action: str = "run") -> str:
        """Claim one job for *action* and name it in running.json; its id."""
        job = dk_spool.claim(self.queue("Album", action=action))
        running = dk_running.Running(
            job.job_id,
            action,
            str(job.item),
            "2026-01-01T00:00:00Z",
            _PGID,
            _DRAINER,
            None,
        )
        dk_running.write(self.kit_state, running)
        return job.job_id

    def test_the_running_job_is_stopped_by_its_action_signal(self) -> None:
        job_id = self.start()
        self.assertEqual(self.run_modes("--mode", "stop", "--job", job_id), 0)
        self.assertEqual(self.out, "stopped\n")
        self.assertEqual(self.killed, [(_PGID, signal.SIGINT)])
        self.assertTrue(dk_running.stop_requested(self.kit_state, job_id))

    def test_another_action_uses_its_own_stop_rule(self) -> None:
        job_id = self.start(action="undo")
        self.assertEqual(self.run_modes("--mode", "stop", "--job", job_id), 0)
        self.assertEqual(self.killed, [(_PGID, signal.SIGTERM)])

    def test_a_job_not_running_is_refused(self) -> None:
        self.start()
        self.assertEqual(self.run_modes("--mode", "stop", "--job", _MISSING_ID), 1)
        self.assertEqual(self.err, f"refused: {_MISSING_ID} is not running\n")
        self.assertEqual(self.killed, [])

    def test_an_action_the_manifest_lacks_is_refused(self) -> None:
        job_id = self.start(action="gone")
        self.assertEqual(self.run_modes("--mode", "stop", "--job", job_id), 1)
        self.assertIn(
            "refused: it runs gone, which the manifest does not declare", self.err
        )
        self.assertEqual(self.killed, [])
        self.assertFalse(dk_running.stop_requested(self.kit_state, job_id))

    def test_a_malformed_id_is_refused(self) -> None:
        self.assertEqual(self.run_modes("--mode", "stop", "--job", "../x"), 1)
        self.assertIn("refused: not a job id", self.err)

    def test_the_real_stop_seams_refuse_with_nothing_running(self) -> None:
        # No stop seams given: the real ones, which a refusal never reaches.
        self.assertEqual(self.run_cli("--mode", "stop", "--job", _MISSING_ID), 1)
        self.assertIn("is not running", self.err)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
