"""dk_history: a record's action, its summary values, and its run record.

A line written before these fields existed reads with their defaults; a `record` path
that could leave the item's folder is dropped and the rest of the record kept. Every
history file is made under a temporary state folder (see ``_dk_state``), never under the
real home.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_state import StateCase  # noqa: E402 - puts src/ and atomic_write on sys.path
import dk_actions  # noqa: E402 - on sys.path once _dk_state is imported
import dk_history  # noqa: E402 - on sys.path once _dk_state is imported
import dk_running  # noqa: E402 - on sys.path once _dk_state is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported

#: A history line exactly as the first version of the kit wrote it.
PHASE_ONE_LINE = json.dumps(
    {
        "job_id": "00000000000000000001-0123abcd",
        "item": "/items/album",
        "exit_code": 0,
        "summary": "3 got lyrics, 1 need a look",
        "started": "2026-01-01T00:00:00Z",
        "ended": "2026-01-01T00:01:00Z",
    }
)


def line_with(**changes: object) -> str:
    """The Phase 1 line with *changes* added or replaced."""
    return json.dumps({**json.loads(PHASE_ONE_LINE), **changes})


class DefaultsTests(unittest.TestCase):
    """A line without the new keys reads with their defaults."""

    def test_a_phase_one_line_reads(self) -> None:
        record = dk_history.parse_record(PHASE_ONE_LINE)
        self.assertEqual(record.action, dk_actions.RUN)
        self.assertEqual(record.values, {})
        self.assertIsNone(record.record)

    def test_the_fields_default_when_built(self) -> None:
        built = dk_history.Record("j", "/i", 0, "s", "a", "b")
        self.assertEqual((built.action, built.values, built.record), ("run", {}, None))


class NewFieldsTests(StateCase):
    """The new fields round trip through the history file."""

    def test_a_full_record_round_trips(self) -> None:
        record = dataclasses.replace(
            dk_history.parse_record(PHASE_ONE_LINE),
            action="sync",
            values={"got": "3", "look": "1"},
            record=".tool/20260101/manifest.json",
        )
        dk_history.append(self.state, record)
        self.assertEqual(dk_history.recent(self.state, 5), [record])

    def test_a_null_record_reads_as_none(self) -> None:
        self.assertIsNone(dk_history.parse_record(line_with(record=None)).record)

    def test_badly_typed_fields_are_not_records(self) -> None:
        cases: dict[str, dict[str, object]] = {
            "int action": {"action": 3},
            "null action": {"action": None},
            "list values": {"values": ["a"]},
            "int value": {"values": {"a": 1}},
            "null value": {"values": {"a": None}},
            "unknown key": {"action": "run", "x": 1},
        }
        for label, changes in cases.items():
            with self.subTest(case=label), self.assertRaises(dk_history.HistoryError):
                dk_history.parse_record(line_with(**changes))

    def test_a_job_id_breaking_the_spools_rule_is_not_a_record(self) -> None:
        # `forget` refuses every id when one is malformed, so a record holding one would
        # make Clear Checked and the age-out fail for good.
        for job_id in (
            "",
            "j1",
            "../escape",
            "00000000000000000001-0123ABCD",
            "00000000000000000001-0123abcd\n",
            "١" * 20 + "-0123abcd",
        ):
            with (
                self.subTest(job_id=job_id),
                self.assertRaises(dk_history.HistoryError),
            ):
                dk_history.parse_record(line_with(job_id=job_id))


class RecordPathTests(unittest.TestCase):
    """Only a relative record path inside the item's folder is kept."""

    def test_a_relative_path_is_kept(self) -> None:
        # On POSIX a backslash is part of a name, so "..\\x" is one name inside the item.
        for path in ("manifest.json", ".tool/run 1/manifest.json", "./a/b", "..\\x"):
            with self.subTest(path=path):
                parsed = dk_history.parse_record(line_with(record=path))
                self.assertEqual(parsed.record, path)

    def test_an_escaping_path_is_dropped_and_the_record_kept(self) -> None:
        for path in (
            "../x",
            "/x",
            "a/../../x",
            "..",
            "a/..",
            "//x",
            "a//b",
            "a/",
            "",
            "a\x00b",
            3,
        ):
            with self.subTest(path=path):
                parsed = dk_history.parse_record(line_with(record=path, action="undo"))
                self.assertIsNone(parsed.record)
                self.assertEqual(parsed.action, "undo")
                self.assertEqual(parsed.summary, "3 got lyrics, 1 need a look")


