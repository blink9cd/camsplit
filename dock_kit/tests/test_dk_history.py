"""dk_history: the run history, one JSON line per finished item.

Every history file is made under a temporary state folder (see ``_dk_state``), never
under the real home.
"""

from __future__ import annotations

import dataclasses
import json
import stat
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_state import StateCase  # noqa: E402 - puts src/ and atomic_write on sys.path
import dk_history  # noqa: E402 - on sys.path once _dk_state is imported
import dk_spool  # noqa: E402 - on sys.path once _dk_state is imported
import run_lock  # noqa: E402 - on sys.path once _dk_state is imported

#: How long a waiting append is given to show it has not written past a held lock.
_BLOCKED_WINDOW_SECONDS = 0.3
#: How long a released append is given to finish.
_FINISH_SECONDS = 10.0


def record(number: int, **changes: object) -> dk_history.Record:
    """An invented record numbered *number*, with *changes* applied."""
    base = dk_history.Record(
        job_id=f"{number:020d}-0123abcd",
        item=f"/items/album {number}",
        exit_code=0,
        summary=f"{number} written, 0 need a look",
        started="2026-01-01T00:00:00+00:00",
        ended="2026-01-01T00:01:00+00:00",
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


class AppendRecentTests(StateCase):
    """Records appended come back from recent, oldest first, the last `limit` of them."""

    def test_round_trip(self) -> None:
        records = [record(1), record(2, exit_code=3, summary="failed (exit 3)")]
        for each in records:
            dk_history.append(self.state, each)
        self.assertEqual(dk_history.recent(self.state, 10), records)

    def test_limit_keeps_the_newest(self) -> None:
        for number in range(1, 8):
            dk_history.append(self.state, record(number))
        self.assertEqual(
            dk_history.recent(self.state, 3), [record(5), record(6), record(7)]
        )
        self.assertEqual(dk_history.recent(self.state, 0), [])

    def test_a_negative_limit_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            dk_history.recent(self.state, -1)

    def test_no_history_yet(self) -> None:
        view = dk_history.read_history(self.state, 5)
        self.assertEqual(view, dk_history.HistoryView(records=[], skipped=0))

    def test_one_line_per_record_and_private(self) -> None:
        dk_history.append(self.state, record(1, item="/a\nb"))
        path = self.state / dk_history.HISTORY_NAME
        lines = path.read_bytes().split(b"\n")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1], b"")
        self.assertEqual(json.loads(lines[0])["item"], "/a\nb")
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)

    def test_an_existing_loose_history_is_made_private(self) -> None:
        self.state.mkdir()
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(b"")
        path.chmod(0o644)
        dk_history.append(self.state, record(1))
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_a_short_write_raises(self) -> None:
        with (
            mock.patch.object(dk_history.os, "write", return_value=1),
            self.assertRaises(OSError),
        ):
            dk_history.append(self.state, record(1))


