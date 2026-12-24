"""dk_drain: a run streams into ``running.json``, keeps its values and record, and stops.

The drainer writes ``running.json`` when the tool starts, rewrites it when the progress
text changes, and removes it however the run ends. A stop request naming the job makes
its record a stop, whatever the tool's exit. No test here starts a tool or posts a
notification (see ``_dk_seams``); every state folder is under a temporary folder.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_phase2_fixtures import phase2_document, write_icons  # noqa: E402 - test data
from _dk_seams import (  # noqa: E402 - puts the kit and its siblings on sys.path
    COUNTS_STDOUT,
    FAKE_PID,
    FAKE_PYTHON,
    FakeTool,
    counting_clock,
    fake_seams,
)
from test_dk_drain import DrainCase  # noqa: E402 - the drainer suites' shared case
import dk_drain  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_handoff  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_history  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_running  # noqa: E402 - on sys.path once _dk_seams is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_seams is imported

_SYNC_PYTHON = "/fake/sync-python"
_PROGRESS_STDOUT = (
    "track 1 of 2\ntrack 1 of 2\nnot progress\ntrack 2 of 2\n" + COUNTS_STDOUT
)


class StreamCase(DrainCase):
    """A drainer case over a manifest with actions, progress, a stop rule and a record."""

    def setUp(self) -> None:
        super().setUp()
        self.manifest = self.load(phase2_document())

    def load(self, document: dict[str, Any]) -> dk_manifest.Manifest:
        """Write *document* and its icons into a fresh tool folder, and load it."""
        folder = self.home / "tool" / f"dock{self.next_tick()}"
        folder.mkdir(parents=True)
        write_icons(folder)
        path = folder / "manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        return dk_manifest.load_manifest(path)

    def drain_with(self, **roles: str) -> list[dk_history.Record]:
        """Drain the queue with the fakes, giving the interpreter *roles*."""
        seams = fake_seams(self.tool, self.notifier)
        return dk_drain.drain_records(
            self.manifest, self.state, FAKE_PYTHON, seams, roles=roles
        )

    def seen_running(self) -> list[dk_running.Running | None]:
        """A list the tool fills, while it runs, with what running.json says."""
        seen: list[dk_running.Running | None] = []

        def look(argv: Sequence[str]) -> None:
            seen.append(dk_running.read(self.state))

        self.tool = FakeTool(during=look)
        return seen

    def leftovers(self) -> list[str]:
        """The running.json and stop-request files still in the state folder."""
        names = (dk_running.RUNNING_NAME, dk_running.STOP_NAME)
        return [name for name in names if (self.state / name).exists()]


class RunningFileTests(StreamCase):
    """running.json names the run while it runs and is gone however it ends."""

    def test_running_json_names_the_job_while_it_runs(self) -> None:
        (item,) = self.queue("Album")
        seen = self.seen_running()
        (record,) = self.drain_with()
        (running,) = seen
        assert running is not None
        self.assertEqual(
            (running.job_id, running.action, running.item, running.pgid),
            (record.job_id, "run", str(item), FAKE_PID),
        )
        self.assertEqual(running.started, record.started)
        self.assertIsNone(running.progress)
        self.assertEqual(self.leftovers(), [])

    def test_progress_rewrites_running_json_only_on_change(self) -> None:
        self.queue("Album")
        self.tool = FakeTool({"Album": (0, _PROGRESS_STDOUT)})
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            self.drain_with()
        written = [call.args[1].progress for call in write.call_args_list]
        self.assertEqual(written, [None, "track 1 of 2", "track 2 of 2"])
        values = [call.args[1].progress_values for call in write.call_args_list]
        self.assertEqual(
            values, [None, {"done": "1", "total": "2"}, {"done": "2", "total": "2"}]
        )
        self.assertEqual(self.leftovers(), [])

    def test_running_json_is_gone_after_a_timeout_and_a_raise(self) -> None:
        self.queue("Late", "Broken")
        self.tool = FakeTool(
            {
                "Late": subprocess.TimeoutExpired(["tool"], 3600),
                "Broken": OSError("no such tool"),
            }
        )
        late, broken = self.drain_with()
        self.assertEqual(late.exit_code, dk_drain.TIMED_OUT_EXIT)
        self.assertEqual(broken.summary, "could not run: OSError")
        self.assertEqual(self.leftovers(), [])

    def test_a_stale_running_json_and_stop_request_are_cleared_at_the_start(
        self,
    ) -> None:
        dk_spool.make_private_dir(self.state)
        stale = dk_running.Running("x", "run", "/i", "t", 4242, 4141, None)
        dk_running.write(self.state, stale)
        dk_running.request_stop(self.state, "00000000000000000001-0123abcd")
        self.assertEqual(self.drain_with(), [])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_progress_write_is_reported_and_the_run_finishes(self) -> None:
        self.queue("Album")
        self.tool = FakeTool({"Album": (0, _PROGRESS_STDOUT)})
        real_write = dk_running.write

        def fail_on_progress(state: Path, running: dk_running.Running) -> None:
            if running.progress is not None:
                raise PermissionError("read-only")
            real_write(state, running)

        stderr = io.StringIO()
        with (
            mock.patch.object(dk_running, "write", fail_on_progress),
            contextlib.redirect_stderr(stderr),
        ):
            (record,) = self.drain_with()
        self.assertEqual(record.exit_code, 0)
        self.assertIn(
            "could not update running.json: PermissionError", stderr.getvalue()
        )


class RecordFieldsTests(StreamCase):
    """A record keeps the summary's values and the run's record path."""

    def test_values_and_the_record_path_are_kept(self) -> None:
        self.queue("Album")
        stdout = "backup: .lyricstool/run-1/\n" + COUNTS_STDOUT
        self.tool = FakeTool({"Album": (0, stdout)})
        (record,) = self.drain_with()
        self.assertEqual(record.record, ".lyricstool/run-1/manifest.json")
        self.assertEqual(record.values["got"], "2")
        self.assertEqual(record.values["look"], "1")
        self.assertEqual(record.values["synced"], "2")
        self.assertEqual(dk_history.recent(self.state, 1), [record])

    def test_a_hostile_record_path_is_dropped(self) -> None:
        loose = {"pattern": "^backup: (?P<dir>\\S+)/", "file": "manifest.json"}
        self.manifest = self.load(phase2_document(record=loose))
        self.queue("Album")
        self.tool = FakeTool({"Album": (0, "backup: ../../x/\n" + COUNTS_STDOUT)})
        (record,) = self.drain_with()
        self.assertIsNone(record.record)
        self.assertEqual(record.exit_code, 0)

    def test_no_match_gives_no_values_and_no_record(self) -> None:
        self.queue("Album")
        self.tool = FakeTool({"Album": (0, "nothing\n")})
        (record,) = self.drain_with()
        self.assertEqual((record.values, record.record), ({}, None))

    def test_dropped_stdout_is_reported_on_stderr(self) -> None:
        self.queue("Album")
        run = dk_drain.ItemRun(0, COUNTS_STDOUT, "", dropped_bytes=12)
        self.tool = FakeTool({"Album": run})
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            (record,) = self.drain_with()
        self.assertEqual(record.values["got"], "2")
        self.assertIn("12 bytes of stdout past the cap were dropped", stderr.getvalue())


class RunningRecordTests(StreamCase):
    """running.json names the run's record from its first streamed record line."""

    def test_running_json_takes_the_record_from_a_streamed_line(self) -> None:
        self.queue("Album")
        stdout = "backup: .lyricstool/run-1/\n" + _PROGRESS_STDOUT
        self.tool = FakeTool({"Album": (0, stdout)})
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            (record,) = self.drain_with()
        written = [call.args[1].record for call in write.call_args_list]
        self.assertEqual(written, [None] + [".lyricstool/run-1/manifest.json"] * 3)
        self.assertEqual(record.record, ".lyricstool/run-1/manifest.json")

    def test_a_timed_out_run_keeps_its_record(self) -> None:
        self.queue("Late")

        def time_out(
            argv: Sequence[str], timeout: float, on_start: Any, on_line: Any
        ) -> dk_drain.ItemRun:
            on_start(FAKE_PID)
            on_line("backup: .lyricstool/run-7/")
            raise subprocess.TimeoutExpired(list(argv), timeout)

        seams = dataclasses.replace(
            fake_seams(self.tool, self.notifier), run_item=time_out
        )
        (late,) = dk_drain.drain_records(self.manifest, self.state, FAKE_PYTHON, seams)
        self.assertEqual(late.exit_code, dk_drain.TIMED_OUT_EXIT)
        self.assertEqual(late.record, ".lyricstool/run-7/manifest.json")


