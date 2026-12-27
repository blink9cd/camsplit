"""Regression tests for csa_record split_run matching."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_APP_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _APP_DIR.parents[1]
for _p in (
    str(_APP_DIR / "src"),
    str(_PROJECT / "dock" / "src"),
    str(_PROJECT / "src"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cd_record  # noqa: E402 - bootstrap above
import csa_record  # noqa: E402 - bootstrap above


class Round2L8RecordMatchTest(unittest.TestCase):
    """Fallback dock scan matches `split_run` so run-02 never pairs with run-01."""

    def test_latest_categorize_run_fallback_requires_matching_split_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            tape = work / "input.mp4"
            run1 = work / "tape" / "run-01"
            run2 = work / "tape" / "run-02"
            cat1 = work / "categorized" / "run-01"
            for folder in (run1, run2, cat1):
                folder.mkdir(parents=True)
            rec: cd_record.DockRecord = {
                "schema": cd_record.SCHEMA,
                "tape": str(tape),
                "split_run": "tape/run-01",
                "categorize_run": "categorized/run-01",
                "clips": [],
            }
            # Place record under work/tape/dock/run-01/record.json (the fallback location).
            dock_run = run1.parent / cd_record.RECORD_DIR / "run-01"
            dock_run.mkdir(parents=True)
            (dock_run / cd_record.RECORD_FILE).write_text(
                json.dumps(rec), encoding="utf-8", newline="\n"
            )
            self.assertEqual(csa_record.latest_categorize_run(work, run1, None), cat1)
            self.assertIsNone(csa_record.latest_categorize_run(work, run2, None))
            outside = Path(tmp).resolve().parent / "outside_run"
            self.assertIsNone(csa_record.latest_categorize_run(work, outside, None))
            with mock.patch.object(
                cd_record, "latest_record", return_value={"categorize_run": ""}
            ):
                self.assertIsNone(csa_record.latest_categorize_run(work, run1, tape))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