class ForgetTests(StateCase):
    """forget removes the named records and keeps every other line as it was."""

    def history_bytes(self) -> bytes:
        """The history file's bytes."""
        return (self.state / dk_history.HISTORY_NAME).read_bytes()

    def test_forget_removes_only_the_named_jobs(self) -> None:
        for number in (1, 2, 3):
            dk_history.append(self.state, record(number))
        removed = dk_history.forget(self.state, {record(2).job_id})
        self.assertEqual(removed, 1)
        self.assertEqual(
            [each.job_id for each in dk_history.recent(self.state, 10)],
            [record(1).job_id, record(3).job_id],
        )

    def test_forget_removes_several(self) -> None:
        for number in (1, 2, 3):
            dk_history.append(self.state, record(number))
        removed = dk_history.forget(self.state, [record(1).job_id, record(3).job_id])
        self.assertEqual(removed, 2)
        self.assertEqual(dk_history.recent(self.state, 10), [record(2)])

    def test_forget_keeps_lines_that_are_not_records(self) -> None:
        # A torn or foreign line stays: forget removes only what it was named.
        dk_history.append(self.state, record(1))
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b"{not json\n\xff\xfe\n")
        dk_history.append(self.state, record(2))
        with path.open("ab") as handle:
            handle.write(b'{"job_id": "0')
        dk_history.forget(self.state, {record(1).job_id})
        expected = (
            b"{not json\n\xff\xfe\n"
            + (dk_history.format_record(record(2)) + "\n").encode("ascii")
            + b'{"job_id": "0'
        )
        self.assertEqual(self.history_bytes(), expected)

    def test_an_unknown_id_removes_nothing(self) -> None:
        dk_history.append(self.state, record(1))
        before = self.history_bytes()
        self.assertEqual(dk_history.forget(self.state, {record(9).job_id}), 0)
        self.assertEqual(self.history_bytes(), before)

    def test_no_history_makes_nothing(self) -> None:
        self.assertEqual(dk_history.forget(self.state, {record(1).job_id}), 0)
        self.assertFalse(self.state.exists())

    def test_forget_keeps_the_private_mode(self) -> None:
        for number in (1, 2):
            dk_history.append(self.state, record(number))
        dk_history.forget(self.state, {record(1).job_id})
        path = self.state / dk_history.HISTORY_NAME
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_an_append_waits_for_forget_and_is_kept(self) -> None:
        # Hold history.lock as forget does; an append from another thread (its own
        # open file, so flock refuses it as it would another process) blocks until it
        # is released, then lands after the rewrite.
        dk_history.append(self.state, record(1))
        lock = run_lock.acquire(dk_history.history_lock_path(self.state), private=True)
        assert lock is not None
        writer = threading.Thread(
            target=dk_history.append, args=(self.state, record(2))
        )
        writer.start()
        writer.join(_BLOCKED_WINDOW_SECONDS)
        self.assertTrue(writer.is_alive())
        self.assertEqual(dk_history.recent(self.state, 10), [record(1)])
        lock.release()
        writer.join(_FINISH_SECONDS)
        self.assertFalse(writer.is_alive())
        self.assertEqual(dk_history.recent(self.state, 10), [record(1), record(2)])

    def test_a_lock_never_released_is_an_error(self) -> None:
        dk_history.append(self.state, record(1))
        lock = run_lock.acquire(dk_history.history_lock_path(self.state), private=True)
        assert lock is not None
        self.addCleanup(lock.release)
        with (
            mock.patch.object(dk_history, "LOCK_WAIT_SECONDS", 0.05),
            self.assertRaises(OSError),
        ):
            dk_history.forget(self.state, {record(1).job_id})
        self.assertEqual(dk_history.recent(self.state, 10), [record(1)])


class CorruptHistoryTests(StateCase):
    """A malformed line is skipped and counted, never fatal."""

    def test_a_corrupt_line_is_skipped_and_counted(self) -> None:
        dk_history.append(self.state, record(1))
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b"{not json\n\xff\xfe\n\n")
        dk_history.append(self.state, record(2))
        view = dk_history.read_history(self.state, 10)
        self.assertEqual(view.records, [record(1), record(2)])
        # The blank line is not a record either.
        self.assertEqual(view.skipped, 3)
        self.assertEqual(dk_history.recent(self.state, 10), [record(1), record(2)])

    def test_a_line_whose_job_id_breaks_the_rule_is_skipped(self) -> None:
        # Listed, its id would reach `forget`, which refuses the whole batch.
        self.state.mkdir()
        bad = dk_history.format_record(record(1, job_id="j1"))
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(bad.encode("ascii") + b"\n")
        dk_history.append(self.state, record(2))
        view = dk_history.read_history(self.state, 10)
        self.assertEqual((view.records, view.skipped), ([record(2)], 1))
        self.assertEqual(dk_history.forget(self.state, [record(2).job_id]), 1)
        self.assertEqual(path.read_bytes(), bad.encode("ascii") + b"\n")

    def test_a_torn_last_line_is_skipped(self) -> None:
        dk_history.append(self.state, record(1))
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b'{"job_id": "0')
        view = dk_history.read_history(self.state, 10)
        self.assertEqual(
            view, dk_history.HistoryView(records=[record(1)], skipped=1, total=1)
        )

    def test_an_append_after_a_torn_last_line_starts_its_own_line(self) -> None:
        # The torn line stays skipped, and the new record is not glued onto it.
        dk_history.append(self.state, record(1))
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b'{"job_id": "0')
        dk_history.append(self.state, record(2))
        view = dk_history.read_history(self.state, 10)
        self.assertEqual((view.records, view.skipped), ([record(1), record(2)], 1))

    def test_an_append_after_a_record_with_no_newline_keeps_both(self) -> None:
        self.state.mkdir()
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(dk_history.format_record(record(1)).encode("ascii"))
        dk_history.append(self.state, record(2))
        self.assertEqual(dk_history.recent(self.state, 10), [record(1), record(2)])
        self.assertTrue(path.read_bytes().endswith(b"\n"))

    def test_a_skipped_line_counts_even_outside_the_limit(self) -> None:
        self.state.mkdir()
        (self.state / dk_history.HISTORY_NAME).write_bytes(b"junk\n")
        dk_history.append(self.state, record(1))
        view = dk_history.read_history(self.state, 1)
        self.assertEqual(
            view, dk_history.HistoryView(records=[record(1)], skipped=1, total=1)
        )


