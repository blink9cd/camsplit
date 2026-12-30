"""Tests for cs_compile_cards: date cards, corner overlays, and FFMETADATA1 chapters."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import cs_compile_cards  # noqa: E402 - import follows the sys.path bootstrap above
from cs_compile_cards import ChapterSpec  # noqa: E402 - same bootstrap


class FormatDateTests(unittest.TestCase):
    def test_formats_iso_day_into_human_label(self) -> None:
        self.assertEqual(
            cs_compile_cards.format_day_label("1994-12-25"), "December 25, 1994"
        )
        self.assertEqual(
            cs_compile_cards.format_day_label("1995-01-05"), "January 5, 1995"
        )

    def test_invalid_day_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cs_compile_cards.format_day_label("not-a-date")


class DateCardRenderTests(unittest.TestCase):
    def test_renders_rgb_array_with_expected_shape_and_non_uniform_pixels(self) -> None:
        frame = cs_compile_cards.render_date_card_rgb("1994-12-25", 320, 240)
        self.assertEqual(frame.shape, (240, 320, 3))
        self.assertEqual(frame.dtype, np.uint8)
        # Background is dark, text is bright: max must exceed min significantly.
        self.assertGreater(int(frame.max()) - int(frame.min()), 100)

    def test_renders_png_bytes_that_decode_cleanly(self) -> None:
        payload = cs_compile_cards.render_date_card_png("1994-12-25", 720, 480)
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
        decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(decoded)
        assert decoded is not None
        self.assertEqual(decoded.shape, (480, 720, 3))

    def test_small_dimensions_still_render_cleanly(self) -> None:
        frame = cs_compile_cards.render_date_card_rgb("1994-12-25", 160, 120)
        self.assertEqual(frame.shape, (120, 160, 3))
        # Very narrow width forces _fit_scale to shrink the text scale.
        narrow = cs_compile_cards.render_date_card_rgb("1994-12-25", 48, 240)
        self.assertEqual(narrow.shape, (240, 48, 3))

    def test_non_positive_dimensions_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cs_compile_cards.render_date_card_rgb("1994-12-25", 0, 120)
        with self.assertRaises(ValueError):
            cs_compile_cards.render_date_card_rgb("1994-12-25", 160, -10)

    def test_oversized_dimensions_raise_value_error(self) -> None:
        too_big = cs_compile_cards.MAX_CARD_DIMENSION + 1
        with self.assertRaises(ValueError):
            cs_compile_cards.render_date_card_rgb("1994-12-25", too_big, 480)
        with self.assertRaises(ValueError):
            cs_compile_cards.render_date_card_rgb("1994-12-25", 720, too_big)
        with self.assertRaises(ValueError):
            cs_compile_cards.render_corner_date_rgba("1994-12-25", too_big, 480)

    def test_m1_accent_rule_clears_descenders_and_secondary_text(self) -> None:
        # "July 15, 1999" contains descenders 'y' and ','.
        frame = cs_compile_cards.render_date_card_rgb("1999-07-15", 640, 480)
        bg = np.array(cs_compile_cards._BG_RGB, dtype=np.uint8)
        # Identify rows containing accent-blue pixels (B channel dominates R channel).
        accent_mask = (frame[:, :, 2].astype(int) - frame[:, :, 0].astype(int)) > 40
        accent_rows = np.where(accent_mask.any(axis=1))[0]
        self.assertGreater(len(accent_rows), 0)
        rule_top = int(accent_rows.min())
        rule_bot = int(accent_rows.max())
        # Rows immediately above and below the accent rule must be pure background
        # (no descender pixels touching or crossing the accent rule).
        self.assertTrue(
            np.array_equal(frame[rule_top - 2], np.broadcast_to(bg, (640, 3)))
        )
        self.assertTrue(
            np.array_equal(frame[rule_bot + 2], np.broadcast_to(bg, (640, 3)))
        )


class CornerDateRenderTests(unittest.TestCase):
    def test_renders_rgba_array_with_transparent_top_and_opaque_bottom_left(
        self,
    ) -> None:
        overlay = cs_compile_cards.render_corner_date_rgba("1994-12-25", 320, 240)
        self.assertEqual(overlay.shape, (240, 320, 4))
        self.assertEqual(overlay.dtype, np.uint8)
        # Top-right corner must remain fully transparent.
        self.assertEqual(int(overlay[0, -1, 3]), 0)
        # Bottom-left quadrant must contain non-zero alpha pixels.
        self.assertGreater(int(overlay[160:, :240, 3].max()), 0)

    def test_renders_corner_png_with_alpha_channel(self) -> None:
        payload = cs_compile_cards.render_corner_date_png("1994-12-25", 320, 240)
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
        decoded = cv2.imdecode(
            np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_UNCHANGED
        )
        self.assertIsNotNone(decoded)
        assert decoded is not None
        self.assertEqual(decoded.shape, (240, 320, 4))

    def test_corner_non_positive_dimensions_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cs_compile_cards.render_corner_date_rgba("1994-12-25", 0, 240)


class ChapterMetadataTests(unittest.TestCase):
    def test_builds_cumulative_millisecond_chapters_without_drift(self) -> None:
        chapters = cs_compile_cards.build_chapters(
            [
                ("1994-12-25 — Morning", 2.002 + 10.333),
                ("1994-12-25 — Afternoon", 5.667),
            ]
        )
        self.assertEqual(
            chapters,
            (
                ChapterSpec(0, 12335, "1994-12-25 — Morning"),
                ChapterSpec(12335, 18002, "1994-12-25 — Afternoon"),
            ),
        )

    def test_tiny_duration_still_advances_end_ms_by_one(self) -> None:
        chapters = cs_compile_cards.build_chapters([("Tiny", 0.0001)])
        self.assertEqual(chapters, (ChapterSpec(0, 1, "Tiny"),))

    def test_negative_duration_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cs_compile_cards.build_chapters([("Bad", -1.0)])

    def test_escapes_ffmetadata_special_characters(self) -> None:
        text = cs_compile_cards.ffmetadata_text(
            [ChapterSpec(0, 1500, "A=B;C#D\\E\nF\rG")]
        )
        self.assertTrue(text.startswith(";FFMETADATA1\n"))
        self.assertIn("START=0\n", text)
        self.assertIn("END=1500\n", text)
        self.assertIn("title=A\\=B\\;C\\#D\\\\E\\\nF\\rG\n", text)


if __name__ == "__main__":
    unittest.main()
