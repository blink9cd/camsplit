"""dk_history: the cleared-newest line forget leaves when it removes an item's newest run.

An item's actions (an undo, say) act on its newest saved run, not on a row, so once
`forget` has removed that run the item's older rows must offer nothing until the item is
run again. `forget` records that in the history itself, as a line that is not
a record; a later record of the item supersedes it, and every reader tolerates it.

Every history file is made under a temporary state folder (see ``_dk_state``), never
under the real home.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dk_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
from _dk_state import StateCase  # noqa: E402 - puts src/ and atomic_write on sys.path
import dk_history  # noqa: E402 - on sys.path once _dk_state is imported

#: Two invented items.
_LANTERNS = "/items/Paper Lanterns"
_HARBOR = "/items/Quiet Harbor"


def record(number: int, item: str) -> dk_history.Record:
    """An invented finished run of *item*, numbered *number*."""
    return dk_history.Record(
        job_id=f"{number:020d}-0123abcd",
        item=item,
        exit_code=0,
        summary="done",
        started="2026-01-01T00:00:00+00:00",
        ended="2026-01-01T00:01:00+00:00",
    )


def line(text: str) -> bytes:
    """*text* as one history line, newline included."""
    return (text + "\n").encode("ascii")


class ClearedNewestTests(StateCase):
    """forget leaves a cleared line when it removes an item's newest run, and only then."""

    def setUp(self) -> None:
        super().setUp()
        # Paper Lanterns ran twice (1, then 3); Quiet Harbor once (2).
        for each in (record(1, _LANTERNS), record(2, _HARBOR), record(3, _LANTERNS)):
            dk_history.append(self.state, each)

    def history_bytes(self) -> bytes:
        """The history file's bytes."""
        return (self.state / dk_history.HISTORY_NAME).read_bytes()

    def forget(self, *numbers: int) -> int:
        """Forget the runs numbered *numbers*; the count removed."""
        return dk_history.forget(self.state, {f"{n:020d}-0123abcd" for n in numbers})

    def test_removing_an_items_newest_run_marks_the_item_cleared(self) -> None:
        self.assertEqual(self.forget(3), 1)
        view = dk_history.read_history(self.state, 10)
        self.assertEqual(view.records, [record(1, _LANTERNS), record(2, _HARBOR)])
        self.assertEqual(view.cleared, (_LANTERNS,))
        # The cleared line is no record, yet it is not counted as a line skipped.
        self.assertEqual(view.skipped, 0)
        self.assertTrue(
            self.history_bytes().endswith(line(dk_history.format_cleared(_LANTERNS)))
        )

    def test_a_new_run_of_the_item_supersedes_it(self) -> None:
        self.forget(3)
        dk_history.append(self.state, record(4, _LANTERNS))
        self.assertEqual(dk_history.read_history(self.state, 10).cleared, ())

    def test_removing_an_older_run_marks_nothing(self) -> None:
        self.forget(1)
        self.assertEqual(dk_history.read_history(self.state, 10).cleared, ())
        self.assertNotIn(b"cleared", self.history_bytes())

    def test_removing_every_run_of_an_item_marks_nothing(self) -> None:
        # No row of the item is left to offer anything.
        self.forget(1, 3)
        self.assertEqual(dk_history.read_history(self.state, 10).cleared, ())
        self.assertNotIn(b"cleared", self.history_bytes())

    def test_several_items_are_marked_in_order(self) -> None:
        dk_history.append(self.state, record(4, _HARBOR))
        self.forget(3, 4)
        self.assertEqual(
            dk_history.read_history(self.state, 10).cleared, (_LANTERNS, _HARBOR)
        )

    def test_a_later_forget_drops_the_lines_that_no_longer_hold(self) -> None:
        # Marked, superseded by run 4, then a forget of Quiet Harbor's only run: the
        # rewrite keeps no stale cleared line for Paper Lanterns.
        self.forget(3)
        dk_history.append(self.state, record(4, _LANTERNS))
        self.forget(2)
        self.assertNotIn(b"cleared", self.history_bytes())
        self.assertEqual(
            dk_history.recent(self.state, 10),
            [record(1, _LANTERNS), record(4, _LANTERNS)],
        )

    def test_a_live_line_is_kept_once_through_a_later_forget(self) -> None:
        self.forget(3)
        dk_history.append(self.state, record(5, _HARBOR))
        self.forget(2)
        self.assertEqual(self.history_bytes().count(b"cleared"), 1)
        self.assertEqual(dk_history.read_history(self.state, 10).cleared, (_LANTERNS,))

    def test_the_line_goes_before_a_torn_last_line(self) -> None:
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b'{"job_id": "0')
        self.forget(3)
        self.assertTrue(
            self.history_bytes().endswith(
                line(dk_history.format_cleared(_LANTERNS)) + b'{"job_id": "0'
            )
        )
        view = dk_history.read_history(self.state, 10)
        self.assertEqual((view.cleared, view.skipped), ((_LANTERNS,), 1))

    def test_a_cleared_line_left_last_is_written_afresh_with_its_newline(self) -> None:
        # A cleared line with no newline after it (a hand edit) is no torn line to keep:
        # it is written again among the others, and the file ends with a newline.
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(
            line(dk_history.format_record(record(1, _HARBOR)))
            + line(dk_history.format_record(record(2, _LANTERNS)))
            + line(dk_history.format_record(record(3, _LANTERNS)))
            + dk_history.format_cleared(_HARBOR).encode("ascii")
        )
        self.forget(3)
        self.assertEqual(
            self.history_bytes(),
            line(dk_history.format_record(record(1, _HARBOR)))
            + line(dk_history.format_record(record(2, _LANTERNS)))
            + line(dk_history.format_cleared(_HARBOR))
            + line(dk_history.format_cleared(_LANTERNS)),
        )

    def test_a_record_left_last_without_a_newline_is_no_torn_line(self) -> None:
        # Two runs of one item, the file ending with no newline (a hand edit): the last
        # record goes into the body, so the cleared line follows the older run and holds.
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(
            line(dk_history.format_record(record(1, _HARBOR)))
            + dk_history.format_record(record(2, _HARBOR)).encode("ascii")
        )
        self.assertEqual(self.forget(2), 1)
        self.assertEqual(
            self.history_bytes(),
            line(dk_history.format_record(record(1, _HARBOR)))
            + line(dk_history.format_cleared(_HARBOR)),
        )
        self.assertEqual(dk_history.read_history(self.state, 10).cleared, (_HARBOR,))

    def test_a_record_kept_last_without_a_newline_gains_one(self) -> None:
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(
            line(dk_history.format_record(record(1, _HARBOR)))
            + dk_history.format_record(record(2, _LANTERNS)).encode("ascii")
        )
        self.assertEqual(self.forget(1), 1)
        self.assertEqual(
            self.history_bytes(), line(dk_history.format_record(record(2, _LANTERNS)))
        )

    def test_forgetting_a_lone_record_with_no_newline_empties_the_file(self) -> None:
        path = self.state / dk_history.HISTORY_NAME
        path.write_bytes(dk_history.format_record(record(7, _HARBOR)).encode("ascii"))
        self.assertEqual(self.forget(7), 1)
        self.assertEqual(self.history_bytes(), b"")
        self.assertEqual(dk_history.read_history(self.state, 10).records, [])

    def test_it_counts_outside_the_limit(self) -> None:
        self.forget(3)
        for number in (4, 5):
            dk_history.append(self.state, record(number, _HARBOR))
        view = dk_history.read_history(self.state, 1)
        self.assertEqual(view.records, [record(5, _HARBOR)])
        self.assertEqual(view.cleared, (_LANTERNS,))


