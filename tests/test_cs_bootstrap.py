"""Tests for cs_bootstrap: the crops it samples, the line images OCR sees, line kinds,
the labels a read gives a line's cells, the per-class minimum, and neighbor agreement."""

from __future__ import annotations

import sys
import unittest
from datetime import time
from pathlib import Path

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_bootstrap  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_glyphs  # noqa: E402 - on sys.path once _glyph_fixtures is imported

# A registered profile, never an @settings decorator: a fuzzing campaign re-applies its own
# settings, which Hypothesis refuses on a decorated property.
settings.register_profile(
    "cs_bootstrap_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_bootstrap_properties")


class SampleIndicesTest(unittest.TestCase):
    def test_a_short_tape_uses_every_crop(self) -> None:
        self.assertEqual(cs_bootstrap.sample_indices(5, limit=8), [0, 1, 2, 3, 4])

    def test_a_long_tape_is_sampled_evenly_up_to_the_limit(self) -> None:
        got = cs_bootstrap.sample_indices(100, limit=4)
        self.assertEqual(got, [0, 33, 66, 99])

    def test_the_default_limit_is_1500(self) -> None:
        got = cs_bootstrap.sample_indices(10_000)
        self.assertEqual(len(got), cs_bootstrap.BOOTSTRAP_MAX)
        self.assertEqual(cs_bootstrap.BOOTSTRAP_MAX, 1500)
        self.assertEqual(len(set(got)), len(got))
        self.assertEqual((got[0], got[-1]), (0, 9_999))

    def test_no_crops_sample_nothing(self) -> None:
        self.assertEqual(cs_bootstrap.sample_indices(0), [])


class OcrImageTest(unittest.TestCase):
    def test_the_line_is_scaled_banded_and_black_on_white(self) -> None:
        gray = fx.render(["JUN 14 1997"])
        blended = cs_glyphs.row_blend(gray)
        span = cs_glyphs.line_spans(fx.masks_of([gray]))[0]
        image = cs_bootstrap.ocr_image(blended, span, fx.LEVEL)
        rows = span[1] - span[0] + 2 * cs_bootstrap.OCR_LINE_PAD
        border = 2 * cs_bootstrap.OCR_BORDER
        self.assertEqual(
            image.shape,
            (rows * cs_bootstrap.OCR_SCALE + border, gray.shape[1] * 3 + border),
        )
        self.assertEqual(image.dtype, np.uint8)
        self.assertEqual(set(np.unique(image).tolist()), {0, 255})
        # The white border holds no ink, and the text is a small share of the picture.
        self.assertTrue((image[: cs_bootstrap.OCR_BORDER] == 255).all())
        self.assertLess(float(np.mean(image == 0)), 0.5)

    def test_a_span_at_the_top_edge_is_padded_inside_the_crop_only(self) -> None:
        blended = np.full((10, 6), 175.0, np.float32)
        image = cs_bootstrap.ocr_image(blended, (0, 4), 175.0)
        rows = 4 + cs_bootstrap.OCR_LINE_PAD
        self.assertEqual(image.shape[0], rows * 3 + 2 * cs_bootstrap.OCR_BORDER)


class MatchedTextTest(unittest.TestCase):
    def test_the_cleaned_substring_that_parses_as_a_full_clock(self) -> None:
        got = cs_bootstrap.matched_text("' 3:S1:07PM -", "time", "mdy")
        self.assertEqual(got, "3:51:07PM")

    def test_a_clock_without_seconds_or_am_pm_is_not_taken(self) -> None:
        self.assertIsNone(cs_bootstrap.matched_text("3:41PM", "time", "mdy"))
        self.assertIsNone(cs_bootstrap.matched_text("3:41:07", "time", "mdy"))

    def test_a_date_with_a_garbled_month_snaps(self) -> None:
        got = cs_bootstrap.matched_text("- DFC 12 2001", "date", "mdy")
        self.assertEqual(got, "DEC 12 2001")

    def test_a_date_line_is_never_read_as_a_time(self) -> None:
        self.assertIsNone(cs_bootstrap.matched_text("3:41:07PM", "date", "mdy"))


class MatchedTextPropertyTest(unittest.TestCase):
    @given(st.text(max_size=40), st.sampled_from(("date", "time")))
    def test_fuzz_matched_text(self, text: str, kind: str) -> None:
        got = cs_bootstrap.matched_text(text, kind, "mdy")  # type: ignore[arg-type]  # hypothesis draws the Literal's values
        if got is not None:
            self.assertEqual(len(got), len(got.strip()))
            self.assertTrue(got)