class AnnounceTests(StreamCase):
    """The drainer writes which way each result was announced to its stderr."""

    def test_the_drainer_writes_how_it_announced(self) -> None:
        for answer in ("app", "runner", "none"):
            with self.subTest(answer=answer):
                dk_spool.make_private_dir(self.state)
                self.queue(f"Stopped {answer}")
                (job,) = dk_spool.pending(self.state)
                dk_spool.claim(job)
                self.queue(f"Album {answer}")
                err = io.StringIO()
                with (
                    mock.patch.object(dk_handoff, "announce", return_value=answer),
                    contextlib.redirect_stderr(err),
                ):
                    first, second = self.drain_with()
                self.assertEqual(first.exit_code, dk_drain.STOPPED_EXIT)
                said = err.getvalue().splitlines()
                lines = [line for line in said if line.startswith("announced")]
                self.assertEqual(
                    lines,
                    [
                        f"announced {first.job_id}: {answer}",
                        f"announced {second.job_id}: {answer}",
                    ],
                )

    def test_a_real_announce_without_the_app_says_runner(self) -> None:
        self.queue("Album")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            (record,) = self.drain_with()
        self.assertIn(f"announced {record.job_id}: runner\n", err.getvalue())

    def test_the_announced_line_follows_a_stderr_with_no_final_newline(self) -> None:
        self.queue("Album")
        self.tool = FakeTool(outcomes={"Album": (0, COUNTS_STDOUT, "half a line")})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            (record,) = self.drain_with()
        self.assertIn(
            f"half a line\nannounced {record.job_id}: runner\n", err.getvalue()
        )

    def test_a_stderr_ending_its_line_gets_no_blank_line(self) -> None:
        self.queue("Album")
        self.tool = FakeTool(outcomes={"Album": (0, COUNTS_STDOUT, "a whole line\n")})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            (record,) = self.drain_with()
        self.assertIn(
            f"a whole line\nannounced {record.job_id}: runner\n", err.getvalue()
        )


