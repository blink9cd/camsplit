"""dk_running: ``running.json`` and the stop request, written whole and read warily.

``running.json`` names the job a drainer is running and the process group to signal, so
a reader that cannot trust it must get None, never a guess: a pgid of 0 or 1 would aim a
signal at the reader's own group or at every process it may signal. Every state folder
is made under a temporary folder (see ``_dk_state``), never under the real home.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
import dk_actions  # noqa: E402 - on sys.path once _dk_state is imported
import dk_running  # noqa: E402 - on sys.path once _dk_state is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_state is imported

_JOB_ID = "00000000000000000042-0123abcd"
_OTHER_ID = "00000000000000000043-0123abcd"
_FOUR_OF_ELEVEN = {"done": "4", "total": "11"}


def _reading(text: str, **values: str) -> dk_actions.ProgressReading:
    """A progress reading of *text* from the named groups *values*."""
    return dk_actions.ProgressReading(text, values)


def _running(**changes: Any) -> dk_running.Running:
    """A valid Running, with *changes* applied."""
    fields: dict[str, Any] = {
        "job_id": _JOB_ID,
        "action": "run",
        "item": str(Path("/items/Album")),
        "started": "2026-01-01T00:00:00Z",
        "pgid": 4242,
        "drainer_pid": 4141,
        "progress": None,
    }
    fields.update(changes)
    return dk_running.Running(**fields)


class RunningCase(StateCase):
    """A state case whose state folder exists, as it does once a job is claimed."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)

    def plant(self, document: object) -> None:
        """Write *document* as running.json, as anything else might."""
        text = json.dumps(document)
        (self.state / dk_running.RUNNING_NAME).write_text(
            text, encoding="utf-8", newline="\n"
        )

    def mode(self, name: str) -> int:
        """The permission bits of the state folder's *name*."""
        return stat.S_IMODE((self.state / name).stat().st_mode)


class RunningFileTests(RunningCase):
    """write, read and clear round trip, privately and atomically."""

    def test_a_written_running_reads_back(self) -> None:
        running = _running(progress="track 4 of 11")
        dk_running.write(self.state, running)
        self.assertEqual(dk_running.read(self.state), running)
        if sys.platform != "win32":
            self.assertEqual(self.mode(dk_running.RUNNING_NAME), 0o600)

    def test_a_rewrite_replaces_the_file_and_leaves_no_staging_file(self) -> None:
        dk_running.write(self.state, _running())
        dk_running.write(self.state, _running(progress="track 1 of 2"))
        self.assertEqual(dk_running.read(self.state), _running(progress="track 1 of 2"))
        names = sorted(path.name for path in self.state.iterdir())
        self.assertEqual(names, [dk_running.RUNNING_NAME])

    def test_progress_values_read_back(self) -> None:
        running = _running(progress="track 4 of 11", progress_values=_FOUR_OF_ELEVEN)
        dk_running.write(self.state, running)
        self.assertEqual(dk_running.read(self.state), running)

    def test_the_write_is_an_atomic_replace(self) -> None:
        with mock.patch.object(
            dk_running.atomic_write, "replace_bytes", autospec=True
        ) as replace:
            dk_running.write(self.state, _running())
        (call,) = replace.call_args_list
        self.assertEqual(call.args[0], self.state / dk_running.RUNNING_NAME)
        self.assertEqual(call.kwargs, {"mode": 0o600})

    def test_absent_reads_none_and_clear_is_fine_when_missing(self) -> None:
        self.assertIsNone(dk_running.read(self.state))
        dk_running.clear(self.state)
        dk_running.write(self.state, _running())
        dk_running.clear(self.state)
        self.assertIsNone(dk_running.read(self.state))