class LineKindsTest(unittest.TestCase):
    def test_time_over_date_lines_read_as_time_then_date(self) -> None:
        reads = [("3:41:07PM", "JUN 14 1997"), ("3:41:08PM", "JUN 14 1997")]
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("time", "date"))

    def test_the_majority_wins_and_a_line_that_never_parses_has_no_kind(self) -> None:
        reads = [("JUN 14 1997", "X"), ("3:41:07PM", ""), ("JUN 15 1997", "")]
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("date", None))

    def test_only_reads_with_the_lines_count_vote(self) -> None:
        reads = [("3:41:07PM",), ("JUN 14 1997", "3:41:07PM")]
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("date", "time"))

    def test_stray_extra_line_below_min_labels_is_ignored(self) -> None:
        reads = [("3:41:07PM", "JUN 14 1997", "~")] * 8 + [
            ("3:41:08PM", "JUN 14 1997", "JUN 14 1997"),
            ("3:41:09PM", "JUN 14 1997", "JUN 14 1997"),
        ]
        self.assertEqual(
            cs_bootstrap.line_kinds(reads, 3, "mdy"), ("time", "date", None)
        )

    def test_stray_different_kind_below_min_labels_is_ignored(self) -> None:
        reads = [("JUN 14 1997", "~")] * 8 + [
            ("JUN 14 1997", "3:41:07PM"),
            ("JUN 14 1997", "3:41:08PM"),
        ]
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("date", None))

    def test_duplicate_kind_keeps_only_the_strongest_line(self) -> None:
        reads = [("JUN 14 1997", "~")] * 6 + [("JUN 14 1997", "JUN 15 1997")] * 4
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("date", None))

    def test_stray_parses_below_relative_floor_are_ignored(self) -> None:
        # 1,000 parses on line 0 and 4 stray parses on line 1 (0.4% < 2%): line 1 ignored.
        reads = [("JUN 14 1997", "~")] * 996 + [("JUN 14 1997", "3:41:07PM")] * 4
        self.assertEqual(cs_bootstrap.line_kinds(reads, 2, "mdy"), ("date", None))


class CellLabelsTest(unittest.TestCase):
    def setUp(self) -> None:
        _, _, per_line = fx.stamp()
        self.cells = per_line[1][0]
        self.date = fx.date_texts(fx.TRAIN_COUNT)[0]

    def test_characters_go_to_the_inked_cells_and_blanks_elsewhere(self) -> None:
        labels = cs_bootstrap.cell_labels(self.cells, self.date)
        self.assertEqual(labels, fx.label_line(self.cells, self.date))

    def test_a_count_that_does_not_match_gives_no_labels(self) -> None:
        self.assertIsNone(cs_bootstrap.cell_labels(self.cells, self.date + "7"))


class BootstrapSetTest(unittest.TestCase):
    def test_every_matching_line_labels_its_cells_at_their_positions(self) -> None:
        _, dates, per_line = fx.stamp()
        crops = [[per_line[1][i]] for i in range(3)]
        reads = [(f"'{dates[0]}-",), ("nothing",), (dates[2],)]
        got = cs_bootstrap.bootstrap_set(crops, reads, ("date",), "mdy")
        want = fx.label_line(crops[0][0], dates[0])
        want_last = fx.label_line(crops[2][0], dates[2])
        assert want is not None and want_last is not None
        self.assertEqual(list(got.labels), want + want_last)
        self.assertEqual(list(got.positions), [(0, j) for j in range(len(want))] * 2)
        self.assertEqual(len(got.cells), len(got.labels))
        np.testing.assert_array_equal(got.cells[0], crops[0][0][0])
        self.assertEqual(got.lines, ((0, 0, "".join(want)), (2, 0, "".join(want_last))))

    def test_a_line_with_no_kind_is_never_labeled(self) -> None:
        _, dates, per_line = fx.stamp()
        crops = [[per_line[1][0]]]
        got = cs_bootstrap.bootstrap_set(crops, [(dates[0],)], (None,), "mdy")
        self.assertEqual(got.labels, ())

    def test_a_read_missing_a_line_labels_none_of_it(self) -> None:
        _, dates, per_line = fx.stamp()
        crops = [[per_line[1][0], per_line[1][1]]]
        got = cs_bootstrap.bootstrap_set(crops, [(dates[0],)], ("date", "date"), "mdy")
        self.assertEqual({p[0] for p in got.positions}, {0})


def _labeled_lines(*lines: tuple[int, str]) -> cs_bootstrap.TrainingSet:
    """A training set holding only these (line, labels) lines, crop k the k-th; no cells."""
    labels = tuple(ch for _, chars in lines for ch in chars)
    found = tuple((k, line, chars) for k, (line, chars) in enumerate(lines))
    return cs_bootstrap.TrainingSet((), labels, (), found)


class UntrainedTest(unittest.TestCase):
    def test_characters_under_the_minimum_are_named_in_order(self) -> None:
        labels = ["1", "1", "1", "6", ":", ":", " ", " ", " "]
        self.assertEqual(cs_bootstrap.untrained(labels), ("6", ":"))
        self.assertEqual(cs_bootstrap.MIN_LABELS, 3)


