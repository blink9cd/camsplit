"""Tests for cs_stamp's dotted M.D.YY dates, field order, month snapping, and line kinds.

Every stamp text here is invented, and each test class is one synthetic stamp case.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, time
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cs_stamp  # noqa: E402 - import follows the sys.path bootstrap above

# A registered profile, never an @settings decorator, as in test_cs_stamp.
settings.register_profile(
    "cs_stamp_dotted_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_stamp_dotted_properties")

# The last year a two-digit year can name: YY 69 is 2069.
_LAST_TWO_DIGIT_YEAR = 2069


def _day(text: str, order: cs_stamp.DateOrder = "mdy") -> date | None:
    """The day parse_stamp reads from `text`."""
    return cs_stamp.parse_stamp(text, order).day


class DottedFormTests(unittest.TestCase):
    """A right-aligned M.D.YY, space padded, read month first, never a clock."""

    def test_padded_dotted_dates_read_month_first(self) -> None:
        for text, want in (
            (" 6. 4.97", date(1997, 6, 4)),
            ("12. 4.97", date(1997, 12, 4)),
            (" 6.14.97", date(1997, 6, 14)),
            ("6 . 4 . 97", date(1997, 6, 4)),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    cs_stamp.parse_stamp(text), cs_stamp.StampParse(want, None)
                )

    def test_every_separator_reads(self) -> None:
        for sep in (".", "-", ",", "·", " · ", "- "):
            with self.subTest(sep=sep):
                self.assertEqual(_day(f"6{sep}14{sep}97"), date(1997, 6, 14))

    def test_a_dotted_date_is_never_a_clock(self) -> None:
        for text in (" 6. 4.97", "6.14.07", "12.30.97"):
            with self.subTest(text=text):
                self.assertIsNone(cs_stamp.parse_stamp(text).clock)
                self.assertIsNone(cs_stamp.parse_line(text, "time").clock)

    def test_refused_neighbors(self) -> None:
        # A digit, colon, or dot before; a digit, colon, or AM/PM after.
        for text in (
            "116.4.97",
            "5:6.14.97",
            ".6.14.97",
            "6.14.975",
            "6.14.97:",
            "6.14.07 PM",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    cs_stamp.parse_stamp(text), cs_stamp.StampParse(None, None)
                )

    def test_am_pm_on_the_next_line_does_not_refuse_the_date(self) -> None:
        self.assertEqual(_day("6.14.97\nPM 3:41"), date(1997, 6, 14))

    def test_two_spaces_around_a_separator_do_not_read(self) -> None:
        self.assertIsNone(_day("6  .14.97"))

    def test_the_four_digit_dot_form_keeps_its_day_first_reading(self) -> None:
        self.assertEqual(_day("05.06.1997"), date(1997, 6, 5))


class CenturyTests(unittest.TestCase):
    """YY 70 is 1970 and YY 69 is 2069."""

    def test_the_century_pivots_at_seventy(self) -> None:
        self.assertEqual(_day("1.1.70"), date(1970, 1, 1))
        self.assertEqual(_day("12.31.69"), date(2069, 12, 31))
        self.assertEqual(_day("2.3.00"), date(2000, 2, 3))


class FieldOrderTests(unittest.TestCase):
    """One tape-wide order, which ambiguous readings follow."""

    def test_a_second_field_over_twelve_makes_the_tape_month_first(self) -> None:
        texts = ["6.14.97", "6.5.97", "6.5.97", "noise"]
        order = cs_stamp.tape_order(texts)
        self.assertEqual(order, "mdy")
        self.assertEqual(_day("6.5.97", order), date(1997, 6, 5))

    def test_a_first_field_over_twelve_makes_the_tape_day_first(self) -> None:
        order = cs_stamp.tape_order(["14.6.97", "5.6.97"])
        self.assertEqual(order, "dmy")
        self.assertEqual(_day("5.6.97", order), date(1997, 6, 5))

    def test_contradicting_or_absent_evidence_stays_month_first(self) -> None:
        self.assertEqual(cs_stamp.tape_order(["14.6.97", "6.14.97"]), "mdy")
        self.assertEqual(cs_stamp.tape_order(["5.6.97", "JUN 14 1997"]), "mdy")
        self.assertEqual(cs_stamp.tape_order([]), "mdy")

    def test_a_reading_with_one_field_over_twelve_takes_its_only_order(self) -> None:
        self.assertEqual(_day("14.6.97", "mdy"), date(1997, 6, 14))
        self.assertEqual(_day("6.14.97", "dmy"), date(1997, 6, 14))

    def test_both_fields_over_twelve_is_no_date(self) -> None:
        self.assertIsNone(_day("13.14.97"))

    def test_an_impossible_reading_is_no_evidence(self) -> None:
        # A misread, or a dotted 24-hour clock, is a date in neither order.
        for misread in ("13.14.97", "14.36.97", "13.45.20"):
            with self.subTest(misread=misread):
                texts = ["14.6.97", "5.6.97", misread]
                self.assertEqual(cs_stamp.tape_order(texts), "dmy")


class ClockLineTests(unittest.TestCase):
    """One- and two-digit hours both parse; dotted clocks need AM/PM."""

    def test_one_and_two_digit_hours(self) -> None:
        for text, want in (
            ("3:41:07PM", time(15, 41, 7)),
            ("11:41:07PM", time(23, 41, 7)),
            ("3.41PM", time(15, 41)),
            ("11.41 AM", time(11, 41)),
        ):
            with self.subTest(text=text):
                self.assertEqual(cs_stamp.parse_line(text, "time").clock, want)

    def test_a_dotted_clock_without_am_pm_or_with_three_fields_is_refused(self) -> None:
        for text in ("3.41", "3.41.07PM", "11.41.07 AM"):
            with self.subTest(text=text):
                self.assertIsNone(cs_stamp.parse_line(text, "time").clock)

    def test_a_three_field_clock_with_a_colon_and_am_pm_reads(self) -> None:
        for text in ("3:41.07PM", "3.41:07PM"):
            with self.subTest(text=text):
                self.assertEqual(
                    cs_stamp.parse_line(text, "time").clock, time(15, 41, 7)
                )

    def test_a_dotted_clock_inside_a_dotted_run_is_refused(self) -> None:
        # The tail of " 6. 4.07" or "6-4.07" is a date's day and year, not a clock.
        for text in (" 6. 4.07PM", "6-4.07PM", "6 - 4.07PM"):
            with self.subTest(text=text):
                self.assertIsNone(cs_stamp.parse_line(text, "time").clock)
                self.assertIsNone(cs_stamp.parse_stamp(text).clock)

    def test_a_colon_clock_after_a_dotted_run_still_reads(self) -> None:
        self.assertEqual(cs_stamp.parse_line("6-4:07PM", "time").clock, time(16, 7))


class LineKindTests(unittest.TestCase):
    """A date line is never searched for a clock, nor a time line for a date."""

    def test_a_date_line_ignores_its_clock(self) -> None:
        got = cs_stamp.parse_line("3:41:07PM JUN 14 1997", "date")
        self.assertEqual(got, cs_stamp.StampParse(date(1997, 6, 14), None))

    def test_a_time_line_ignores_its_date(self) -> None:
        got = cs_stamp.parse_line("3:41:07PM JUN 14 1997", "time")
        self.assertEqual(got, cs_stamp.StampParse(None, time(15, 41, 7)))

    def test_a_date_line_takes_the_tape_order(self) -> None:
        got = cs_stamp.parse_line("5.6.97", "date", "dmy")
        self.assertEqual(got.day, date(1997, 6, 5))


class MonthSnapTests(unittest.TestCase):
    """A month one substitution away snaps; one near two months does not."""

    def test_one_substitution_snaps_to_the_only_month(self) -> None:
        for text, want in (
            ("BEC 25 1997", date(1997, 12, 25)),
            ("8EC 25 1997", date(1997, 12, 25)),
            ("0CT 5 1997", date(1997, 10, 5)),
            ("JUN 14 1997", date(1997, 6, 14)),
            ("MAR 3 1997", date(1997, 3, 3)),
        ):
            with self.subTest(text=text):
                self.assertEqual(_day(text), want)

    def test_a_token_near_two_months_stays_unparsed(self) -> None:
        self.assertIsNone(_day("JUX 4 1997"))  # JUN and JUL

    def test_two_substitutions_do_not_snap(self) -> None:
        self.assertIsNone(_day("BEG 25 1997"))

    def test_snap_maps_digits_to_letters(self) -> None:
        self.assertEqual(cs_stamp.snap_months("8EC 1UL 6.14.97"), "DEC JUL 6.14.97")

    def test_tokens_without_a_letter_or_of_other_lengths_are_kept(self) -> None:
        self.assertEqual(cs_stamp.snap_months("123 BE 8ECC"), "123 BE 8ECC")


# Separators a dotted date may use, and the pieces a stamp line is built from.
_SEPARATORS = (".", "-", ",", "\u00b7")
_STAMP_PIECES = (
    *"0123456789",
    *_SEPARATORS,
    " ",
    ":",
    "AM",
    "PM",
    *"JAN FEB MAR APR MAY JUN JUL AUG SEP SEPT OCT NOV DEC".split(),
    "8EC",
    "0CT",
    "1UL",
    "5EP",
    "JU6",
    "N0V",
)
_STAMP_TEXT = st.lists(st.sampled_from(_STAMP_PIECES), max_size=24).map("".join)
_TWO_DIGIT_YEAR_DAYS = st.dates(
    min_value=date(1970, 1, 1), max_value=date(_LAST_TWO_DIGIT_YEAR, 12, 31)
)


def _kind(name: str) -> cs_stamp.LineKind:
    """The LineKind a drawn name stands for."""
    return "date" if name == "date" else "time"


def _order(name: str) -> cs_stamp.DateOrder:
    """The DateOrder a drawn name stands for."""
    return "mdy" if name == "mdy" else "dmy"


class FuzzTests(unittest.TestCase):
    @given(
        st.one_of(_STAMP_TEXT, st.text(max_size=80)),
        st.sampled_from(("date", "time")),
        st.sampled_from(("mdy", "dmy")),
    )
    def test_fuzz_parse_line(self, text: str, kind: str, order: str) -> None:
        line_kind, tape = _kind(kind), _order(order)
        line = cs_stamp.parse_line(text, line_kind, tape)
        # A line of one kind never holds the other kind's half.
        if line_kind == "date":
            self.assertIsNone(line.clock)
        else:
            self.assertIsNone(line.day)
        for parsed in (line, cs_stamp.parse_stamp(text, tape)):
            if parsed.day is not None:
                self.assertTrue(
                    cs_stamp.MIN_YEAR <= parsed.day.year <= cs_stamp.MAX_YEAR
                )

    @given(st.lists(st.one_of(_STAMP_TEXT, st.text(max_size=20)), max_size=5))
    def test_tape_order_never_raises(self, texts: list[str]) -> None:
        self.assertIn(cs_stamp.tape_order(texts), ("mdy", "dmy"))

    @given(_TWO_DIGIT_YEAR_DAYS, st.sampled_from(_SEPARATORS))
    def test_round_trip_dotted_form(self, day: date, sep: str) -> None:
        text = f"{day.month:2d}{sep}{day.day:2d}{sep}{day.year % 100:02d}"
        self.assertEqual(cs_stamp.parse_line(text, "date").day, day)

    @given(_TWO_DIGIT_YEAR_DAYS, st.sampled_from(_SEPARATORS))
    def test_round_trip_day_first_dotted_form(self, day: date, sep: str) -> None:
        text = f"{day.day:2d}{sep}{day.month:2d}{sep}{day.year % 100:02d}"
        self.assertEqual(cs_stamp.parse_line(text, "date", "dmy").day, day)


if __name__ == "__main__":
    unittest.main()
