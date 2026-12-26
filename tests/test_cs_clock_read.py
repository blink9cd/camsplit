"""Tests for cs_clock's pure reader, `read_crops`, on generated stamp crops with a fake OCR.

Every crop is drawn by _glyph_fixtures; the fake OCR stands in for tesseract and returns
the text it is told each line image shows, so no test needs a real OCR. The synthetic
stamp cases time over date, stamp switched off, and too few labels (the tesseract
fallback) each have a test class here.
"""

from __future__ import annotations

import re
import sys
import unittest
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _glyph_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cs_clock  # noqa: E402 - on sys.path once _glyph_fixtures is imported
import cs_synth  # noqa: E402 - on sys.path once _glyph_fixtures is imported
from cs_types import ClockReading  # noqa: E402 - on sys.path once _glyph_fixtures is imported

#: The stamp's first moment, and the crops drawn: two a second, for this many seconds.
START = datetime(1997, 6, 14, 15, 41, 7)
SECONDS = 20
#: A flat dark picture: no stroke anywhere, so no crop of it shows a stamp.
DARK = 40


def _moments(seconds: int = SECONDS) -> list[tuple[float, datetime]]:
    """Each crop's (t, the moment its stamp shows): the clock ticks once a second.

    Twenty seconds or more show every digit on enough crops to train its template.
    """
    times = [k / cs_clock.READ_FPS for k in range(int(seconds * cs_clock.READ_FPS))]
    return [(t, START + timedelta(seconds=int(t))) for t in times]


def _stamp_crops(
    moments: Sequence[tuple[float, datetime]], shown: int | None = None
) -> tuple[list[float], list[np.ndarray], list[tuple[str, str]]]:
    """Two-line crops, time over date, the stamp drawn on the first `shown` (all for None).

    Returns the times, the crops, and the lines each crop with the stamp shows.
    """
    lines = [cs_synth.stamp_lines(moment) for _, moment in moments]
    width = max(len(a) for a, _ in lines) + 2
    crops = [fx.render(list(pair), width_cells=width) for pair in lines]
    count = len(crops) if shown is None else shown
    for k in range(count, len(crops)):
        crops[k] = np.full_like(crops[k], fx.BRIGHT)
    return [t for t, _ in moments], crops, lines[:count]


class FakeOcr:
    """Reads line image k as `texts[k]`, and records how many images it was given."""

    def __init__(self, texts: Sequence[str]) -> None:
        self.texts = list(texts)
        self.calls: list[int] = []

    def __call__(self, images: Sequence[np.ndarray]) -> list[str]:
        """The texts for the images, in order."""
        self.calls.append(len(images))
        return self.texts[: len(images)]


def _flat(lines: Sequence[tuple[str, ...]]) -> list[str]:
    """Each crop's lines, top to bottom, crop after crop: the order OCR is given them."""
    return [text for pair in lines for text in pair]


class TimeOverDateTest(unittest.TestCase):
    """Two lines, time over date: kinds time then date, full stamps advance 1 s per s."""

    moments: list[tuple[float, datetime]]
    ocr: FakeOcr
    readings: tuple[ClockReading, ...]
    log: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.moments = _moments()
        times, crops, lines = _stamp_crops(cls.moments)
        cls.ocr = FakeOcr(_flat(lines))
        cls.readings, cls.log = cs_clock.read_crops(times, crops, fx.LEVEL, cls.ocr)

    def test_one_reading_per_crop_at_its_time(self) -> None:
        self.assertEqual([r.t for r in self.readings], [t for t, _ in self.moments])

    def test_every_crop_reads_its_full_stamp(self) -> None:
        self.assertEqual([r.stamp for r in self.readings], [m for _, m in self.moments])
        self.assertTrue(all(r.day == START.date() for r in self.readings))

    def test_the_text_is_the_decoded_lines_time_over_date(self) -> None:
        self.assertEqual(self.readings[0].text, "3:41:07PM\nJUN 14 1997")

    def test_each_line_is_read_once_by_ocr(self) -> None:
        self.assertEqual(self.ocr.calls, [2 * len(self.moments)])

    def test_the_log_says_the_templates_read_it(self) -> None:
        self.assertIn("reader: templates", self.log)
        self.assertIn("line kinds: time, date", self.log)