class FallbackReasonsTest(unittest.TestCase):
    def test_no_line_with_a_kind_falls_back(self) -> None:
        got = cs_bootstrap.fallback_reasons(_labeled_lines(), (None, None))
        self.assertEqual(got, ("no line parses",))

    def test_three_trainable_lines_of_each_kind_are_enough(self) -> None:
        lines = [(0, "JUN141997")] * 3 + [(1, "3:41:07PM")] * 3
        got = cs_bootstrap.fallback_reasons(_labeled_lines(*lines), ("date", "time"))
        self.assertEqual(got, ())

    def test_a_kind_with_too_few_lines_is_named(self) -> None:
        lines = [(0, "JUN141997")] * 3 + [(1, "3:41:07PM")] * 2
        got = cs_bootstrap.fallback_reasons(_labeled_lines(*lines), ("date", "time"))
        self.assertEqual(got, ("line 2 (time)",))

    def test_a_line_holding_an_untrained_character_does_not_count(self) -> None:
        # Three date lines, but one holds the only 6: only two are trainable.
        lines = [(0, "JUN141997")] * 2 + [(0, "JUN161997")]
        got = cs_bootstrap.fallback_reasons(_labeled_lines(*lines), ("date", None))
        self.assertEqual(got, ("line 1 (date)",))

    def test_a_line_with_no_kind_needs_nothing(self) -> None:
        lines = [(0, "JUN141997")] * 3
        got = cs_bootstrap.fallback_reasons(_labeled_lines(*lines), ("date", None))
        self.assertEqual(got, ())


class PinnedLinesTest(unittest.TestCase):
    def test_lines_holding_an_untrained_character_keep_their_labels(self) -> None:
        lines = [(0, " JUN 14 1997")] * 3 + [(0, " JUN 16 1997")]
        got = cs_bootstrap.pinned_lines(_labeled_lines(*lines))
        self.assertEqual(got, {(3, 0): " JUN 16 1997"})


class AgreesTest(unittest.TestCase):
    def test_the_same_text_as_a_neighbor_agrees(self) -> None:
        self.assertTrue(
            cs_bootstrap.agrees("JUN 14 1997", "date", (0.0, 0.5), "JUN 14 1997", "mdy")
        )

    def test_a_different_date_does_not(self) -> None:
        self.assertFalse(
            cs_bootstrap.agrees("JUN 14 1997", "date", (0.0, 0.5), "JUN 19 1997", "mdy")
        )

    def test_a_clock_one_second_on_half_a_second_later_agrees(self) -> None:
        self.assertTrue(
            cs_bootstrap.agrees("3:41:08PM", "time", (0.5, 0.0), "3:41:07PM", "mdy")
        )

    def test_a_clock_far_from_its_neighbors_time_does_not(self) -> None:
        self.assertFalse(
            cs_bootstrap.agrees("3:41:58PM", "time", (0.5, 0.0), "3:41:07PM", "mdy")
        )

    def test_a_missing_neighbor_or_line_never_agrees(self) -> None:
        self.assertFalse(
            cs_bootstrap.agrees("3:41:07PM", "time", (0.0, 0.5), None, "mdy")
        )
        self.assertFalse(
            cs_bootstrap.agrees(None, "time", (0.0, 0.5), "3:41:07PM", "mdy")
        )

    def test_a_neighbor_that_does_not_parse_never_agrees_as_a_clock(self) -> None:
        self.assertFalse(
            cs_bootstrap.agrees("3:41:07PM", "time", (0.0, 0.5), "3 41", "mdy")
        )


class ClockSecondsTest(unittest.TestCase):
    def test_seconds_since_midnight(self) -> None:
        self.assertEqual(cs_bootstrap.clock_seconds(time(1, 2, 3)), 3723)


class RetrainSetTest(unittest.TestCase):
    def test_only_lines_agreeing_with_a_neighbor_are_taken(self) -> None:
        cells = np.zeros((11, 4, 4), np.float32)
        crops = [[cells], [cells], [cells], [cells]]
        decoded: list[list[str | None]] = [
            ["JUN 14 1997"],
            ["JUN 14 1997"],
            ["JUN 19 1997"],
            [None],
        ]
        times = [0.0, 0.5, 1.0, 1.5]
        got = cs_bootstrap.retrain_set(times, crops, decoded, ("date",), "mdy")
        # The first two agree with each other; the third agrees with neither neighbor.
        self.assertEqual(len(got.labels), 2 * len(cells))
        self.assertEqual("".join(got.labels[: len(cells)]), "JUN 14 1997")
        self.assertEqual(got.positions[:2], ((0, 0), (0, 1)))

    def test_a_line_with_no_kind_is_never_taken(self) -> None:
        cells = np.zeros((2, 4, 4), np.float32)
        got = cs_bootstrap.retrain_set(
            [0.0, 0.5], [[cells], [cells]], [["12"], ["12"]], (None,), "mdy"
        )
        self.assertEqual(got.labels, ())


if __name__ == "__main__":
    unittest.main()
