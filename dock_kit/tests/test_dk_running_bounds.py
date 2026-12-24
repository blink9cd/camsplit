"""dk_running: ``running.json`` stays under the reader's cap, whatever a line holds.

The reader refuses a running file past ``MAX_RUNNING_BYTES``, and a refused file reads
as nothing running, so Stop could not find the job. These tests feed progress and record
lines just under the stream's line cap, plain, quote-heavy, control-heavy and astral, to
patterns with many named groups, and check the file still reads back. Every state folder
is made under a temporary folder (see ``_dk_state``), never under the real home.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_seams  # noqa: E402, F401 - puts the kit and its siblings on sys.path
from _dk_state import StateCase  # noqa: E402 - a temporary home and state folder
import dk_actions  # noqa: E402 - on sys.path once _dk_state is imported
import dk_manifest_fields  # noqa: E402 - on sys.path once _dk_state is imported
import dk_running  # noqa: E402 - on sys.path once _dk_state is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported
import dk_stream  # noqa: E402 - on sys.path once _dk_state is imported
import dk_view_spec  # noqa: E402 - on sys.path once _dk_state is imported

_JOB_ID = "00000000000000000042-0123abcd"
_ITEM = "/items/Album"
#: Enough groups that the values alone, uncapped, dwarf the reader's cap.
_GROUPS = 64
#: A group name long enough that a few of them fill the values budget.
_LONG_NAME = "g" * 200
#: One character of each costly kind: plain, a quote (2 bytes escaped), a control
#: character (6 bytes), and an astral one (12 bytes, as a surrogate pair).
_ASCII = "a"
_QUOTE = '"'
_CONTROL = "\x01"
_ASTRAL = "\N{GRINNING FACE}"
_KINDS = (_ASCII, _QUOTE, _CONTROL, _ASTRAL)
#: The largest path macOS accepts, in bytes; the item's allowance counts characters.
_PATH_MAX = 1024


def _line_of(char: str) -> str:
    """A line of *char* repeated to just under the stream's line cap, in UTF-8 bytes."""
    return char * ((dk_stream.MAX_LINE_BYTES - 1) // len(char.encode("utf-8")))


def _whole_line_spec(names: list[str]) -> dk_actions.ProgressSpec:
    """A progress rule whose every group in *names* captures the whole line."""
    looks = "".join(f"(?=(?P<{name}>.*))" for name in names)
    return dk_actions.ProgressSpec(
        re.compile(f"^{looks}"), f"{{{names[0]}}} {{{names[1]}}}"
    )


def _always(
    reading: dk_actions.ProgressReading,
) -> Callable[[str], dk_actions.ProgressReading]:
    """A render that reads every line as *reading*."""
    return lambda _line: reading


def _encoded_size(running: dk_running.Running) -> int:
    """The bytes ``write`` would put on disk for *running*, unbounded."""
    return len(json.dumps(running.__dict__, ensure_ascii=True))


class BoundsCase(StateCase):
    """A state folder made private, and a RunWatch over one job."""

    def setUp(self) -> None:
        super().setUp()
        dk_spool.make_private_dir(self.state)

    def started_watch(
        self, render: Callable[[str], Any] | None, record_spec: Any = None
    ) -> dk_running.RunWatch:
        """A RunWatch over a fresh job with its tool started."""
        job = dk_spool.Job(_JOB_ID, Path(_ITEM), self.state / "j", "sync")
        watch = dk_running.RunWatch(
            self.state, job, "2026-01-01T00:00:00Z", render, lambda _: None, record_spec
        )
        watch.on_start(4242)
        return watch

    def assert_stop_finds_the_job(self) -> dk_running.Running:
        """running.json is under the cap and reads back naming the job."""
        size = (self.state / dk_running.RUNNING_NAME).stat().st_size
        self.assertLessEqual(size, dk_running.MAX_RUNNING_BYTES)
        running = dk_running.read(self.state)
        assert running is not None
        self.assertEqual(running.job_id, _JOB_ID)
        return running


class LongLineTests(BoundsCase):
    """Progress and record lines at the line cap leave a readable running.json."""

    def feed_progress(self, names: list[str], char: str) -> dk_running.Running:
        """Feed one line of *char* to a whole-line rule over *names*; what reads back."""
        spec = _whole_line_spec(names)
        watch = self.started_watch(lambda line: dk_stream.read_progress(spec, line))
        watch.on_line(_line_of(char))
        return self.assert_stop_finds_the_job()

    def test_each_kind_of_line_with_many_groups_stays_readable(self) -> None:
        names = [f"g{index}" for index in range(_GROUPS)]
        for char in _KINDS:
            with self.subTest(char=repr(char)):
                running = self.feed_progress(names, char)
                assert running.progress is not None
                self.assertTrue(running.progress.endswith(dk_manifest_fields.ELLIPSIS))
                self.assertIsNotNone(running.progress_values)

    def test_long_group_names_stay_readable(self) -> None:
        names = [f"{_LONG_NAME}{index}" for index in range(_GROUPS)]
        for char in _KINDS:
            with self.subTest(char=repr(char)):
                self.feed_progress(names, char)

    def test_a_record_line_at_the_cap_is_ignored_and_stays_readable(self) -> None:
        spec = dk_view_spec.RecordSpec(re.compile(r"^(?P<dir>.+)$"), "run.json")
        watch = self.started_watch(None, spec)
        for char in _KINDS:
            with self.subTest(char=repr(char)):
                watch.on_line(_line_of(char))
                self.assertIsNone(watch.record)
                self.assert_stop_finds_the_job()
        watch.on_line(".r/1")
        self.assertEqual(self.assert_stop_finds_the_job().record, ".r/1/run.json")


class CapTests(BoundsCase):
    """Each line-derived field is cut, or kept out, at its named cap."""

    def test_progress_is_cut_with_an_ellipsis_at_its_cap(self) -> None:
        limit = dk_running.PROGRESS_LIMIT
        for text, expected in (
            ("x" * limit, "x" * limit),
            ("x" * (limit + 1), "x" * (limit - 1) + dk_manifest_fields.ELLIPSIS),
        ):
            reading = dk_actions.ProgressReading(text, {})
            watch = self.started_watch(_always(reading))
            watch.on_line("line")
            self.assertEqual(self.assert_stop_finds_the_job().progress, expected)

    def test_each_value_is_cut_with_an_ellipsis_at_its_cap(self) -> None:
        limit = dk_running.PROGRESS_VALUE_LIMIT
        values = {"done": "1" * limit, "total": "2" * (limit + 1)}
        reading = dk_actions.ProgressReading("busy", values)
        watch = self.started_watch(_always(reading))
        watch.on_line("line")
        kept = self.assert_stop_finds_the_job().progress_values
        self.assertEqual(
            kept,
            {
                "done": "1" * limit,
                "total": "2" * (limit - 1) + dk_manifest_fields.ELLIPSIS,
            },
        )

    def test_values_past_the_budget_are_left_out_and_later_small_ones_kept(
        self,
    ) -> None:
        budget = dk_running.PROGRESS_VALUES_BUDGET
        values = {"done": "4", "huge" * (budget // 4): "x", "total": "11"}
        reading = dk_actions.ProgressReading("busy", values)
        watch = self.started_watch(_always(reading))
        watch.on_line("line")
        kept = self.assert_stop_finds_the_job().progress_values
        self.assertEqual(kept, {"done": "4", "total": "11"})

    def test_values_fill_the_budget_in_pattern_order(self) -> None:
        values = {f"g{index:04d}": _ASTRAL * 8 for index in range(2000)}
        reading = dk_actions.ProgressReading("busy", values)
        watch = self.started_watch(_always(reading))
        watch.on_line("line")
        kept = self.assert_stop_finds_the_job().progress_values
        assert kept is not None
        encoded = len(json.dumps(kept, ensure_ascii=True))
        self.assertLessEqual(encoded, dk_running.PROGRESS_VALUES_BUDGET)
        self.assertEqual(list(kept), list(values)[: len(kept)])
        # One more entry would not have fit.
        entry = len(json.dumps({"g0000": _ASTRAL * 8})) - len("{}")
        self.assertGreater(
            encoded + len(", ") + entry, dk_running.PROGRESS_VALUES_BUDGET
        )

    def test_a_record_path_at_its_cap_is_kept(self) -> None:
        spec = dk_view_spec.RecordSpec(re.compile(r"^(?P<dir>.+)$"), "f")
        watch = self.started_watch(None, spec)
        folder = "r" * (dk_running.RECORD_LIMIT - len("/f"))
        watch.on_line(folder + "x")
        self.assertIsNone(watch.record)
        watch.on_line(folder)
        self.assertEqual(self.assert_stop_finds_the_job().record, f"{folder}/f")


class WorstCaseTests(BoundsCase):
    """The caps leave room under the reader's cap for the rest of the file."""

    def test_every_line_field_at_its_worst_still_fits_beside_a_long_item(
        self,
    ) -> None:
        worst = _ASTRAL
        values = {f"g{index:04d}": worst for index in range(4000)}
        reading = dk_actions.ProgressReading(worst * 100_000, values)
        spec = dk_view_spec.RecordSpec(re.compile(r"^(?P<dir>.+)$"), "f")
        job = dk_spool.Job(
            _JOB_ID, Path("/" + worst * _PATH_MAX), self.state / "j", "s"
        )
        watch = dk_running.RunWatch(
            self.state, job, "2026-01-01T00:00:00Z", _always(reading), print, spec
        )
        watch.on_start(4242)
        watch.on_line(worst * (dk_running.RECORD_LIMIT - len("/f")))
        running = self.assert_stop_finds_the_job()
        # Nothing was dropped to fit: the caps alone did it.
        self.assertIsNotNone(running.progress)
        self.assertIsNotNone(running.progress_values)
        self.assertIsNotNone(running.record)


class WriteFallbackTests(BoundsCase):
    """write drops what it must to stay readable, and refuses what it cannot fix."""

    def big_running(self, **changes: Any) -> dk_running.Running:
        """A Running whose progress alone passes the reader's cap."""
        fields: dict[str, Any] = {
            "job_id": _JOB_ID,
            "action": "run",
            "item": _ITEM,
            "started": "2026-01-01T00:00:00Z",
            "pgid": 4242,
            "drainer_pid": 4141,
            "progress": _ASTRAL * dk_running.MAX_RUNNING_BYTES,
            "record": ".r/1/run.json",
            "progress_values": {"done": "4"},
        }
        fields.update(changes)
        return dk_running.Running(**fields)

    def test_an_oversized_progress_is_dropped_and_the_record_kept(self) -> None:
        dk_running.write(self.state, self.big_running())
        running = self.assert_stop_finds_the_job()
        self.assertIsNone(running.progress)
        self.assertIsNone(running.progress_values)
        self.assertEqual(running.record, ".r/1/run.json")

    def test_an_oversized_record_is_dropped_too(self) -> None:
        record = _ASTRAL * dk_running.MAX_RUNNING_BYTES
        dk_running.write(self.state, self.big_running(record=record))
        running = self.assert_stop_finds_the_job()
        self.assertIsNone(running.progress)
        self.assertIsNone(running.record)

    def test_an_item_too_long_to_fit_raises_and_writes_nothing(self) -> None:
        item = "/" + _ASTRAL * dk_running.MAX_RUNNING_BYTES
        with self.assertRaises(ValueError):
            dk_running.write(self.state, self.big_running(item=item))
        self.assertFalse((self.state / dk_running.RUNNING_NAME).exists())
        self.assertGreater(
            _encoded_size(self.big_running(item=item)), dk_running.MAX_RUNNING_BYTES
        )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