class RunningRefusalTests(RunningCase):
    """A running.json that is not exactly a Running reads as None."""

    def valid(self) -> dict[str, Any]:
        """A valid running.json document."""
        dk_running.write(self.state, _running())
        path = self.state / dk_running.RUNNING_NAME
        document: dict[str, Any] = json.loads(path.read_bytes())
        return document

    def assert_refused(self, document: object) -> None:
        """*document*, planted, reads as None."""
        self.plant(document)
        self.assertIsNone(dk_running.read(self.state))

    def test_each_hostile_or_broken_field_is_refused(self) -> None:
        cases: list[tuple[str, object]] = [
            ("pgid", 0),
            ("pgid", 1),
            ("pgid", -5),
            ("pgid", True),
            ("pgid", "4242"),
            ("drainer_pid", 0),
            ("drainer_pid", False),
            ("job_id", "../escape"),
            ("job_id", 42),
            ("action", None),
            ("item", 3),
            ("started", None),
            ("progress", 7),
            ("record", 7),
            ("record", ["a"]),
            ("progress_values", 7),
            ("progress_values", "4 of 11"),
            ("progress_values", ["4", "11"]),
            ("progress_values", {"done": 4}),
            ("progress_values", {"done": None}),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                document = self.valid()
                document[key] = value
                self.assert_refused(document)

    def test_a_missing_or_extra_key_is_refused(self) -> None:
        document = self.valid()
        del document["pgid"]
        self.assert_refused(document)
        document = self.valid()
        document["extra"] = 1
        self.assert_refused(document)

    def test_a_running_file_from_before_the_upgrade_still_reads(self) -> None:
        document = self.valid()
        del document["record"]
        self.plant(document)
        self.assertEqual(dk_running.read(self.state), _running())

    def test_a_running_file_from_before_progress_values_still_reads(self) -> None:
        for drop_record in (False, True):
            with self.subTest(drop_record=drop_record):
                document = self.valid()
                del document["progress_values"]
                if drop_record:
                    del document["record"]
                self.plant(document)
                self.assertEqual(dk_running.read(self.state), _running())

    def test_a_running_file_with_an_unknown_key_is_refused(self) -> None:
        for drop_record in (False, True):
            with self.subTest(drop_record=drop_record):
                document = self.valid()
                if drop_record:
                    del document["record"]
                document["rows"] = []
                self.assert_refused(document)

    def test_a_record_reads_back(self) -> None:
        dk_running.write(self.state, _running(record=".run/1/manifest.json"))
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.record, ".run/1/manifest.json")
        # One that could reach outside the item reads as none, as the history's does.
        dk_running.write(self.state, _running(record="../x/manifest.json"))
        self.assertEqual(dk_running.read(self.state), _running())

    def test_not_an_object_not_json_or_not_utf8_is_refused(self) -> None:
        self.assert_refused([1, 2])
        path = self.state / dk_running.RUNNING_NAME
        path.write_bytes(b"{not json")
        self.assertIsNone(dk_running.read(self.state))
        path.write_bytes(b"\xff\xfe")
        self.assertIsNone(dk_running.read(self.state))

    def test_an_oversized_file_is_refused_unread(self) -> None:
        document = self.valid()
        document["progress"] = "x" * dk_running.MAX_RUNNING_BYTES
        self.assert_refused(document)

    def test_a_symlink_is_refused(self) -> None:
        dk_running.write(self.state, _running())
        real = self.state / "elsewhere.json"
        (self.state / dk_running.RUNNING_NAME).rename(real)
        (self.state / dk_running.RUNNING_NAME).symlink_to(real)
        self.assertIsNone(dk_running.read(self.state))


class StopRequestTests(RunningCase):
    """request_stop names one job, privately; stop_requested matches only that job."""

    def test_a_request_names_its_job_only(self) -> None:
        self.assertFalse(dk_running.stop_requested(self.state, _JOB_ID))
        dk_running.request_stop(self.state, _JOB_ID)
        self.assertTrue(dk_running.stop_requested(self.state, _JOB_ID))
        self.assertFalse(dk_running.stop_requested(self.state, _OTHER_ID))
        if sys.platform != "win32":
            self.assertEqual(self.mode(dk_running.STOP_NAME), 0o600)
        text = (self.state / dk_running.STOP_NAME).read_text(encoding="ascii")
        self.assertEqual(text, _JOB_ID)

    def test_clear_stop_removes_it_and_is_fine_when_missing(self) -> None:
        dk_running.clear_stop(self.state)
        dk_running.request_stop(self.state, _JOB_ID)
        dk_running.clear_stop(self.state)
        self.assertFalse((self.state / dk_running.STOP_NAME).exists())

    def test_a_bad_job_id_is_refused_before_the_disk(self) -> None:
        with self.assertRaises(ValueError):
            dk_running.request_stop(self.state, "../../x")
        self.assertFalse((self.state / dk_running.STOP_NAME).exists())

    def test_an_oversized_or_linked_request_is_not_a_request(self) -> None:
        path = self.state / dk_running.STOP_NAME
        path.write_text(_JOB_ID + " " * 100, encoding="ascii", newline="\n")
        self.assertFalse(dk_running.stop_requested(self.state, _JOB_ID))
        real = self.state / "real"
        real.write_text(_JOB_ID, encoding="ascii", newline="\n")
        path.unlink()
        path.symlink_to(real)
        self.assertFalse(dk_running.stop_requested(self.state, _JOB_ID))