class ParseRecordTests(unittest.TestCase):
    """parse_record accepts a Record's shape, its later fields optional, and no other."""

    def test_refusals(self) -> None:
        good = dataclasses.asdict(record(1))
        cases: dict[str, object] = {
            "not JSON": "{",
            "not an object": [],
            "missing key": {k: v for k, v in good.items() if k != "summary"},
            "extra key": {**good, "x": 1},
            "bool exit": {**good, "exit_code": True},
            "string exit": {**good, "exit_code": "0"},
            "int item": {**good, "item": 1},
        }
        for label, value in cases.items():
            line = value if isinstance(value, str) else json.dumps(value)
            with self.subTest(case=label), self.assertRaises(dk_history.HistoryError):
                dk_history.parse_record(line)

    def test_deep_nesting_is_refused(self) -> None:
        with self.assertRaises(dk_history.HistoryError):
            dk_history.parse_record("[" * 100000)


def _fields(job_ids: st.SearchStrategy[str]) -> st.SearchStrategy[dict[str, object]]:
    """A record's fields as a dictionary, its job id drawn from *job_ids*."""
    return st.fixed_dictionaries(
        {
            "job_id": job_ids,
            "item": st.text(max_size=30),
            "exit_code": st.integers(),
            "summary": st.text(max_size=30),
            "started": st.text(max_size=30),
            "ended": st.text(max_size=30),
        },
        optional={
            "action": st.text(max_size=30),
            "values": st.dictionaries(st.text(max_size=10), st.text(max_size=10)),
            # Only kept paths, so the round trip holds; dropped ones are RecordPathTests'.
            "record": st.one_of(
                st.none(), st.sampled_from(("m.json", ".t/r 1/m.json"))
            ),
        },
    )


#: Fields a record holds: a job id the spool's rule takes, so the round trip holds.
_FIELDS = _fields(st.from_regex(dk_spool.JOB_ID_PATTERN))
#: Fields with any job id at all, for the parser to refuse or take.
_ANY_FIELDS = _fields(
    st.one_of(st.text(max_size=30), st.from_regex(dk_spool.JOB_ID_PATTERN))
)


class ParseRecordFuzzTests(unittest.TestCase):
    """parse_record never raises anything but HistoryError, and round-trips a Record."""

    @given(st.one_of(st.text(max_size=200), _ANY_FIELDS.map(json.dumps)))
    def test_fuzz_parse_record(self, line: str) -> None:
        try:
            parsed = dk_history.parse_record(line)
        except dk_history.HistoryError:
            return
        self.assertIsInstance(parsed.exit_code, int)

    @given(_FIELDS)
    def test_a_record_round_trips_through_its_line(
        self, fields: dict[str, object]
    ) -> None:
        each = dk_history.Record(**fields)  # type: ignore[arg-type]
        self.assertEqual(dk_history.parse_record(dk_history.format_record(each)), each)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