class RareCharacterTest(unittest.TestCase):
    """A character on too few crops for a template keeps its lines' tesseract reads."""

    def test_lines_holding_an_untrained_digit_read_as_tesseract_read_them(self) -> None:
        # Fifteen seconds from :07 show a 5 and a 6 on two crops each: too few for a
        # template, so their lines would decode as a lookalike digit.
        moments = _moments(15)
        times, crops, lines = _stamp_crops(moments)
        readings, log = cs_clock.read_crops(
            times, crops, fx.LEVEL, FakeOcr(_flat(lines))
        )
        self.assertEqual([r.stamp for r in readings], [m for _, m in moments])
        self.assertIn("untrained characters: 2", log)
        self.assertIn("lines kept as tesseract read them: 4", log)

    def test_purity_dropped_character_is_pinned_from_bootstrap_reads(self) -> None:
        # Ten crops show "JUN 14 1997" and three visually identical crops are OCR'd as
        # "JUN 16 1997". '6' has 3 labels (so untrained() is empty), yet k-means merges
        # all 13 cells into one '4' cluster (10/13 = 77% >= CLUSTER_MIN_PURITY) and drops
        # '6'. Pinning must still preserve those three bootstrap reads.
        base = fx.render(["JUN 14 1997"])
        crops = [base] * 13
        times = [k / cs_clock.READ_FPS for k in range(len(crops))]
        reads = ["JUN 14 1997"] * 10 + ["JUN 16 1997"] * 3
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(reads))
        self.assertEqual([r.day for r in readings[:10]], [date(1997, 6, 14)] * 10)
        self.assertEqual([r.day for r in readings[10:]], [date(1997, 6, 16)] * 3)
        self.assertIn("untrained characters: 1", log)
        self.assertIn("lines kept as tesseract read them: 3", log)


#: The characters a stamp is drawn in: one standing alone in a list would leak stamp text.
_ALPHABET = cs_clock.OCR_WHITELIST.replace(" ", "")


def _listed_alone(log: str) -> list[str]:
    """The stamp characters the log holds as a lone list item, as in "(5, 6)"."""
    found = []
    for ch in _ALPHABET:
        alone = rf"[(,]\s*{re.escape(ch)}(?!\w)|(?<!\w){re.escape(ch)}\s*[,)]"
        if re.search(alone, log):
            found.append(ch)
    return found


class ClockLogPrivacyTest(unittest.TestCase):
    """clock.log holds counts and reasons only: never any stamp text."""

    def _assert_no_text(self, texts: Sequence[str], log: str) -> None:
        for text in {t for t in texts if t.strip()}:
            self.assertNotIn(text.strip(), log)
        self.assertEqual(_listed_alone(log), [])

    def test_the_template_reader_logs_no_line_text_and_no_character(self) -> None:
        # Fifteen seconds leave a 5 and a 6 untrained, so the log has characters to name.
        times, crops, lines = _stamp_crops(_moments(15))
        reads = _flat(lines)
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(reads))
        decoded = [line for r in readings for line in r.text.split("\n")]
        self.assertIn("reader: templates", log)
        self._assert_no_text(reads + decoded, log)

    def test_the_fallback_logs_no_line_text(self) -> None:
        # One crop's read parses: too few labels, so its read becomes its reading.
        times, crops, lines = _stamp_crops(_moments()[:6])
        reads = ["~"] * (2 * len(lines))
        reads[0:2] = lines[0]
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(reads))
        self.assertIn("reader: tesseract fallback", log)
        self._assert_no_text(reads + [r.text for r in readings], log)

    def test_a_tape_with_every_character_trained_logs_no_empty_list(self) -> None:
        times, crops, lines = _stamp_crops(_moments())
        _, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(_flat(lines)))
        self.assertIn("untrained characters: 0", log)
        self.assertNotIn("()", log)
        self.assertNotIn(": )", log)


class StampSwitchedOffTest(unittest.TestCase):
    """Stamp switched off: no reading where it is off, and no false parse anywhere."""

    def test_crops_without_the_stamp_read_nothing(self) -> None:
        # Thirty seconds on, then ten off: every digit is still shown often enough.
        moments = _moments(40)
        shown = 60
        times, crops, lines = _stamp_crops(moments, shown=shown)
        ocr = FakeOcr(_flat(lines))
        readings, _ = cs_clock.read_crops(times, crops, fx.LEVEL, ocr)
        self.assertEqual(ocr.calls, [2 * shown])
        for reading, (_, moment) in zip(readings[:shown], moments, strict=False):
            self.assertEqual(reading.stamp, moment)
        for reading in readings[shown:]:
            self.assertEqual(
                (reading.stamp, reading.day, reading.text), (None, None, "")
            )

    def test_a_tape_with_the_stamp_off_throughout_runs_no_ocr(self) -> None:
        crops = [np.full((60, 200), DARK, np.uint8) for _ in range(6)]
        ocr = FakeOcr([])
        readings, log = cs_clock.read_crops([0.0] * 6, crops, 175.0, ocr)
        self.assertEqual(ocr.calls, [])
        self.assertEqual(
            {(r.stamp, r.day, r.text) for r in readings}, {(None, None, "")}
        )
        self.assertIn("no crop shows the stamp", log)


