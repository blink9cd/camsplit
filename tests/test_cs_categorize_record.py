"""Tests for cs_categorize_record's input list: the splits files a run read, and no other.

The record fingerprints exactly the splits files the inputs were loaded from, so a file
that appears beside the plan during a run is no input, and one read and then changed is
still reported as changed.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE)]

import _categorize_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_categorize  # noqa: E402 - same bootstrap
from _categorize_run import OrchestratorCase  # noqa: E402 - same bootstrap
from cs_categorize import Request  # noqa: E402 - same bootstrap
from cs_categorize_record import tape_files  # noqa: E402 - same bootstrap
from cs_categorize_types import TapeInputs  # noqa: E402 - same bootstrap
from cs_errors import InputChangedError  # noqa: E402 - same bootstrap

#: A splits file cut might write beside the plan while categorize runs.
LATE_NAME = "splits-9.csv"


class TapeFilesTests(unittest.TestCase):
    def test_the_splits_files_are_those_read_never_a_fresh_look(self) -> None:
        tape = TapeInputs(
            clips_dir=Path("absent") / "clips",
            plan_path=Path("absent") / "plan.json",
            signals_path=Path("absent") / "signals.json",
            splits_path=None,
            splits_read=(Path("absent") / "a.csv", Path("absent") / "b.csv"),
            readings=(),
            clips=(),
            unmatched=(),
        )
        self.assertEqual(
            tape_files(tape),
            [tape.plan_path, tape.signals_path, *tape.splits_read],
        )


class ByNameRunTests(OrchestratorCase):
    """A cleaned copy of the clips, matched by name across the splits files."""

    def setUp(self) -> None:
        super().setUp()
        self.cleaned = self.tape.run / "cleaned"
        self.cleaned.mkdir()
        for clip in self.tape.clips.iterdir():
            (self.cleaned / clip.name).write_bytes(clip.read_bytes())

    def run_reporting(self, report: cs_categorize.Report) -> cs_categorize.Outcome:
        """Categorize the cleaned copy, handing each clip's record to `report`."""
        request = Request(clips_dirs=(self.cleaned,), settings=self.settings())
        return cs_categorize.categorize(
            request, tool_version="9.9.9", this_year=fx.THIS_YEAR,
            seams=self.reads.seams(), report=report,
        )  # fmt: skip

    def written_record(self) -> dict[str, Any]:
        """The run's categorize.json."""
        path = self.categorized() / "run-01" / cs_categorize.RECORD_NAME
        doc: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return doc

    def test_a_splits_file_appearing_during_the_run_is_no_input(self) -> None:
        late = self.tape.run / LATE_NAME

        def appear(_record: cs_categorize.ClipRecord) -> None:
            if not late.exists():
                late.write_bytes(self.tape.splits.read_bytes())

        outcome = self.run_reporting(appear)
        self.assertTrue(late.is_file())
        self.assertEqual(len(outcome.records), 2)
        files = [f["path"] for f in self.written_record()["inputs"][0]["files"]]
        self.assertNotIn(str(late), files)
        self.assertIn(str(self.tape.splits), files)

    def test_a_splits_file_read_then_changed_is_reported_changed(self) -> None:
        def edit(_record: cs_categorize.ClipRecord) -> None:
            with self.tape.splits.open("ab") as handle:
                handle.write(b"\n")

        with self.assertRaises(InputChangedError) as caught:
            self.run_reporting(edit)
        self.assertIn(str(self.tape.splits), str(caught.exception))
        files = self.written_record()["inputs"][0]["files"]
        changed = {f["path"]: f["changed"] for f in files}
        self.assertTrue(changed.pop(str(self.tape.splits)))
        self.assertFalse(any(changed.values()))


if __name__ == "__main__":
    unittest.main()
