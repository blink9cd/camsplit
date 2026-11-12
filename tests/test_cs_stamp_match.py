"""Tests for cs_stamp.line_match: the first parsing substring of a stamp line and its span.

Every stamp text here is invented.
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
    "cs_stamp_match_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cs_stamp_match_properties")

_STAMP_PIECES = (
    *"0123456789",
    *".-,·",
    " ",
    ":",
    "AM",
    "PM",
    *"JAN FEB MAR APR MAY JUN JUL AUG SEP SEPT OCT NOV DEC".split(),
    "8EC",
    "0CT",
    "1UL",
    "5EP",
    "ß",
)
_STAMP_TEXT = st.lists(st.sampled_from(_STAMP_PIECES), max_size=24).map("".join)


def _span_text(
    text: str, kind: cs_stamp.LineKind, *, full_clock: bool = False
) -> str | None:
    """The substring of `text` that line_match reports, or None when nothing matched."""
    found = cs_stamp.line_match(text, kind, full_clock=full_clock)
    if found is None:
        return None
    start, end = found[1]
    return text[start:end]


class DateMatchTests(unittest.TestCase):
    def test_a_date_and_its_span(self) -> None:
        got = cs_stamp.line_match("  JUN 14 1997  ", "date")
        self.assertEqual(got, (cs_stamp.StampParse(date(1997, 6, 14), None), (2, 13)))

    def test_a_dotted_date_takes_the_order(self) -> None:
        got = cs_stamp.line_match("x 5.6.97", "date", "dmy")
        self.assertEqual(got, (cs_stamp.StampParse(date(1997, 6, 5), None), (2, 8)))

    def test_no_date_is_none(self) -> None:
        self.assertIsNone(cs_stamp.line_match("3:41:07PM", "date"))

    def test_a_snapped_month_keeps_the_input_span(self) -> None:
        self.assertEqual(_span_text("ab 8EC 25 1997", "date"), "8EC 25 1997")


class TimeMatchTests(unittest.TestCase):
    def test_a_clock_and_its_span(self) -> None:
        got = cs_stamp.line_match("> 3:41:07 PM <", "time")
        self.assertEqual(got, (cs_stamp.StampParse(None, time(15, 41, 7)), (2, 12)))

    def test_the_span_ends_at_the_last_field(self) -> None:
        self.assertEqual(_span_text(" 3:41  x", "time"), "3:41")

    def test_an_impossible_clock_is_skipped(self) -> None:
        self.assertEqual(_span_text("13:41PM 3:41PM", "time"), "3:41PM")

    def test_no_clock_is_none(self) -> None:
        self.assertIsNone(cs_stamp.line_match("JUN 14 1997", "time"))

    def test_a_full_clock_needs_seconds_and_am_pm(self) -> None:
        for text in ("3:41PM", "3:41:07", "15:41:07"):
            with self.subTest(text=text):
                self.assertIsNone(cs_stamp.line_match(text, "time", full_clock=True))

    def test_a_full_clock_skips_a_partial_one(self) -> None:
        got = cs_stamp.line_match("3:41 3:41:07PM", "time", full_clock=True)
        self.assertEqual(got, (cs_stamp.StampParse(None, time(15, 41, 7)), (5, 14)))

    def test_full_clock_does_not_restrict_a_date(self) -> None:
        self.assertEqual(
            _span_text("5.6.97", "date", full_clock=True),
            "5.6.97",
        )


class SpanAlignmentTests(unittest.TestCase):
    def test_ocr_letters_keep_their_positions(self) -> None:
        self.assertEqual(_span_text("ZZ I:4O:07PM", "time"), "I:4O:07PM")

    def test_a_letter_that_uppercases_to_two_keeps_its_position(self) -> None:
        # "ß".upper() is "SS": the span must still index the input.
        self.assertEqual(_span_text("ßß 3:41PM", "time"), "3:41PM")
        self.assertEqual(len(cs_stamp.normalize("ßß 3:41PM")), len("ßß 3:41PM"))


class FuzzTests(unittest.TestCase):
    # fuzz-explore: line_match
    @given(
        st.one_of(_STAMP_TEXT, st.text(max_size=60)),
        st.sampled_from(("date", "time")),
        st.sampled_from(("mdy", "dmy")),
        st.booleans(),
    )
    def test_fuzz_line_match(
        self, text: str, kind: str, order: str, full_clock: bool
    ) -> None:
        line_kind: cs_stamp.LineKind = "date" if kind == "date" else "time"
        tape: cs_stamp.DateOrder = "mdy" if order == "mdy" else "dmy"
        self.assertEqual(len(cs_stamp.normalize(text)), len(text))
        self.assertEqual(len(cs_stamp.snap_months(text.upper())), len(text.upper()))
        found = cs_stamp.line_match(text, line_kind, tape, full_clock=full_clock)
        if found is None:
            if not full_clock:
                self.assertEqual(
                    cs_stamp.parse_line(text, line_kind, tape),
                    cs_stamp.StampParse(None, None),
                )
            return
        parsed, (start, end) = found
        self.assertTrue(0 <= start < end <= len(text))
        if not full_clock:
            self.assertEqual(parsed, cs_stamp.parse_line(text, line_kind, tape))
        if line_kind == "time" and full_clock:
            matched = cs_stamp.normalize(text)[start:end]
            self.assertTrue(matched.endswith(("AM", "PM")))
            self.assertEqual(sum(ch in ":." for ch in matched), 2)


if __name__ == "__main__":
    unittest.main()