class TooFewLabelsTest(unittest.TestCase):
    """Garbled font, too few labels: the tesseract reads are the readings, and it is logged."""

    def test_unreadable_reads_fall_back_and_are_reported(self) -> None:
        times, crops, lines = _stamp_crops(_moments()[:6])
        ocr = FakeOcr(["~ ~"] * (2 * len(lines)))
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, ocr)
        self.assertTrue(all(r.stamp is None and r.day is None for r in readings))
        self.assertEqual(readings[0].text, "~ ~\n~ ~")
        self.assertIn("reader: tesseract fallback, too few labels: no line parses", log)

    def test_one_parsing_read_is_too_few_and_its_reading_stays(self) -> None:
        moments = _moments()[:6]
        times, crops, lines = _stamp_crops(moments)
        reads = ["~"] * (2 * len(lines))
        reads[0:2] = lines[0]
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(reads))
        self.assertEqual(readings[0].stamp, moments[0][1])
        self.assertTrue(all(r.stamp is None for r in readings[1:]))
        self.assertIn("too few labels: line 1 (time), line 2 (date)", log)


class ReadCropsEdgeTest(unittest.TestCase):
    def test_no_crops_give_no_readings(self) -> None:
        readings, log = cs_clock.read_crops([], [], 175.0, FakeOcr([]))
        self.assertEqual(readings, ())
        self.assertIn("crops: 0", log)

    def test_a_level_nothing_is_inked_at_finds_no_lines(self) -> None:
        times, crops, _ = _stamp_crops(_moments()[:4])
        ocr = FakeOcr([])
        readings, log = cs_clock.read_crops(times, crops, 400.0, ocr)
        self.assertEqual(ocr.calls, [])
        self.assertTrue(all(r.text == "" for r in readings))
        self.assertIn("no text line in the stamp", log)

    def test_no_neighbor_agreeing_keeps_the_first_model(self) -> None:
        # Three dates, each a different day, so no line agrees with a neighbor; every
        # character is still on three lines, so the templates train.
        days = (11, 19, 17)
        texts = [f"JUN {day} 1997" for day in days]
        crops = [fx.render([text]) for text in texts]
        readings, log = cs_clock.read_crops(
            [0.0, 0.5, 1.0], crops, fx.LEVEL, FakeOcr(texts)
        )
        self.assertEqual([r.day for r in readings], [date(1997, 6, d) for d in days])
        self.assertTrue(all(r.stamp is None for r in readings))
        self.assertIn("reader: templates, retrain rounds: 0", log)

    def test_a_line_that_never_parses_reads_as_nothing(self) -> None:
        moments = _moments()
        times, crops, lines = _stamp_crops(moments)
        reads = _flat([(a, "~") for a, _ in lines])
        readings, log = cs_clock.read_crops(times, crops, fx.LEVEL, FakeOcr(reads))
        self.assertIn("line kinds: time, none", log)
        self.assertEqual(readings[0].text, "3:41:07PM\n")
        self.assertTrue(all(r.day is None and r.stamp is None for r in readings))


class StampLayoutTest(unittest.TestCase):
    def test_a_line_with_no_glyph_is_left_out(self) -> None:
        mask = fx.masks_of([fx.render(["JUN 14 1997"])])[0]
        line = np.zeros((14, mask.shape[1]), bool)
        # A shallow diagonal: every row lit, but no column holds two lit rows.
        for row in range(line.shape[0]):
            line[row, row * 20 : row * 20 + 20] = True
        stacked = np.vstack([mask, np.zeros((6, mask.shape[1]), bool), line])
        layout = cs_clock.stamp_layout([stacked])
        assert layout is not None
        self.assertEqual(len(layout.spans), 1)
        self.assertEqual(len(layout.phases), 1)


if __name__ == "__main__":
    unittest.main()
