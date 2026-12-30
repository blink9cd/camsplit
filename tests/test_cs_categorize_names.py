"""Tests for cs_categorize_names and `categorize --clean-names` / `--separate-notes`."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src"), str(_HERE.parent), str(_HERE)]

import camsplit  # noqa: E402 - import follows the sys.path bootstrap above
from _categorize_run import (  # noqa: E402 - same bootstrap
    OrchestratorCase,
)
import cs_categorize_names  # noqa: E402 - same bootstrap
from cs_categorize_tools import SceneJob  # noqa: E402 - same bootstrap
from cs_categorize_types import (  # noqa: E402 - same bootstrap
    ClipSource,
    DateVote,
    Flag,
    Scene,
    TitleRead,
)


def _source(
    slug: str = "3_51890146_unmarked_cases_2_1_video", index: int = 28
) -> ClipSource:
    """Build a synthetic ClipSource for pure naming tests."""
    return ClipSource(
        path=Path(f"/fake/{slug}_clip{index:02d}.mp4"),
        tape_slug=slug,
        tape_name="tape.mp4",
        index=index,
        start=0.0,
        end=10.0,
        stamp_box=None,
    )


class CondenseSceneTest(unittest.TestCase):
    """condense_scene trims vision captions into short, filesystem-safe titles."""

    def test_trims_subordinate_clause_and_clothing_filler(self) -> None:
        raw = (
            "A child in a red jersey runs across a soccer field, "
            "while spectators watch from the sidelines."
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(raw),
            "Child runs across a soccer field",
        )

    def test_strips_leading_person_is_and_boilerplate(self) -> None:
        raw = "A person is mowing the lawn in front of a brick house, with trees in the background."
        self.assertEqual(
            cs_categorize_names.condense_scene(raw),
            "Mowing the lawn in front of a brick house",
        )

    def test_removes_forbidden_filename_chars_and_dangling_words(self) -> None:
        raw = 'A video shows: "Summer/Trip?" with a large'
        self.assertEqual(
            cs_categorize_names.condense_scene(raw),
            "Summer Trip",
        )

    def test_hard_word_and_char_budget_trims_long_single_clause(self) -> None:
        raw = (
            "Supercalifragilistic children celebrating birthdays together outdoors "
            "playing musical instruments happily forevermore"
        )
        out = cs_categorize_names.condense_scene(raw)
        self.assertLessEqual(len(out), cs_categorize_names.MAX_TITLE_CHARS)
        self.assertLessEqual(len(out.split()), cs_categorize_names.MAX_TITLE_WORDS)
        self.assertTrue(out[0].isupper())

    def test_internal_separator_splits_long_caption_cleanly(self) -> None:
        raw = (
            "Children opening birthday presents in the living room "
            "next to a large dining table full of snacks"
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(raw),
            "Children opening birthday presents in the living room",
        )
        # Short head before comma (< 3 words) falls through to next separator / budget
        short_head = (
            "Outside, children celebrate together in front of a brightly "
            "decorated neighborhood community center"
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(short_head),
            "Outside, children celebrate together",
        )

    def test_empty_or_punctuation_only_returns_empty(self) -> None:
        self.assertEqual(cs_categorize_names.condense_scene("   ... ::: "), "")

    def test_compound_clothing_removed_cleanly(self) -> None:
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "A child in a shirt and red pants stands near the porch."
            ),
            "Child stands near the porch",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "A person wearing a jacket and tie stands on a stage."
            ),
            "Person stands on a stage",
        )

    def test_extended_lead_patterns_stripped(self) -> None:
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "From behind, a child is walking down a hallway."
            ),
            "Child walking down a hallway",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "A series of frames depicting children playing in the snow."
            ),
            "Children playing in the snow",
        )

    def test_raised_budget_and_dangling_phrase_trimming(self) -> None:
        self.assertEqual(cs_categorize_names.MAX_TITLE_WORDS, 12)
        self.assertEqual(cs_categorize_names.MAX_TITLE_CHARS, 72)
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "A child is playing in a living room with a music box."
            ),
            "Child playing in a living room with a music box",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene(
                "A boy is dribbling a soccer ball across the field."
            ),
            "Boy dribbling a soccer ball across the field",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene("Children playing together next to"),
            "Children playing together",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene("Child standing in a park holding"),
            "Child standing in a park",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene("People sitting in a room wearing"),
            "People sitting in a room",
        )
        self.assertEqual(
            cs_categorize_names.condense_scene("Person standing on a porch that"),
            "Person standing on a porch",
        )


class CompactTapeTagTest(unittest.TestCase):
    """compact_tape_tag shortens vendor batch slugs and cleans generic slugs."""

    def test_vendor_numbered_multipart_slug(self) -> None:
        self.assertEqual(
            cs_categorize_names.compact_tape_tag("3_51890146_unmarked_cases_2_1_video"),
            "T3-1",
        )
        self.assertEqual(
            cs_categorize_names.compact_tape_tag("7_51715002_87_and_94_2_video"),
            "T7-2",
        )

    def test_vendor_numbered_single_part_slug(self) -> None:
        self.assertEqual(
            cs_categorize_names.compact_tape_tag("4_58190147_birthday_tape_video"),
            "T4",
        )

    def test_generic_tape_slug_drops_video_suffix_and_underscores(self) -> None:
        self.assertEqual(
            cs_categorize_names.compact_tape_tag("summer_vacation_1992_video"),
            "summer vacation 1992",
        )

    def test_generic_long_slug_is_capped(self) -> None:
        tag = cs_categorize_names.compact_tape_tag(
            "a_very_long_home_video_tape_label_from_the_attic"
        )
        self.assertLessEqual(len(tag), cs_categorize_names.MAX_TAG_CHARS)
        self.assertNotIn("_", tag)
        # Single long word without underscores still truncates cleanly to MAX_TAG_CHARS
        single = cs_categorize_names.compact_tape_tag(
            "supercalifragilisticexpialidocious"
        )
        self.assertEqual(len(single), cs_categorize_names.MAX_TAG_CHARS)

    def test_empty_or_punctuation_slug_falls_back(self) -> None:
        self.assertEqual(cs_categorize_names.compact_tape_tag("___"), "tape")

    def test_strips_c1_controls_guards_reserved_names_and_caps_utf8_bytes(self) -> None:
        # Strips \x7f-\x9f control chars
        self.assertEqual(
            cs_categorize_names.condense_scene("Birthday\x7f\x85\x9fParty"),
            "Birthday Party",
        )
        # Guards Windows reserved device names
        for reserved in ("CON", "prn", "AUX", "nul", "COM1", "lpt9"):
            tag = cs_categorize_names.compact_tape_tag(reserved)
            self.assertNotEqual(tag.upper(), reserved.upper())
        # Enforces UTF-8 byte cap <= 255 bytes on multi-byte Unicode captions
        src = _source("家" * 20, 1)
        vote = DateVote(date(1997, 6, 14), "15:41", 1.0, 5, 5, "")
        scene = Scene("🎉" * 100, "made", "", "m")
        placed = cs_categorize_names.clean_placement(src, vote, (), scene, None)
        self.assertLessEqual(len(placed.relpath.name.encode("utf-8")), 255)


class PickSummaryAndPlacementTest(unittest.TestCase):
    """pick_summary and clean_placement handle scene, title-text, and no-summary cases."""

    def test_prefers_made_scene_over_title_text(self) -> None:
        scene = Scene(
            "A child is decorating a Christmas tree with ornaments.", "made", "", "m"
        )
        title = TitleRead(("Christmas 1992",), "read", "")
        self.assertEqual(
            cs_categorize_names.pick_summary(scene, title),
            "Child decorating a Christmas tree with ornaments",
        )

    def test_falls_back_to_title_text_when_scene_skipped_or_failed(self) -> None:
        skipped = Scene("", "skipped", "Ollama not installed", "m")
        title = TitleRead(("Summer Trip", "1994"), "read", "")
        self.assertEqual(
            cs_categorize_names.pick_summary(skipped, title),
            "Summer Trip 1994",
        )
        # Made scene that condenses to empty also falls back to title text
        empty_made = Scene("... :::", "made", "", "m")
        self.assertEqual(
            cs_categorize_names.pick_summary(empty_made, title),
            "Summer Trip 1994",
        )

    def test_returns_empty_when_neither_scene_nor_title_available(self) -> None:
        skipped = Scene("", "skipped", "Ollama not installed", "m")
        no_title = TitleRead((), "none", "")
        self.assertEqual(cs_categorize_names.pick_summary(skipped, no_title), "")
        self.assertEqual(cs_categorize_names.pick_summary(None, None), "")

    def test_clean_placement_dated_with_and_without_time_and_summary(self) -> None:
        src = _source()
        vote = DateVote(date(1986, 7, 21), None, 1.0, 10, 10, "")
        scene = Scene("A child is getting off a school bus.", "made", "", "m")
        placed = cs_categorize_names.clean_placement(src, vote, (), scene, None)
        self.assertEqual(
            placed.relpath,
            PurePosixPath(
                "by_year/1986/1986-07-21 - Child getting off a school bus (T3-1 c28).mp4"
            ),
        )

        vote_time = DateVote(date(1999, 8, 30), "19:27", 1.0, 10, 10, "")
        placed_time = cs_categorize_names.clean_placement(
            src, vote_time, (), scene, None
        )
        self.assertEqual(
            placed_time.relpath,
            PurePosixPath(
                "by_year/1999/1999-08-30 19-27 - Child getting off a school bus (T3-1 c28).mp4"
            ),
        )

        # No summary installed (Ollama skipped)
        skipped = Scene("", "skipped", "off", "m")
        placed_no_summary = cs_categorize_names.clean_placement(
            src, vote, (), skipped, None
        )
        self.assertEqual(
            placed_no_summary.relpath,
            PurePosixPath("by_year/1986/1986-07-21 - T3-1 c28.mp4"),
        )

    def test_clean_placement_undated_with_and_without_summary(self) -> None:
        src = _source("2_51890145_summer_1_video", 11)
        vote = DateVote(None, None, 0.0, 0, 0, "")
        flags = (Flag.NO_STAMP,)
        scene = Scene("A person is holding a child in a grassy area.", "made", "", "m")
        placed = cs_categorize_names.clean_placement(src, vote, flags, scene, None)
        self.assertEqual(
            placed.relpath,
            PurePosixPath(
                "undated/no_date/T2-1 c11 - Holding a child in a grassy area.mp4"
            ),
        )

        placed_no_summary = cs_categorize_names.clean_placement(
            src, vote, flags, None, None
        )
        self.assertEqual(
            placed_no_summary.relpath,
            PurePosixPath("undated/no_date/T2-1 c11.mp4"),
        )

        placed_untrusted = cs_categorize_names.clean_placement(
            src,
            DateVote(date(1986, 1, 1), None, 1.0, 5, 5, ""),
            (Flag.RESET_CLOCK,),
            scene,
            None,
        )
        self.assertEqual(
            placed_untrusted.relpath,
            PurePosixPath(
                "undated/untrusted_date/T2-1 c11 - Holding a child in a grassy area.mp4"
            ),
        )

    def test_clean_placement_refuses_no_day_without_flags(self) -> None:
        src = _source()
        vote = DateVote(None, None, 0.0, 0, 0, "")
        with self.assertRaises(ValueError):
            cs_categorize_names.clean_placement(src, vote, (), None, None)

    def test_sidecar_path_default_and_separate_notes(self) -> None:
        run_dir = Path("/fake/run-01")
        rel = PurePosixPath("by_year/1986/clip.mp4")
        self.assertEqual(
            cs_categorize_names.sidecar_path(run_dir, rel, separate_notes=False),
            Path("/fake/run-01/by_year/1986/clip.txt"),
        )
        self.assertEqual(
            cs_categorize_names.sidecar_path(run_dir, rel, separate_notes=True),
            Path("/fake/run-01/notes/by_year/1986/clip.txt"),
        )


class CategorizeCleanNamesIntegrationTest(OrchestratorCase):
    """End-to-end categorize runs with --clean-names, --separate-notes, and --resume."""

    def test_clean_names_and_separate_notes_with_scene_and_resume(self) -> None:
        self.reads.scene = Scene(
            "A child is blowing out birthday candles.", "made", "", "qwen2.5vl:3b"
        )
        self.reads.title = TitleRead((), "none", "")
        settings = self.settings(
            clean_names=True,
            separate_notes=True,
            transcript="off",
            scene="auto",
        )
        outcome = self.run_on(settings=settings)
        self.assertEqual(len(self.reads.described), 2)
        self.assertTrue(all(r.ok for r in outcome.records))

        # Video folders contain only .mp4 files; notes/ contains all .txt sidecars.
        video_txts = list((outcome.run_dir / "by_year").rglob("*.txt")) + list(
            (outcome.run_dir / "undated").rglob("*.txt")
        )
        self.assertEqual(video_txts, [])
        note_txts = sorted((outcome.run_dir / "notes").rglob("*.txt"))
        self.assertEqual(len(note_txts), 2)
        self.assertEqual(
            outcome.records[0].destination,
            PurePosixPath(
                "by_year/1997/1997-06-14 15-41 - Child blowing out birthday candles (family c01).mp4"
            ),
        )
        self.assertEqual(
            outcome.records[1].destination,
            PurePosixPath(
                "undated/no_date/family c02 - Child blowing out birthday candles.mp4"
            ),
        )

        # categorize.json records both flags
        doc = self.record(outcome)
        self.assertTrue(doc["settings"]["clean_names"])
        self.assertTrue(doc["settings"]["separate_notes"])

        # --resume finds the sidecars under notes/ and skips re-running describe
        resumed = self.run_on(settings=settings, resume=True)
        self.assertEqual(len(self.reads.described), 2)
        self.assertTrue(all(r.ok for r in resumed.records))
        self.assertEqual(len(list((resumed.run_dir / "notes").rglob("*.txt"))), 2)

    def test_clean_names_without_scene_falls_back_gracefully(self) -> None:
        self.reads.scene_job = SceneJob(
            0, "qwen2.5vl:3b", Scene("", "skipped", "turned off", "qwen2.5vl:3b")
        )
        self.reads.title = TitleRead(("Beach Day",), "read", "")
        settings = self.settings(clean_names=True, transcript="off", scene="off")
        outcome = self.run_on(settings=settings)
        self.assertTrue(all(r.ok for r in outcome.records))
        # Uses title-text fallback when Ollama scene captions are off
        self.assertEqual(
            outcome.records[0].destination,
            PurePosixPath("by_year/1997/1997-06-14 15-41 - Beach Day (family c01).mp4"),
        )
        self.assertEqual(
            outcome.records[1].destination,
            PurePosixPath("undated/no_date/family c02 - Beach Day.mp4"),
        )

        # With neither scene nor title text, falls back to clean date + compact tag
        self.reads.title = TitleRead((), "none", "")
        outcome_no_title = self.run_on(settings=settings)
        self.assertTrue(all(r.ok for r in outcome_no_title.records))
        self.assertEqual(
            outcome_no_title.records[0].destination,
            PurePosixPath("by_year/1997/1997-06-14 15-41 - family c01.mp4"),
        )
        self.assertEqual(
            outcome_no_title.records[1].destination,
            PurePosixPath("undated/no_date/family c02.mp4"),
        )


class CliFlagsTest(unittest.TestCase):
    """CLI parses --clean-names and --separate-notes and defaults them to False."""

    def test_clean_names_and_separate_notes_flags(self) -> None:
        parser = camsplit.build_parser()
        ns_default = parser.parse_args(["categorize", "--clips-dir", "clips"])
        self.assertFalse(ns_default.clean_names)
        self.assertFalse(ns_default.separate_notes)

        ns_on = parser.parse_args(
            ["categorize", "--clips-dir", "clips", "--clean-names", "--separate-notes"]
        )
        self.assertTrue(ns_on.clean_names)
        self.assertTrue(ns_on.separate_notes)
