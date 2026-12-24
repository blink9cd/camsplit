"""Tests for cs_categorize_types: the records categorize passes between its stages."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from datetime import date
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_categorize_types as ct  # noqa: E402 - import follows the sys.path bootstrap above


def _source(start: float, end: float) -> ct.ClipSource:
    """A clip of tape `rec` spanning start to end, with no stamp box."""
    return ct.ClipSource(
        path=Path("clips") / "rec_clip01.mp4",
        tape_slug="rec",
        tape_name="rec.mp4",
        index=1,
        start=start,
        end=end,
        stamp_box=None,
    )


class FlagTests(unittest.TestCase):
    """Each flag's value is the word the .txt and the run's record print."""

    def test_values(self) -> None:
        self.assertEqual(
            [flag.value for flag in ct.Flag],
            [
                "no-stamp",
                "low-confidence",
                "implausible",
                "reset-clock",
                "out-of-order",
            ],
        )

    def test_a_flag_is_its_string(self) -> None:
        self.assertEqual(f"{ct.Flag.RESET_CLOCK}", "reset-clock")


class ClipSourceTests(unittest.TestCase):
    """A clip source knows its length on the tape."""

    def test_duration(self) -> None:
        self.assertAlmostEqual(_source(12.5, 20.0).duration, 7.5)


class PlacementTests(unittest.TestCase):
    """A placement is dated exactly when it carries no flag."""

    def test_no_flag_is_dated(self) -> None:
        place = ct.Placement(PurePosixPath("by_year/1997/x.mp4"), ())
        self.assertTrue(place.dated)

    def test_any_flag_is_undated(self) -> None:
        place = ct.Placement(PurePosixPath("undated/x.mp4"), (ct.Flag.NO_STAMP,))
        self.assertFalse(place.dated)


class FrozenTests(unittest.TestCase):
    """Every record is frozen, so no stage can change what an earlier one decided."""

    def test_each_record_is_frozen(self) -> None:
        records: list[object] = [
            _source(0.0, 1.0),
            ct.TapeInputs(
                clips_dir=Path("clips"),
                plan_path=Path("plan.json"),
                signals_path=Path("signals.json"),
                splits_path=None,
                splits_read=(Path("splits.csv"),),
                readings=(),
                clips=(),
                unmatched=(),
            ),
            ct.DateVote(date(1997, 6, 14), "15:41", 1.0, 3, 3, ""),
            ct.Placement(PurePosixPath("undated/x.mp4"), ()),
            ct.TitleRead((), "none"),
            ct.Transcript("", "skipped"),
        ]
        for record in records:
            field = dataclasses.fields(record)[0].name  # type: ignore[arg-type]
            with self.subTest(record=type(record).__name__):
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(record, field, None)

    def test_detail_defaults_to_empty(self) -> None:
        self.assertEqual(ct.TitleRead((), "none").detail, "")
        self.assertEqual(ct.Transcript("", "skipped").detail, "")


class SceneTests(unittest.TestCase):
    def test_a_scene_names_its_model_and_is_frozen(self) -> None:
        scene = ct.Scene("A child plays.", "made", model="qwen2.5vl:3b")
        self.assertEqual((scene.detail, scene.model), ("", "qwen2.5vl:3b"))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            scene.text = "x"  # type: ignore[misc]

    def test_a_skip_needs_no_model(self) -> None:
        self.assertEqual(ct.Scene("", "skipped", "--no-scene").model, "")


if __name__ == "__main__":
    unittest.main()