class TotalTests(StateCase):
    """read_history counts every record the file holds, past the limit too."""

    def test_the_total_counts_every_record(self) -> None:
        for number in (1, 2, 3):
            dk_history.append(self.state, record(number, _HARBOR))
        path = self.state / dk_history.HISTORY_NAME
        with path.open("ab") as handle:
            handle.write(b"junk\n")
        view = dk_history.read_history(self.state, 1)
        self.assertEqual((len(view.records), view.total, view.skipped), (1, 3, 1))

    def test_no_history_counts_none(self) -> None:
        self.assertEqual(dk_history.read_history(self.state, 5).total, 0)


#: Cleared lines naming any short item, the empty one (refused) included.
_CLEARED_LINES = st.text(max_size=30).map(
    lambda item: json.dumps({dk_history.CLEARED_KEY: item})
)


class ParseClearedTests(unittest.TestCase):
    """parse_cleared reads its own line and nothing else."""

    def test_its_own_line_round_trips(self) -> None:
        text = dk_history.format_cleared(_LANTERNS)
        self.assertEqual(dk_history.parse_cleared(text), _LANTERNS)

    def test_anything_else_is_none(self) -> None:
        good = {dk_history.CLEARED_KEY: _LANTERNS}
        cases: dict[str, object] = {
            "not JSON": "{",
            "not an object": [],
            "a record": dataclasses.asdict(record(1, _LANTERNS)),
            "extra key": {**good, "x": 1},
            "not a string": {dk_history.CLEARED_KEY: 1},
            "empty": {dk_history.CLEARED_KEY: ""},
        }
        for label, value in cases.items():
            text = value if isinstance(value, str) else json.dumps(value)
            with self.subTest(case=label):
                self.assertIsNone(dk_history.parse_cleared(text))

    def test_deep_nesting_is_none(self) -> None:
        self.assertIsNone(dk_history.parse_cleared("[" * 100000))

    @given(st.one_of(st.text(max_size=200), _CLEARED_LINES))
    def test_fuzz_parse_cleared(self, text: str) -> None:
        parsed = dk_history.parse_cleared(text)
        if parsed is not None:
            again = dk_history.parse_cleared(dk_history.format_cleared(parsed))
            self.assertEqual(again, parsed)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest
    unittest.main()
