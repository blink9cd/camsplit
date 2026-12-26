"""Tests for cs_glyphs' geometry: band masks, line spans, sideways drift, the pitch, and cells."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_glyphs  # noqa: E402 - on sys.path once _glyph_fixtures is imported


def _bars(width: int, pitch: float, start: float, rows: int = 12) -> np.ndarray:
    """A mask of 2-column vertical bars every `pitch` px from `start`: ideal glyph centers."""
    mask = np.zeros((rows, width), bool)
    x = start
    while x + 2 <= width:
        mask[:, int(round(x)) : int(round(x)) + 2] = True
        x += pitch
    return mask


class RowBlendTest(unittest.TestCase):
    def test_averages_each_row_with_the_next_and_keeps_the_last(self) -> None:
        gray = np.array([[0, 10], [20, 30], [40, 50]], np.uint8)
        blended = cs_glyphs.row_blend(gray)
        np.testing.assert_allclose(blended, [[10, 20], [30, 40], [40, 50]])
        self.assertEqual(blended.dtype, np.float32)

    def test_one_row_is_returned_unchanged(self) -> None:
        np.testing.assert_allclose(cs_glyphs.row_blend(np.array([[7, 9]])), [[7, 9]])


class BandMaskTest(unittest.TestCase):
    def test_ink_is_level_minus_40_to_level_plus_25_inclusive(self) -> None:
        gray = np.array([[134, 135, 175, 200, 201]], np.float32)
        mask = cs_glyphs.band_mask(gray, 175.0)
        self.assertEqual(mask.tolist(), [[False, True, True, True, False]])

    def test_the_band_reads_a_gray_stamp_a_fixed_threshold_misses(self) -> None:
        # A 175-luma stamp with a dark outline: on a 230 sky and on a 175 wall alike, the
        # band lights its strokes; a fixed >= 200 threshold lights none of them.
        text = ["JUN 14 1997"]
        steady = fx.stroke_pixels(text)
        for background in (fx.BRIGHT, fx.LEVEL):
            gray = fx.render(text, background=background).astype(np.float32)
            band = cs_glyphs.band_mask(gray, fx.LEVEL)
            self.assertTrue(cs_glyphs.on_screen(band, steady), background)
            fixed = gray >= 200
            self.assertFalse(cs_glyphs.on_screen(fixed, steady), background)
            self.assertEqual(int((fixed & steady).sum()), 0)


class OnScreenTest(unittest.TestCase):
    def test_needs_half_the_steady_strokes(self) -> None:
        steady = np.array([[True, True, True, True, False]])
        half = np.array([[True, True, False, False, True]])
        less = np.array([[True, False, False, False, True]])
        self.assertTrue(cs_glyphs.on_screen(half, steady))
        self.assertFalse(cs_glyphs.on_screen(less, steady))

    def test_a_steady_map_of_any_nonzero_values_counts_as_true(self) -> None:
        steady = np.array([[2, 2, 0]], np.uint8)
        self.assertTrue(cs_glyphs.on_screen(np.ones((1, 3), bool), steady))

    def test_no_steady_strokes_is_never_on_screen(self) -> None:
        self.assertFalse(
            cs_glyphs.on_screen(np.ones((2, 2), bool), np.zeros((2, 2), bool))
        )

    def test_shift_tolerant_on_screen_accepts_horizontally_shifted_stamp(self) -> None:
        text = ["JUN 14 1997"]
        steady = fx.stroke_pixels(text)
        for shift in (8, -8):
            shifted = fx.stroke_pixels(text, shift=shift)
            self.assertFalse(cs_glyphs.on_screen(shifted, steady))
            self.assertTrue(
                cs_glyphs.on_screen(shifted, steady, max_lag=cs_glyphs.ALIGN_MAX_LAG),
                shift,
            )

    def test_shift_tolerant_on_screen_rejects_sparse_and_over_shifted_masks(
        self,
    ) -> None:
        text = ["JUN 14 1997"]
        steady = fx.stroke_pixels(text)
        sparse = np.zeros_like(steady)
        sparse[0, :3] = True
        self.assertFalse(
            cs_glyphs.on_screen(sparse, steady, max_lag=cs_glyphs.ALIGN_MAX_LAG)
        )
        far = fx.stroke_pixels(text, shift=10)
        self.assertFalse(cs_glyphs.on_screen(far, steady, max_lag=4))


class LineSpansTest(unittest.TestCase):
    @staticmethod
    def _rows(profile: list[int]) -> list[np.ndarray]:
        return [np.repeat(np.array(profile, bool)[:, None], 4, axis=1)]

    def test_two_lines_of_a_rendered_stamp(self) -> None:
        masks = fx.masks_of([fx.render(["12:34:56", "JUN 14 1997"])])
        spans = cs_glyphs.line_spans(masks)
        self.assertEqual(len(spans), 2)
        self.assertLess(spans[0][1], spans[1][0])

    def test_dips_of_one_or_two_rows_are_bridged_three_split(self) -> None:
        one = [1] * 5 + [0] + [1] * 5
        two = [1] * 5 + [0, 0] + [1] * 5
        three = [0] + [1] * 8 + [0, 0, 0] + [1] * 8 + [0]
        self.assertEqual(cs_glyphs.line_spans(self._rows(one)), [(0, 11)])
        self.assertEqual(cs_glyphs.line_spans(self._rows(two)), [(0, 12)])
        self.assertEqual(cs_glyphs.line_spans(self._rows(three)), [(1, 9), (12, 20)])

    def test_a_dip_at_an_edge_is_not_bridged(self) -> None:
        self.assertEqual(
            cs_glyphs.line_spans(self._rows([0] + [1] * 9 + [0, 0])), [(1, 10)]
        )

    def test_spans_under_8_rows_are_dropped(self) -> None:
        self.assertEqual(
            cs_glyphs.line_spans(self._rows([1] * 7 + [0] * 3 + [1] * 8)), [(10, 18)]
        )

    @staticmethod
    def _shares(profile: list[int]) -> list[np.ndarray]:
        """One 100-column mask whose row k lights profile[k] of its columns."""
        mask = np.zeros((len(profile), 100), bool)
        for row, lit in enumerate(profile):
            mask[row, :lit] = True
        return [mask]

    def test_a_bar_run_joins_its_line_across_upright_rows(self) -> None:
        # A bar font's top bars light whole rows, its uprights only a fifth to a third
        # of the brightest: the bars are a run under 8 rows, the uprights a dip past the
        # bridge, and the glyphs were cut in half. The rest of the line holds a one-row
        # dip, which is bridged first.
        top = [0] + [100] * 6 + [30] * 5
        rest = [80] * 4 + [30] + [40] * 8 + [100] * 3 + [0]
        self.assertEqual(cs_glyphs.line_spans(self._shares(top + rest)), [(1, 28)])

    def test_a_bar_run_below_its_line_joins_it_too(self) -> None:
        profile = [5] + [80] * 10 + [25] * 4 + [90] * 5 + [5]
        self.assertEqual(cs_glyphs.line_spans(self._shares(profile)), [(1, 20)])

    def test_a_short_run_past_a_blank_or_a_long_dip_stays_dropped(self) -> None:
        blank = [80] * 5 + [0] * 3 + [80] * 10
        far = [80] * 5 + [25] * 9 + [80] * 10
        self.assertEqual(cs_glyphs.line_spans(self._shares(blank)), [(8, 18)])
        self.assertEqual(cs_glyphs.line_spans(self._shares(far)), [(14, 24)])

    def test_two_full_lines_are_never_joined_across_upright_rows(self) -> None:
        profile = [80] * 9 + [25] * 4 + [80] * 9
        self.assertEqual(
            cs_glyphs.line_spans(self._shares(profile)), [(0, 9), (13, 22)]
        )

    def test_a_short_run_between_two_full_lines_joins_only_one(self) -> None:
        # Joined to both, it would merge two lines through it: it joins the neighbor
        # across the more inked dip, then the shorter, then the one above.
        tie = [80] * 9 + [25] * 4 + [80] * 4 + [25] * 4 + [80] * 9
        inked_below = [80] * 9 + [20] * 4 + [80] * 4 + [30] * 4 + [80] * 9
        shorter_below = [80] * 9 + [25] * 5 + [80] * 4 + [25] * 3 + [80] * 9
        spans = cs_glyphs.line_spans
        self.assertEqual(spans(self._shares(tie)), [(0, 17), (21, 30)])
        self.assertEqual(spans(self._shares(inked_below)), [(0, 9), (13, 30)])
        self.assertEqual(spans(self._shares(shorter_below)), [(0, 9), (14, 30)])

    def test_rows_under_035_of_the_max_are_off(self) -> None:
        masks = [np.zeros((10, 100), bool)]
        masks[0][:, :100] = True
        masks[0][9, 34:] = False  # 34 of 100 lit: under 0.35 of the max
        self.assertEqual(cs_glyphs.line_spans(masks), [(0, 9)])

    def test_no_ink_or_no_masks_has_no_lines(self) -> None:
        self.assertEqual(cs_glyphs.line_spans([np.zeros((10, 10), bool)]), [])
        self.assertEqual(cs_glyphs.line_spans([]), [])


class AlignShiftsTest(unittest.TestCase):
    def test_drift_of_0_6_and_11_px_is_recovered(self) -> None:
        masks = fx.masks_of([fx.render(["JUN 14 1997"], shift=s) for s in (0, 6, 11)])
        shifts = cs_glyphs.align_shifts(masks)
        self.assertEqual([s - shifts[0] for s in shifts], [0, 6, 11])
        aligned = [
            cs_glyphs.shift_mask(m, s) for m, s in zip(masks, shifts, strict=True)
        ]
        for other in aligned[1:]:
            np.testing.assert_array_equal(other, aligned[0])
        model = fx.clean_model()
        for row in fx.line_cells_of(aligned)[0]:
            text = cs_glyphs.decode_line(model, 1, row, lambda _t: True)
            self.assertEqual(text and text.strip(), "JUN 14 1997")

    def test_blank_masks_take_no_shift(self) -> None:
        self.assertEqual(cs_glyphs.align_shifts([np.zeros((4, 30), bool)] * 2), [0, 0])

    def test_no_masks(self) -> None:
        self.assertEqual(cs_glyphs.align_shifts([]), [])

    def test_shift_mask_moves_left_for_positive_lag_and_zero_fills(self) -> None:
        mask = np.array([[1, 2, 3, 4]])
        np.testing.assert_array_equal(cs_glyphs.shift_mask(mask, 1), [[2, 3, 4, 0]])
        np.testing.assert_array_equal(cs_glyphs.shift_mask(mask, -2), [[0, 0, 1, 2]])
        np.testing.assert_array_equal(cs_glyphs.shift_mask(mask, 0), mask)

    def test_shift_mask_past_the_width_is_all_zero(self) -> None:
        for lag in (7, -7):
            np.testing.assert_array_equal(
                cs_glyphs.shift_mask(np.ones((2, 5)), lag), np.zeros((2, 5))
            )


class PitchTest(unittest.TestCase):
    def test_takes_the_largest_aligned_pitch_not_its_half(self) -> None:
        # Bars every 30 px align at 15 too; the reader must take 30.
        mask = _bars(600, 30.0, 5.0)
        pitch = cs_glyphs.joint_pitch([mask], [(0, 12)])
        self.assertGreaterEqual(pitch, 29.5)
        self.assertLessEqual(pitch, 30.5)

    def test_reads_the_rendered_stamp_pitch_without_overshoot(self) -> None:
        # Lines of 8 and 11 glyphs still align within 0.9 of the best half a pixel past
        # the true pitch; the reader takes the peak of the near-best run, not its edge.
        masks = fx.masks_of([fx.render(["12:34:56", "JUN 14 1997"])])
        pitch = cs_glyphs.joint_pitch(masks, cs_glyphs.line_spans(masks))
        self.assertEqual(pitch, float(fx.PITCH))

    def test_reads_a_soft_stamp_drawn_between_whole_pixels(self) -> None:
        # Glyphs on a rounded 23.4 px grid, blurred: within a quarter pixel of the truth.
        texts = zip(fx.time_texts(40), fx.date_texts(40), strict=True)
        masks = fx.masks_of([fx.render_soft([t, d]) for t, d in texts])
        pitch = cs_glyphs.joint_pitch(masks, cs_glyphs.line_spans(masks))
        self.assertLessEqual(abs(pitch - fx.SOFT_PITCH), 0.25)

    def test_steps_are_quarter_pixels_inside_14_to_40(self) -> None:
        pitch = cs_glyphs.joint_pitch([_bars(900, 37.0, 3.0)], [(0, 12)])
        self.assertEqual(pitch * 4, int(pitch * 4))
        self.assertTrue(14.0 <= pitch <= 40.0)

    def test_a_line_without_glyphs_is_skipped_and_none_at_all_raises(self) -> None:
        mask = np.zeros((30, 600), bool)
        mask[:12] = _bars(600, 30.0, 5.0)
        pitch = cs_glyphs.joint_pitch([mask], [(0, 12), (15, 30)])
        self.assertLessEqual(abs(pitch - 30.0), 0.5)
        with self.assertRaises(ValueError):
            cs_glyphs.joint_pitch([mask], [(15, 30)])

    def test_glyph_centers_skip_thin_runs(self) -> None:
        # One-column runs and runs lit on one row only are not glyphs.
        mask = np.zeros((6, 20), bool)
        mask[:, 3] = True
        mask[0, 8:12] = True
        mask[:, 14:18] = True
        np.testing.assert_allclose(cs_glyphs.glyph_centers(mask), [15.5])


class PhaseAndCellsTest(unittest.TestCase):
    def test_phase_is_a_cell_left_edge_modulo_pitch(self) -> None:
        # Bars at 5 + 30 k have centers 5.5 + 30 k: cells start 15 px before each center.
        phase = cs_glyphs.line_phase([_bars(600, 30.0, 5.0)], (0, 12), 30.0)
        self.assertAlmostEqual(phase, (5.5 - 15.0) % 30.0, places=6)

    def test_phase_of_a_blank_line_raises(self) -> None:
        with self.assertRaises(ValueError):
            cs_glyphs.line_phase([np.zeros((12, 50), bool)], (0, 12), 23.0)

    def test_cells_keep_edge_cells_overlapping_by_half_a_pitch_zero_padded(
        self,
    ) -> None:
        mask = np.ones((10, 50), bool)
        # phase 6: cells start at -4, 6, 16, 26, 36, 46. The -4 cell overlaps by 6 of 10
        # (kept, 4 padded columns); the 46 cell by 4 (dropped).
        cells = cs_glyphs.line_cells(mask, (2, 8), 10.0, 6.0)
        self.assertEqual(cells.shape, (5, 6, 10))
        self.assertEqual(cells.dtype, np.float32)
        np.testing.assert_array_equal(cells[0][:, :4], 0)
        np.testing.assert_array_equal(cells[0][:, 4:], 1)
        np.testing.assert_array_equal(cells[1:], 1)

    def test_a_negative_or_large_phase_is_taken_modulo_pitch(self) -> None:
        mask = np.ones((4, 50), bool)
        base = cs_glyphs.line_cells(mask, (0, 4), 10.0, 6.0)
        for phase in (-4.0, 26.0):
            np.testing.assert_array_equal(
                cs_glyphs.line_cells(mask, (0, 4), 10.0, phase), base
            )

    def test_a_box_narrower_than_half_a_pitch_has_no_cells(self) -> None:
        cells = cs_glyphs.line_cells(np.ones((4, 4), bool), (0, 4), 10.0, 6.0)
        self.assertEqual(cells.shape, (0, 4, 10))

    def test_rendered_line_gives_one_cell_per_character(self) -> None:
        masks = fx.masks_of([fx.render(["JUN 14 1997"])])
        (row,) = fx.line_cells_of(masks)[0]
        self.assertEqual(fx.label_line(row, "JUN 14 1997") is not None, True)


if __name__ == "__main__":
    unittest.main()
