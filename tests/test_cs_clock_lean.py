"""The reader's lean-memory steps give exactly what the plain whole-stack forms give.

`_stacked_flags` and `_stacked_rows` hold every crop's stroke map, or mask, in one array,
the plain way; the reader's own lean forms must agree with them on generated crops, the
stamp on screen for part of the tape.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_bits  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_clock  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_clock_fallback  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_glyphs  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_locate  # noqa: E402 - on sys.path once _glyph_fixtures is imported

#: Crops drawn, and how many of the first show the stamp; the rest are plain sky.
CROPS = 24
SHOWN = 10


def _stacked_flags(grays: Sequence[np.ndarray]) -> list[bool]:
    """The on-screen flags the plain way: every stroke map stacked, then averaged."""
    strokes = [cs_locate.stroke_map(g) for g in grays]
    share = np.mean(strokes, axis=0)
    steady = share >= cs_locate.STEADY_MIN
    if not steady.any():
        steady = share >= cs_locate.RECUR_MIN
    if not steady.any():
        steady = cs_clock_fallback.window_steady(
            strokes, min_share=cs_locate.STEADY_MIN
        )
    return [
        cs_glyphs.on_screen(s, steady, max_lag=cs_glyphs.ALIGN_MAX_LAG) for s in strokes
    ]


def _stacked_rows(masks: Sequence[np.ndarray]) -> np.ndarray:
    """Each row's lit share over every mask, the plain way: the masks stacked."""
    return np.asarray(np.mean(np.stack(masks), axis=(0, 2)))


def _crops(shown: int) -> list[np.ndarray]:
    """CROPS two-line stamp crops, the stamp drawn on the first `shown`."""
    texts = fx.time_texts(CROPS)
    dates = fx.date_texts(CROPS)
    crops = [fx.render([t, d]) for t, d in zip(texts, dates, strict=True)]
    for k in range(shown, CROPS):
        crops[k] = np.full_like(crops[k], fx.BRIGHT)
    return crops


class OnScreenFlagsTest(unittest.TestCase):
    def test_flags_match_the_stacked_form(self) -> None:
        for shown in (CROPS, SHOWN, 3, 0):
            crops = _crops(shown)
            self.assertEqual(cs_clock.on_screen_flags(crops), _stacked_flags(crops))

    def test_flags_take_a_lazy_sequence(self) -> None:
        crops = _crops(SHOWN)
        lazy = cs_bits.Lazy(len(crops), crops.__getitem__)
        self.assertEqual(cs_clock.on_screen_flags(lazy), _stacked_flags(crops))

    def test_flags_keep_horizontally_shifted_stamp_crops(self) -> None:
        texts = fx.time_texts(12)
        dates = fx.date_texts(12)
        shifts = [0] * 8 + [6, 6, -6, -6]
        crops = [
            fx.render([t, d], shift=s)
            for t, d, s in zip(texts, dates, shifts, strict=True)
        ]
        self.assertEqual(cs_clock.on_screen_flags(crops), [True] * 12)


class LineRowsTest(unittest.TestCase):
    def test_spans_match_the_stacked_form_on_stamp_masks(self) -> None:
        masks = fx.masks_of(_crops(CROPS))
        np.testing.assert_array_equal(cs_glyphs.row_shares(masks), _stacked_rows(masks))

    @settings(max_examples=60)
    @given(
        st.integers(1, 6),
        st.integers(1, 9),
        st.integers(1, 9),
        st.integers(0, 2**32 - 1),
    )
    def test_row_shares_matches_the_rows_stacked(
        self, count: int, rows: int, cols: int, seed: int
    ) -> None:
        rng = np.random.default_rng(seed)
        masks = [rng.random((rows, cols)) > 0.6 for _ in range(count)]
        np.testing.assert_array_equal(cs_glyphs.row_shares(masks), _stacked_rows(masks))


if __name__ == "__main__":
    unittest.main()