class RecordBaseTests(StateCase):
    """`record_base`: written only when set, and kept only as an absolute path."""

    def based(self, base: object, record: object = "run-1/m.json") -> dk_history.Record:
        """The Phase 1 line with *record* and *base*, parsed."""
        return dk_history.parse_record(line_with(record=record, record_base=base))

    def test_a_record_without_a_base_writes_no_key(self) -> None:
        record = dk_history.parse_record(PHASE_ONE_LINE)
        self.assertIsNone(record.record_base)
        self.assertNotIn("record_base", json.loads(dk_history.format_record(record)))

    def test_a_base_round_trips(self) -> None:
        record = dataclasses.replace(
            dk_history.parse_record(PHASE_ONE_LINE),
            record="run-1/m.json",
            record_base="/work/folder",
        )
        self.assertEqual(
            json.loads(dk_history.format_record(record))["record_base"], "/work/folder"
        )
        dk_history.append(self.state, record)
        self.assertEqual(dk_history.recent(self.state, 5), [record])

    def test_a_null_base_reads_as_none_and_keeps_the_record(self) -> None:
        parsed = self.based(None)
        self.assertEqual((parsed.record, parsed.record_base), ("run-1/m.json", None))

    def test_a_base_that_is_no_absolute_path_is_dropped_with_the_record(self) -> None:
        for base in ("relative", "", "/", "///", "/a\x00b", 3, ["/x"], True):
            with self.subTest(base=base):
                parsed = self.based(base)
                self.assertEqual((parsed.record, parsed.record_base), (None, None))
                self.assertEqual(parsed.summary, "3 got lyrics, 1 need a look")

    def test_a_base_without_a_record_is_dropped(self) -> None:
        parsed = self.based("/work/folder", record=None)
        self.assertEqual((parsed.record, parsed.record_base), (None, None))

    def test_the_checked_base_rule(self) -> None:
        self.assertEqual(dk_history.checked_record_base("/w"), "/w")
        for value in (None, "w", "", "/", "///", "/a\x00", 1):
            with self.subTest(value=value):
                self.assertIsNone(dk_history.checked_record_base(value))


class RunningBaseTests(StateCase):
    """running.json keeps a base by the history's rule."""

    def write_running(self, **changes: object) -> None:
        """Write a running file with *changes* on a plain running job."""
        dk_spool.make_private_dir(self.state)
        document = {
            "job_id": "00000000000000000001-0123abcd",
            "action": "run",
            "item": "/items/album",
            "started": "2026-01-01T00:00:00Z",
            "pgid": 4242,
            "drainer_pid": 4141,
            "progress": None,
            **changes,
        }
        (self.state / dk_running.RUNNING_NAME).write_bytes(
            json.dumps(document).encode("ascii")
        )

    def test_a_base_round_trips(self) -> None:
        self.write_running(record="r/m.json", record_base="/work")
        running = dk_running.read(self.state)
        assert running is not None  # narrows
        self.assertEqual((running.record, running.record_base), ("r/m.json", "/work"))

    def test_a_running_file_without_one_reads(self) -> None:
        self.write_running()
        running = dk_running.read(self.state)
        assert running is not None  # narrows
        self.assertIsNone(running.record_base)

    def test_a_base_before_its_record_is_kept(self) -> None:
        # The base is known when the run starts; the record comes from a later line.
        self.write_running(record_base="/work")
        running = dk_running.read(self.state)
        assert running is not None  # narrows
        self.assertEqual((running.record, running.record_base), (None, "/work"))

    def test_the_key_is_written_only_when_set(self) -> None:
        # A kit from before the base refuses a running.json holding a key it lacks.
        dk_spool.make_private_dir(self.state)
        running = dk_running.Running("j", "run", "/i", "t", 4242, 4141, None)
        path = self.state / dk_running.RUNNING_NAME
        dk_running.write(self.state, running)
        self.assertNotIn("record_base", json.loads(path.read_bytes()))
        dk_running.write(self.state, dataclasses.replace(running, record_base="/w"))
        self.assertEqual(json.loads(path.read_bytes())["record_base"], "/w")

    def test_a_bad_base_is_dropped_with_the_record(self) -> None:
        for base in ("relative", 3):
            with self.subTest(base=base):
                self.write_running(record="r/m.json", record_base=base)
                running = dk_running.read(self.state)
                assert running is not None  # narrows
                self.assertEqual((running.record, running.record_base), (None, None))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
