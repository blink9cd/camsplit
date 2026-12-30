"""Tests for cd_record: rows from categorize.json, the counts, and the per-tape record."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dock_case  # noqa: E402, F401 - in tests/; puts the dock and camsplit on sys.path
from dock_case import entry  # noqa: E402 - same

import _categorize_run  # noqa: E402 - camsplit's tests/, on sys.path through dock_case
import cd_record  # noqa: E402 - on sys.path through dock_case


def _record(tape: object = "/tapes/a.mp4", **changes: object) -> cd_record.DockRecord:
    """A record of one dated clip, with *changes* applied."""
    record: dict[str, object] = {
        "schema": 1,
        "tape": tape,
        "split_run": "a/run-01",
        "categorize_run": "categorized/run-01",
        "clips": [
            {"name": "a.mp4", "outcome": "dated", "date": "1997-06-14", "why": ""}
        ],
    }
    # Cast, not built field by field: some tests change a field to a malformed value.
    return cast(cd_record.DockRecord, record | changes)


class RealCategorizeRecordTest(_categorize_run.OrchestratorCase):
    """Rows read from a categorize.json that categorize itself wrote."""

    def test_the_dated_and_undated_clips_of_a_real_run(self) -> None:
        doc = self.record(self.run_on())
        self.assertEqual(
            cd_record.clip_rows(doc),
            [
                {
                    "name": "family_clip01.mp4",
                    "outcome": "dated",
                    "date": "1997-06-14 15:41",
                    "why": "",
                },
                {
                    "name": "family_clip02.mp4",
                    "outcome": "undated",
                    "date": "",
                    "why": "no-stamp",
                },
            ],
        )


class ClipRowsTest(unittest.TestCase):
    """Each entry's outcome, date, and reason."""

    def row(self, item: dict[str, object] | None = None) -> cd_record.ClipRow:
        """The one row of a document holding *item*, by default a dated entry."""
        [row] = cd_record.clip_rows({"clips": [item or entry("a.mp4")]})
        return row

    def test_a_trusted_date_is_dated_with_its_day_and_time(self) -> None:
        self.assertEqual(
            self.row(),
            {
                "name": "a.mp4",
                "outcome": "dated",
                "date": "1997-06-14 15:41",
                "why": "",
            },
        )

    def test_a_dated_clip_without_a_time_gives_its_day(self) -> None:
        self.assertEqual(self.row(entry("a.mp4", time=None))["date"], "1997-06-14")

    def test_a_dated_clip_without_a_day_has_no_date(self) -> None:
        self.assertEqual(self.row(entry("a.mp4", day=None))["date"], "")

    def test_a_dated_clip_without_a_vote_has_no_date(self) -> None:
        doc = {"clips": [{**entry("a.mp4"), "vote": None}]}
        self.assertEqual(cd_record.clip_rows(doc)[0]["date"], "")

    def test_flags_make_a_clip_undated_and_are_its_reason(self) -> None:
        row = self.row(entry("a.mp4", flags=["low-confidence", "implausible"]))
        self.assertEqual(
            (row["outcome"], row["date"], row["why"]),
            ("undated", "", "low-confidence, implausible"),
        )

    def test_a_copy_outside_by_year_is_undated(self) -> None:
        row = self.row(entry("a.mp4", destination="undated/a.mp4"))
        self.assertEqual((row["outcome"], row["why"]), ("undated", ""))

    def test_a_failed_clip_gives_its_reason(self) -> None:
        row = self.row(entry("a.mp4", ok=False, destination=None, reason="no caption"))
        self.assertEqual(
            (row["outcome"], row["date"], row["why"]), ("failed", "", "no caption")
        )

    def test_a_failed_clip_without_a_reason_has_none(self) -> None:
        self.assertEqual(self.row(entry("a.mp4", ok=False))["why"], "")

    def test_a_malformed_document_is_refused(self) -> None:
        cases: tuple[tuple[dict[str, object], str], ...] = (
            ({"clips": {}}, "categorize.json holds no clips list"),
            ({"clips": [[]]}, "categorize.json holds a clip that is not an object"),
            (
                {"clips": [{**entry("a.mp4"), "flags": "x"}]},
                "categorize.json holds a clip whose flags are not a list",
            ),
        )
        for doc, message in cases:
            with self.subTest(doc=doc), self.assertRaises(ValueError) as caught:
                cd_record.clip_rows(doc)
            self.assertEqual(str(caught.exception), message)


class CountsTest(unittest.TestCase):
    """Clips, dated, and look: every clip not dated needs a look."""

    def test_counts(self) -> None:
        rows = cd_record.clip_rows(
            {
                "clips": [
                    entry("a.mp4"),
                    entry("b.mp4", flags=["no-stamp"]),
                    entry("c.mp4", ok=False),
                ]
            }
        )
        self.assertEqual(cd_record.counts(rows), (3, 1, 2))

    def test_no_clips_count_nothing(self) -> None:
        self.assertEqual(cd_record.counts([]), (0, 0, 0))


