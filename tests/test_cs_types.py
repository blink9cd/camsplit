"""Tests for cs_types: the shared records are frozen, and a clip knows its length."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from datetime import date
from pathlib import Path
from typing import get_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_types  # noqa: E402 - import follows the sys.path bootstrap above


def _clip(start: float, end: float) -> cs_types.Clip:
    """A clip spanning start to end with no trims, flags, or stamp."""
    return cs_types.Clip(
        index=1,
        start=start,
        end=end,
        trim_head=0.0,
        trim_tail=0.0,
        flags=(),
        first_stamp=None,
    )


class ClipTests(unittest.TestCase):
    def test_duration_is_end_minus_start(self) -> None:
        self.assertAlmostEqual(_clip(12.5, 70.0).duration(), 57.5)

    def test_records_are_frozen(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            _clip(0.0, 1.0).start = 2.0  # type: ignore[misc]  # the write must be refused


class StampRecordTests(unittest.TestCase):
    def test_a_clock_reading_has_no_day_unless_given_one(self) -> None:
        self.assertIsNone(cs_types.ClockReading(1.0, None, "").day)
        reading = cs_types.ClockReading(1.0, None, "6.14.97", day=date(1997, 6, 14))
        self.assertEqual(reading.day, date(1997, 6, 14))

    def test_a_stamp_box_holds_its_place_and_level(self) -> None:
        box = cs_types.StampBox(x=40, y=400, w=220, h=60, level=227.5)
        self.assertEqual(
            (box.x, box.y, box.w, box.h, box.level), (40, 400, 220, 60, 227.5)
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            box.level = 0.0  # type: ignore[misc]  # the write must be refused

    def test_date_kinds_are_boundary_kinds(self) -> None:
        kinds = get_args(cs_types.BoundaryKind)
        self.assertIn("cut+date", kinds)
        self.assertIn("date", kinds)


if __name__ == "__main__":
    unittest.main()
