"""Tests for cs_clock's retraining rounds and its final decode, on generated stamp crops.

Every crop is drawn by _glyph_fixtures and read by a fake OCR that returns the text it is
told each line image shows, so no test needs tesseract.
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock  # noqa: E402 - on sys.path once _glyph_fixtures is imported
from cs_types import ClockReading  # noqa: E402 - on sys.path once _glyph_fixtures is imported


class FakeOcr:
    """Reads line image k as `texts[k]`."""

    def __init__(self, texts: Sequence[str]) -> None:
        self.texts = list(texts)

    def __call__(self, images: Sequence[np.ndarray]) -> list[str]:
        """The texts for the images, in order."""
        return self.texts[: len(images)]


def _read_dates(texts: Sequence[str]) -> tuple[tuple[ClockReading, ...], str]:
    """One-line date crops, two a second, each read by OCR as its own text."""
    crops = [fx.render([text]) for text in texts]
    times = [k / cs_clock.READ_FPS for k in range(len(texts))]
    return cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(texts))


class RetrainKeepsTrainedCharactersTest(unittest.TestCase):
    """A retrain that would leave a trained character without a template is not taken."""

    def test_a_character_on_too_few_agreeing_lines_keeps_the_previous_model(
        self,
    ) -> None:
        # The bootstrap sees the 5 on three lines (crops 3, 4, and 5), so it trains. Only
        # crops 3 and 4 agree with a neighbor (crop 5 holds a 3 seen once, so it is kept
        # as OCR read it), and two labels are too few: the retrained model has no 5.
        texts = ["JUN 14 1997"] * 3 + ["JUN 15 1997"] * 2 + ["JUN 15 1993"]
        readings, log = _read_dates(texts)
        days = [date(1997, 6, 14)] * 3 + [date(1997, 6, 15)] * 2 + [date(1993, 6, 15)]
        self.assertEqual([r.day for r in readings], days)
        self.assertIn("reader: templates, retrain rounds: 0", log)

    def test_a_character_on_no_agreeing_line_keeps_the_previous_model(self) -> None:
        # The 5 is on three lines that agree with no neighbor, so a retrain loses it.
        texts = ["JUN 14 1997"] * 3 + ["JUN 15 1997", "JUN 25 1997", "JUN 15 1996"]
        readings, log = _read_dates(texts)
        days = [14, 14, 14, 15, 25]
        self.assertEqual(
            [r.day for r in readings[:5]], [date(1997, 6, d) for d in days]
        )
        self.assertEqual(readings[5].day, date(1996, 6, 15))
        self.assertIn("reader: templates, retrain rounds: 0", log)

    def test_a_retrain_that_drifts_from_bootstrap_templates_is_rejected(self) -> None:
        texts = ["JUN 14 1997"] * 4 + ["JUN 15 1997"] * 4
        with mock.patch("cs_glyphs_verify.templates_anchored", return_value=False):
            readings, log = _read_dates(texts)
        self.assertEqual(
            [r.day for r in readings],
            [date(1997, 6, 14)] * 4 + [date(1997, 6, 15)] * 4,
        )
        self.assertIn("reader: templates, retrain rounds: 0", log)


#: A day-first tape in dotted dates. OCR misreads every 14.6.97, the only date that shows
#: the day comes first, so the OCR reads alone give no order; the decoded lines do.
_DMY_DATES = (" 4.6.97", "11.6.97", "12.6.97", "14.6.97")
_DMY_DAYS = (4, 11, 12, 14)
_PER_DATE = 3


class FinalOrderTest(unittest.TestCase):
    """The lines are decoded once more when the decoded texts show another date order."""

    texts: list[str]
    reads: list[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.texts = [text for text in _DMY_DATES for _ in range(_PER_DATE)]
        cls.reads = ["~" if text == "14.6.97" else text for text in cls.texts]

    def _read(self) -> tuple[ClockReading, ...]:
        crops = [fx.render([text]) for text in self.texts]
        times = [k / cs_clock.READ_FPS for k in range(len(crops))]
        readings, _ = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(self.reads))
        return readings

    def test_a_day_first_tape_reads_day_first(self) -> None:
        days = [date(1997, 6, d) for d in _DMY_DAYS for _ in range(_PER_DATE)]
        self.assertEqual([r.day for r in self._read()], days)

    def test_the_last_decode_runs_in_the_tape_order(self) -> None:
        orders: list[str] = []
        real = cs_clock.decode_all

        def spy(*args: object, **kwargs: object) -> list[list[str | None]]:
            orders.append(str(args[3]))
            return real(*args, **kwargs)  # type: ignore[arg-type]  # the spy passes through

        with mock.patch.object(cs_clock, "decode_all", spy):
            self._read()
        self.assertEqual(orders[0], "mdy")
        self.assertEqual(orders[-1], "dmy")


if __name__ == "__main__":
    unittest.main()