class RecordFileTest(unittest.TestCase):
    """The record's folder, its atomic write, and finding the latest one."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        self.tape = Path("/tapes/Family Tape.mp4")
        self.dock = self.work / "family_tape" / "dock"

    def _mine(self, split_run: str) -> cd_record.DockRecord:
        """A record of this case's tape, told apart from the others by *split_run*."""
        return _record(tape=str(self.tape), split_run=split_run)

    def test_the_record_lands_in_the_tapes_next_dock_run_folder(self) -> None:
        first = cd_record.write_record(self.work, self.tape, _record())
        second = cd_record.write_record(self.work, self.tape, _record())
        self.assertEqual((first, second), (self.dock / "run-01", self.dock / "run-02"))
        text = (second / "record.json").read_text(encoding="utf-8")
        self.assertEqual(text, json.dumps(_record(), indent=2, sort_keys=True))
        self.assertEqual([path.name for path in second.iterdir()], ["record.json"])

    def test_a_failed_write_leaves_no_temporary_file(self) -> None:
        with (
            mock.patch.object(cd_record.os, "replace", side_effect=OSError("full")),
            self.assertRaises(OSError),
        ):
            cd_record.write_record(self.work, self.tape, _record())
        self.assertEqual(list((self.dock / "run-01").iterdir()), [])

    def test_the_latest_is_the_highest_numbered_run(self) -> None:
        for number in range(1, 11):
            cd_record.write_record(self.work, self.tape, self._mine(f"a/run-{number}"))
        latest = cd_record.latest_record(self.work, self.tape)
        assert latest is not None  # narrows: ten were written
        self.assertEqual(latest["split_run"], "a/run-10")

    def test_another_tapes_record_under_the_same_slug_is_passed_over(self) -> None:
        # Both stems slug to family_tape, so the two tapes share one dock folder.
        other = self.tape.with_suffix(".avi")
        cd_record.write_record(self.work, self.tape, self._mine("mine"))
        cd_record.write_record(self.work, other, _record(tape=str(other)))
        latest = cd_record.latest_record(self.work, self.tape)
        assert latest is not None  # narrows: run-01 is this tape's
        self.assertEqual(latest["split_run"], "mine")
        self.assertEqual(
            cd_record.latest_record(self.work, other), _record(tape=str(other))
        )

    def test_a_run_that_does_not_parse_is_passed_over(self) -> None:
        cd_record.write_record(self.work, self.tape, self._mine("good"))
        broken = {
            "run-02": "{not json",
            "run-03": json.dumps(_record(schema=2)),
            "run-04": json.dumps([1]),
            "run-05": json.dumps(_record(clips=[{"name": "a.mp4"}])),
            "run-06": json.dumps(_record(clips="none")),
            "run-07": json.dumps(_record(tape=7)),
        }
        for name, text in broken.items():
            (self.dock / name).mkdir()
            (self.dock / name / "record.json").write_text(
                text, encoding="utf-8", newline="\n"
            )
        (self.dock / "run-08").mkdir()
        (self.dock / "notes").mkdir()
        latest = cd_record.latest_record(self.work, self.tape)
        assert latest is not None  # narrows: run-01 parses
        self.assertEqual(latest["split_run"], "good")

    def test_a_tape_with_no_record_has_none(self) -> None:
        self.assertIsNone(cd_record.latest_record(self.work, self.tape))
        self.dock.mkdir(parents=True)
        self.assertIsNone(cd_record.latest_record(self.work, self.tape))

    def test_boolean_schema_symlink_oversized_and_deep_records_are_passed_over(
        self,
    ) -> None:
        cd_record.write_record(self.work, self.tape, self._mine("good"))
        # Boolean True == 1 in Python, so schema=True must be rejected.
        (self.dock / "run-02").mkdir()
        (self.dock / "run-02" / "record.json").write_bytes(
            json.dumps(_record(tape=str(self.tape), schema=True)).encode("utf-8")
        )
        # Symlinked run-NN directory.
        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside_dir = Path(outside_tmp.name).resolve()
        (outside_dir / "record.json").write_bytes(
            json.dumps(self._mine("from-symlink-dir")).encode("utf-8")
        )
        (self.dock / "run-03").symlink_to(outside_dir)
        # Symlinked record.json inside a real run-NN directory.
        (self.dock / "run-04").mkdir()
        (self.dock / "run-04" / "record.json").symlink_to(outside_dir / "record.json")
        # Oversized record.json.
        (self.dock / "run-05").mkdir()
        (self.dock / "run-05" / "record.json").write_bytes(
            json.dumps(self._mine("huge")).encode("utf-8")
        )
        with mock.patch.object(cd_record, "MAX_RECORD_BYTES", 50):
            self.assertIsNone(cd_record.parsed(self.dock / "run-05" / "record.json"))
        (self.dock / "run-05" / "record.json").unlink()
        # Non-regular record.json (directory, and non-regular fd via fstat).
        (self.dock / "run-06").mkdir()
        (self.dock / "run-06" / "record.json").mkdir()
        with mock.patch.object(cd_record.stat, "S_ISREG", return_value=False):
            self.assertIsNone(cd_record.parsed(self.dock / "run-01" / "record.json"))
        latest = cd_record.latest_record(self.work, self.tape)
        assert latest is not None
        self.assertEqual(latest["split_run"], "good")

    def test_dock_dir_outside_work_is_refused_on_read_and_write(self) -> None:
        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside = Path(outside_tmp.name).resolve()
        self.dock.parent.mkdir(parents=True)
        self.dock.symlink_to(outside)
        self.assertIsNone(cd_record.latest_record(self.work, self.tape))
        with self.assertRaises(OSError):
            cd_record.write_record(self.work, self.tape, _record())

    def test_write_record_fsyncs_before_replace(self) -> None:
        with mock.patch.object(cd_record.os, "fsync", wraps=cd_record.os.fsync) as sync:
            cd_record.write_record(self.work, self.tape, _record())
        sync.assert_called_once()

    def test_latest_record_returns_none_on_iterdir_permission_error(self) -> None:
        self.dock.mkdir(parents=True)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            self.assertIsNone(cd_record.latest_record(self.work, self.tape))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