class RunWatchTests(RunningCase):
    """A RunWatch writes running.json at start and on each new progress text."""

    def watch(
        self, render: Any = None, record_spec: Any = None
    ) -> tuple[dk_running.RunWatch, list[str]]:
        """A RunWatch over a fresh job, and the warnings it gives."""
        job = dk_spool.Job(_JOB_ID, Path("/items/Album"), self.state / "j", "sync")
        warnings: list[str] = []
        started = "2026-01-01T00:00:00Z"
        return (
            dk_running.RunWatch(
                self.state, job, started, render, warnings.append, record_spec
            ),
            warnings,
        )

    def record_watch(self) -> dk_running.RunWatch:
        """A started RunWatch with a record rule: ``record: <dir>/``, ``run.json``."""
        spec = dk_view_spec.RecordSpec(
            re.compile(r"^record: (?P<dir>\S+)/$"), "run.json"
        )
        watch, _ = self.watch(record_spec=spec)
        watch.on_start(4242)
        return watch

    def test_the_record_is_set_once(self) -> None:
        watch = self.record_watch()
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            for line in ("step", "record: .r/1/", "record: .r/2/", "record: .r/1/"):
                watch.on_line(line)
        self.assertEqual(
            [c.args[1].record for c in write.call_args_list], [".r/1/run.json"]
        )
        self.assertEqual(watch.record, ".r/1/run.json")
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.record, ".r/1/run.json")

    def test_a_record_line_leading_out_of_the_item_is_ignored(self) -> None:
        watch = self.record_watch()
        for line in ("record: ../x/", "record: /abs/"):
            watch.on_line(line)
        self.assertIsNone(watch.record)
        watch.on_line("record: .r/3/")
        self.assertEqual(watch.record, ".r/3/run.json")

    def test_no_record_rule_or_a_line_before_start_keeps_no_record(self) -> None:
        watch, _ = self.watch()
        watch.on_start(4242)
        watch.on_line("record: .r/1/")
        self.assertIsNone(watch.record)
        spec = dk_view_spec.RecordSpec(
            re.compile(r"^record: (?P<dir>\S+)/$"), "run.json"
        )
        early, _ = self.watch(record_spec=spec)
        with mock.patch.object(dk_running, "write") as write:
            early.on_line("record: .r/1/")
        write.assert_not_called()
        self.assertEqual(early.record, ".r/1/run.json")

    def test_a_failed_record_write_warns_and_the_run_goes_on(self) -> None:
        watch = self.record_watch()
        with mock.patch.object(dk_running, "write", side_effect=OSError):
            watch.on_line("record: .r/1/")
        self.assertEqual(watch.record, ".r/1/run.json")

    def test_start_writes_the_job_with_no_progress(self) -> None:
        watch, _ = self.watch()
        watch.on_start(4242)
        self.assertEqual(
            dk_running.read(self.state),
            _running(action="sync", drainer_pid=os.getpid()),
        )

    def test_progress_rewrites_only_on_change(self) -> None:
        texts = {"a": _reading("one"), "b": _reading("one"), "d": _reading("two")}
        watch, _ = self.watch(texts.get)
        watch.on_start(4242)
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            for line in "abcd":
                watch.on_line(line)
        written = [call.args[1].progress for call in write.call_args_list]
        self.assertEqual(written, ["one", "two"])
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.progress, "two")

    def test_progress_values_are_kept_and_rewrite_when_only_they_change(self) -> None:
        # A template need not show every group, so the same text can carry new values.
        readings = {
            "a": _reading("busy", done="1", total="2"),
            "b": _reading("busy", done="1", total="2"),
            "c": _reading("busy", done="2", total="2"),
        }
        watch, _ = self.watch(readings.get)
        watch.on_start(4242)
        with mock.patch.object(dk_running, "write", wraps=dk_running.write) as write:
            for line in "abc":
                watch.on_line(line)
        written = [call.args[1].progress_values for call in write.call_args_list]
        self.assertEqual(
            written, [{"done": "1", "total": "2"}, {"done": "2", "total": "2"}]
        )
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.progress_values, {"done": "2", "total": "2"})

    def test_start_writes_no_progress_values(self) -> None:
        watch, _ = self.watch()
        watch.on_start(4242)
        running = dk_running.read(self.state)
        assert running is not None
        self.assertIsNone(running.progress_values)

    def test_no_progress_rule_or_a_line_before_start_writes_nothing(self) -> None:
        watch, _ = self.watch()
        watch.on_start(4242)
        with mock.patch.object(dk_running, "write") as write:
            watch.on_line("anything")
        write.assert_not_called()
        early, _ = self.watch(lambda line: _reading("text"))
        with mock.patch.object(dk_running, "write") as write:
            early.on_line("before start")
        write.assert_not_called()

    def test_a_failed_progress_write_warns_and_the_run_goes_on(self) -> None:
        watch, warnings = self.watch(_reading)
        watch.on_start(4242)
        with mock.patch.object(dk_running, "write", side_effect=PermissionError):
            watch.on_line("track 1 of 2")
        self.assertEqual(warnings, ["could not update running.json: PermissionError\n"])

    def test_a_failed_start_write_raises(self) -> None:
        watch, _ = self.watch()
        with (
            mock.patch.object(dk_running, "write", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            watch.on_start(4242)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
