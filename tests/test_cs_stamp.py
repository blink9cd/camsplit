"""Tests for cs_stamp: camcorder date-stamp text parses to a date and a time, or to None."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, time
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_stamp  # noqa: E402 - import follows the sys.path bootstrap above

# A registered profile, never an @settings decorator: a fuzzing campaign that re-applies
# its own settings to each property is refused by Hypothesis on a decorated one.
# deadline=None: a per-example deadline measures machine load, not correctness.
settings.register_profile(
    "cs_stamp_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_stamp_properties")

CASES = [
    ("3:41:07PM\nJUN 14 1997", date(1997, 6, 14), time(15, 41, 7)),
    ("11:14:49PM AUG 5 2000", date(2000, 8, 5), time(23, 14, 49)),
    ("12:00:00AM JAN 1 1999", date(1999, 1, 1), time(0, 0, 0)),
    ("12:30 PM 14 JUN 1997", date(1997, 6, 14), time(12, 30, 0)),
    ("06/14/1997 18:02", date(1997, 6, 14), time(18, 2, 0)),
    ("14.06.1997 18:02:09", date(1997, 6, 14), time(18, 2, 9)),
    ("1997 6 14", date(1997, 6, 14), None),
    ("13/02/2001", date(2001, 2, 13), None),  # first field > 12: day-first
    ("JUN 14 199O", date(1990, 6, 14), None),  # OCR letter O inside a number
    ("SEP 2 2002", date(2002, 9, 2), None),
    ("random words", None, None),
    ("FEB 30 2000", None, None),  # impossible date
    ("JAN 1 1890", None, None),  # outside MIN_YEAR..MAX_YEAR
    ("25:61:00", None, None),  # impossible time
]

# Branches the cases above leave implicit, each pinned once.
EXTRA_CASES = [
    ("SEPT 2 2002", date(2002, 9, 2), None),  # the four-letter September
    ("12.13.2000", date(2000, 12, 13), None),  # second field > 12: month-first
    ("13:00PM JUN 14 1997", date(1997, 6, 14), None),  # a 12-hour clock past 12
    ("0:15AM", None, None),  # a 12-hour clock at hour 0
    ("7:05", None, time(7, 5, 0)),  # a clock alone
    # An impossible match is skipped for the next pattern's possible one.
    ("FEB 30 2000 14 JUN 1997", date(1997, 6, 14), None),
    # A time whose colon OCR dropped must not pair with a slash or dot date's year.
    ("06/14/1997 11 02", date(1997, 6, 14), None),
    ("14.06.1997 10 05", date(1997, 6, 14), None),
    # A clock never starts or ends inside a longer digit run.
    ("2019:30", None, None),
    ("1997.06.14", None, None),
    # Colons count toward a token's digit share, so 3:S1 repairs to 3:51.
    ("JUN 14 199O 3:S1:07PM", date(1990, 6, 14), time(15, 51, 7)),
    # OCR can read a space after a clock's separator.
    ("3:41: 30PM\nJUN 14 1997", date(1997, 6, 14), time(15, 41, 30)),
    ("7: 25: 40PM", None, time(19, 25, 40)),
    # OCR can insert whitespace before the seconds separator before AM/PM.
    ("2:39 :22PM", None, time(14, 39, 22)),
    ("2:42 :05AM", None, time(2, 42, 5)),
    ("12:05 :10PM", None, time(12, 5, 10)),
    ("12:05 :10AM", None, time(0, 5, 10)),
    ("11:19 :07PM", None, time(23, 19, 7)),
    ("2:39 : 22PM", None, time(14, 39, 22)),
    ("2:39  :22PM", None, time(14, 39, 22)),
    # Spaced trailing dots, invalid seconds, or wide gaps must not spoil HH:MM.
    ("12:30 .05", None, time(12, 30, 0)),
    ("12:30   .97", None, time(12, 30, 0)),
    ("10:15 :99", None, time(10, 15, 0)),
    ("10:15 . 20", None, time(10, 15, 0)),
    ("2:39      :22PM", None, time(2, 39, 0)),
]


class ParseStampTests(unittest.TestCase):
    def test_cases_parse_to_the_expected_parts(self) -> None:
        for text, day, clock in CASES + EXTRA_CASES:
            with self.subTest(text=text):
                self.assertEqual(
                    cs_stamp.parse_stamp(text), cs_stamp.StampParse(day, clock)
                )


class NormalizeTests(unittest.TestCase):
    def test_maps_ocr_letters_only_inside_mostly_digit_tokens(self) -> None:
        self.assertEqual(
            cs_stamp.normalize("sob 2o0o 1I:55 b8 L9"), "SOB 2000 11:55 88 19"
        )

    def test_keeps_the_whitespace_between_tokens(self) -> None:
        self.assertEqual(cs_stamp.normalize("a\n  b"), "A\n  B")


class CombineTests(unittest.TestCase):
    def test_returns_none_unless_both_parts_exist(self) -> None:
        for parsed in (
            cs_stamp.StampParse(None, None),
            cs_stamp.StampParse(date(2000, 1, 1), None),
            cs_stamp.StampParse(None, time(1, 2, 3)),
        ):
            with self.subTest(parsed=parsed):
                self.assertIsNone(cs_stamp.combine(parsed))

    def test_joins_a_day_and_a_clock(self) -> None:
        parsed = cs_stamp.StampParse(date(1997, 6, 14), time(15, 41, 7))
        self.assertEqual(cs_stamp.combine(parsed), datetime(1997, 6, 14, 15, 41, 7))


class ShowsSecondsTests(unittest.TestCase):
    def test_a_clock_with_its_seconds_shows_them(self) -> None:
        self.assertTrue(cs_stamp.shows_seconds("JUN 14 1997\n6:30:15"))

    def test_a_clock_without_seconds_shows_none(self) -> None:
        # It still parses, as second 0: only its text tells the two apart.
        self.assertIsNotNone(cs_stamp.parse_stamp("JUN 14 1997\n6:30").clock)
        self.assertFalse(cs_stamp.shows_seconds("JUN 14 1997\n6:30"))

    def test_no_clock_shows_no_seconds(self) -> None:
        for text in ("", "JUN 14 1997", "noise"):
            with self.subTest(text=text):
                self.assertFalse(cs_stamp.shows_seconds(text))

    def test_the_date_is_never_read_as_the_clock(self) -> None:
        # Blanked first, as parse_stamp blanks it, so 25.12.2020 lends no seconds.
        self.assertFalse(cs_stamp.shows_seconds("25.12.2020 6:30"))


class HasMeridiemTests(unittest.TestCase):
    def test_explicit_am_or_pm_returns_true(self) -> None:
        self.assertTrue(cs_stamp.has_meridiem("JUN 14 1997\n7:37PM"))
        self.assertTrue(cs_stamp.has_meridiem("JUN 14 1997\n7:37:05AM"))

    def test_bare_or_missing_clock_returns_false(self) -> None:
        for text in ("JUN 14 1997\n7:37", "JUN 14 1997", "noise", ""):
            with self.subTest(text=text):
                self.assertFalse(cs_stamp.has_meridiem(text))


class FuzzTests(unittest.TestCase):
    @given(st.text(max_size=80))
    def test_fuzz_shows_seconds(self, text: str) -> None:
        if cs_stamp.shows_seconds(text):
            self.assertIsNotNone(cs_stamp.parse_stamp(text).clock)

    @given(st.text(max_size=80))
    def test_fuzz_parse_stamp(self, text: str) -> None:
        parsed = cs_stamp.parse_stamp(text)
        if parsed.day is not None:
            self.assertTrue(cs_stamp.MIN_YEAR <= parsed.day.year <= cs_stamp.MAX_YEAR)

    # fuzz-explore: parse_stamp
    @given(
        st.datetimes(min_value=datetime(1970, 1, 1), max_value=datetime(2099, 12, 31))
    )
    def test_round_trip_camcorder_format(self, moment: datetime) -> None:
        moment = moment.replace(microsecond=0)
        hour12 = moment.hour % 12 or 12
        text = (
            f"{hour12}:{moment:%M:%S}{'AM' if moment.hour < 12 else 'PM'}\n"
            f"{moment:%b}".upper()
            + f" {moment.day} {moment.year}"
        )
        self.assertEqual(cs_stamp.combine(cs_stamp.parse_stamp(text)), moment)


if __name__ == "__main__":
    unittest.main()