class RoleTests(StreamCase):
    """An action's interpreter role comes from the roles the drainer is given."""

    def queue_sync(self, name: str) -> Path:
        """Make *name* and enqueue it for the sync action."""
        item = self.item(name)
        dk_spool.enqueue(
            self.state, [item], counting_clock(self.next_tick()), action="sync"
        )
        return item

    def test_a_sync_run_uses_the_sync_role_interpreter(self) -> None:
        self.queue_sync("Album")
        (record,) = self.drain_with(sync=_SYNC_PYTHON)
        ((argv, timeout),) = self.tool.calls
        self.assertEqual(argv[0], _SYNC_PYTHON)
        self.assertEqual(timeout, self.manifest.actions["sync"].timeout_seconds)
        self.assertEqual(record.action, "sync")

    def test_a_missing_role_fails_that_job_alone(self) -> None:
        self.queue_sync("Album")
        self.queue("Other")
        failed, ran = self.drain_with()
        self.assertEqual(
            (failed.exit_code, failed.summary),
            (dk_drain.COULD_NOT_RUN_EXIT, "could not run: missing interpreter"),
        )
        self.assertEqual(ran.exit_code, 0)
        self.assertEqual(self.tool.items(), ["Other"])

    def test_a_roles_note_is_named_in_the_missing_role_summary(self) -> None:
        self.queue_sync("Album")
        seams = fake_seams(self.tool, self.notifier)
        (failed,) = dk_drain.drain_records(
            self.manifest, self.state, FAKE_PYTHON, seams, roles_note="roles unreadable"
        )
        self.assertEqual(
            failed.summary, "could not run: missing interpreter (roles unreadable)"
        )

    def test_the_default_role_is_the_drainer_python_unless_roles_name_it(
        self,
    ) -> None:
        self.queue("One")
        self.drain_with()
        self.queue("Two")
        self.drain_with(**{"": "/fake/other-python"})
        self.assertEqual(
            [argv[0] for argv, _ in self.tool.calls],
            [FAKE_PYTHON, "/fake/other-python"],
        )


class StopRequestTests(StreamCase):
    """A stop request naming the job makes its record a stop, whatever the exit."""

    def test_a_requested_stop_is_recorded_as_stopped_even_on_exit_130(self) -> None:
        (item,) = self.queue("Album")
        (job,) = dk_spool.pending(self.state)

        def request(argv: Sequence[str]) -> None:
            dk_running.request_stop(self.state, job.job_id)

        self.tool = FakeTool({"Album": (130, "track 1 of 2\n")}, during=request)
        (record,) = self.drain_with()
        self.assertEqual(
            (record.exit_code, record.summary),
            (dk_drain.STOPPED_EXIT, dk_drain.STOPPED_SUMMARY),
        )
        self.assertEqual(self.notifier.posted, [(item.name, dk_drain.STOPPED_SUMMARY)])
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(list((self.state / "running").iterdir()), [])

    def test_a_request_naming_another_job_changes_nothing(self) -> None:
        self.queue("Album")

        def request(argv: Sequence[str]) -> None:
            dk_running.request_stop(self.state, "00000000000000000001-0123abcd")

        self.tool = FakeTool(during=request)
        (record,) = self.drain_with()
        self.assertEqual(record.exit_code, 0)
        self.assertEqual(self.leftovers(), [])

    def test_the_request_is_cleared_when_the_history_append_fails(self) -> None:
        self.queue("Album")
        (job,) = dk_spool.pending(self.state)

        def request(argv: Sequence[str]) -> None:
            dk_running.request_stop(self.state, job.job_id)

        self.tool = FakeTool(during=request)
        with (
            mock.patch.object(dk_history, "append", side_effect=OSError("full")),
            self.assertRaises(dk_drain.DrainStopped),
        ):
            self.drain_with()
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
