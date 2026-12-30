"""Pure parsers for the date stamp a camcorder burns into its picture, read back as OCR text.

`parse_stamp` takes whatever text OCR produced for one frame and returns the calendar day
and the clock time it can find, each independently `None` when absent or impossible.
`parse_line` reads one stamp line of a known kind, a date line or a time line, so neither
is searched for the other, and `line_match` also says where in the line the reading was
found. All never raise: OCR text is untrusted input, so every constructor call is guarded.

A two-digit-year dotted date (`M.D.YY`) is ambiguous between month first and day first
when both fields are 12 or under; `tape_order` reads the whole tape's readings once and
the caller passes its answer back as `order`, so every ambiguous reading follows the tape.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import partial
from typing import Literal

#: Which field of an ambiguous dotted date is the month: month-day-year or day-month-year.
DateOrder = Literal["mdy", "dmy"]
#: What one stamp line holds.
LineKind = Literal["date", "time"]

# Camcorders of the era this tool serves stamp years in this window; a year outside it is
# an OCR misread, not a date.
MIN_YEAR = 1970
MAX_YEAR = 2099

# OCR confuses these letters with digits; mapped only inside mostly-digit tokens, so a
# month name such as SEP or a word keeps its letters. A clock's or a dotted date's
# separators count toward the digit share, so "3:S1:07PM" repairs to "3:51:07PM".
_OCR_DIGITS = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"})
_MONTHS = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "SEPT": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}
_NUMERIC_SEPARATORS = frozenset(":.")
_HOURS_PER_HALF_DAY = 12
_MONTHS_PER_YEAR = 12
# A two-digit year at or past this is 19YY, below it 20YY: camcorder dates start in 1970.
_CENTURY_PIVOT = 70
_LAST_CENTURY, _THIS_CENTURY = 1900, 2000

# Month snapping: a three-character token is read as letters, each digit mapped to the
# letter OCR confuses it with, then matched against the month names allowing one wrong
# character. The reverse of _OCR_DIGITS, for tokens that should be words.
_LOOKALIKE_LETTERS = str.maketrans("01586", "OISBG")
_SNAP_MONTHS = tuple(name for name in _MONTHS if len(name) == 3)
_SNAP_SUBSTITUTIONS = 1
# A whole token: whitespace or the start before it, whitespace, a comma, a dot, or the end
# after it.
_SNAP_TOKEN = re.compile(r"(?<!\S)[A-Z0-9]{3}(?![^\s,.])", re.ASCII)

# re.ASCII throughout: \d must mean 0-9 only, so int() never meets another script's digit.
_MON = r"\b(SEPT|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\b"
_DAY = r"(?<!\d)(\d{1,2})(?!\d)"
_YEAR = r"(?<!\d)(\d{4})(?!\d)"
_MON_D_YYYY = re.compile(_MON + r"\s+" + _DAY + r",?\s+" + _YEAR, re.ASCII)
_D_MON_YYYY = re.compile(_DAY + r"\s+" + _MON + r",?\s+" + _YEAR, re.ASCII)
# The year must not follow a date separator: in "12/25/2000 11 02" the year belongs to the
# slash date, and the clock whose colon OCR dropped must not become its month and day.
_YYYY_M_D = re.compile(
    r"(?<![\d/.])(\d{4})(?!\d)[\s-]+" + _DAY + r"[\s-]+" + _DAY, re.ASCII
)
_M_SLASH_D_YYYY = re.compile(_DAY + r"/" + _DAY + r"/" + _YEAR, re.ASCII)
_D_DOT_M_YYYY = re.compile(_DAY + r"\." + _DAY + r"\." + _YEAR, re.ASCII)
# M.D.YY: a dot, dash, comma, or middle dot between fields, one optional space either side
# of it, and a single-digit day that may carry one padding space (a right-aligned stamp
# writes " 6. 4.97"). It must not continue a number or clock before it, nor run into a
# digit, a colon, or an AM/PM after it, which would make it a clock. The AM/PM check stays
# on the line: a "PM" opening the next stamp line belongs to that line's clock.
_DOT_SEP = r" ?[.,\-\u00b7] ?"
_DOTTED = re.compile(
    r"(?<![\d:.])(\d{1,2})"
    + _DOT_SEP
    + r"(?: (?=\d(?!\d)))?(\d{1,2})"
    + _DOT_SEP
    + r"(\d{2})(?![\d:])(?! *[AP]M)",
    re.ASCII,
)
# Bounded on both sides, so a clock never starts or ends inside a longer digit run:
# "2019:30" and "2000.12.25" hold no clock. One space may follow a separator ("5:59: 30AM");
# 1-2 spaces before a colon with valid seconds are also accepted when AM/PM follows
# ("2:39 :22PM", "2:39 : 22PM"), without capturing unrelated trailing tokens like ".05".
# The separators are captured: a clock with a dot is refused unless _make_time finds it
# safe (see _dotted_clock_refused).
_TIME = re.compile(
    r"(?<![\w:.])(\d{1,2})([:.])\s?(\d{2})(?!\d)"
    r"(?:([:.])\s?(\d{2})(?!\d)|[ \t]{1,2}:[ \t]?([0-5]\d)(?!\d)(?=\s*[AP]M))?"
    r"\s*([AP]M)?",
    re.ASCII,
)
# The groups a clock reading can end on: minutes, seconds (unspaced or spaced), AM/PM.
_TIME_LAST_GROUPS = (3, 5, 6, 7)
# What precedes a dotted clock that is really the day and year of a dotted date, as in
# " 6. 4.07PM" or "6-4.07PM": a digit, an optional space, a date separator, an optional
# space. Searched only in the few characters before the clock.
_DATE_TAIL = re.compile(r"\d ?[.,\-\u00b7] ?\Z", re.ASCII)
_DATE_TAIL_WIDTH = 4

# A match's groups as (year, month, day) integers.
_Ymd = tuple[int, int, int]


@dataclass(frozen=True)
class StampParse:
    """The day and the clock read from one stamp; either is None when not found."""

    day: date | None
    clock: time | None


def _ymd_mon_d_yyyy(m: re.Match[str]) -> _Ymd:
    """MON D YYYY, as in JUN 14 1997."""
    return int(m[3]), _MONTHS[m[1]], int(m[2])


def _ymd_d_mon_yyyy(m: re.Match[str]) -> _Ymd:
    """D MON YYYY, as in 25 DEC 2000."""
    return int(m[3]), _MONTHS[m[2]], int(m[1])


def _ymd_yyyy_m_d(m: re.Match[str]) -> _Ymd:
    """YYYY M D, as in 2000 12 25."""
    return int(m[1]), int(m[2]), int(m[3])


def _ymd_m_slash_d(m: re.Match[str]) -> _Ymd:
    """M/D/YYYY, read day-first when the first field cannot be a month."""
    first, second = int(m[1]), int(m[2])
    if first > _MONTHS_PER_YEAR:
        first, second = second, first
    return int(m[3]), first, second


def _ymd_d_dot_m(m: re.Match[str]) -> _Ymd:
    """D.M.YYYY, read month-first when the second field cannot be a month."""
    first, second = int(m[1]), int(m[2])
    if second > _MONTHS_PER_YEAR:
        first, second = second, first
    return int(m[3]), second, first


def _century(yy: int) -> int:
    """The four-digit year a two-digit stamp year names."""
    return (_LAST_CENTURY if yy >= _CENTURY_PIVOT else _THIS_CENTURY) + yy


def _ymd_dotted(m: re.Match[str], order: DateOrder) -> _Ymd:
    """M.D.YY, or D.M.YY when the first field cannot be a month or the tape is day first.

    A reading with one field over 12 takes the only order it can be; `order` decides
    only between two fields that could each be the month.
    """
    first, second = int(m[1]), int(m[2])
    year = _century(int(m[3]))
    if first > _MONTHS_PER_YEAR or (second <= _MONTHS_PER_YEAR and order == "dmy"):
        return year, second, first
    return year, first, second


# Tried in this order; the first pattern with a possible date wins. The dotted M.D.YY form
# comes last, after every four-digit-year form, and is added per call since it takes the
# tape's order.
_DateForm = tuple[re.Pattern[str], Callable[[re.Match[str]], _Ymd]]
_DATE_FORMS: tuple[_DateForm, ...] = (
    (_MON_D_YYYY, _ymd_mon_d_yyyy),
    (_D_MON_YYYY, _ymd_d_mon_yyyy),
    (_YYYY_M_D, _ymd_yyyy_m_d),
    (_M_SLASH_D_YYYY, _ymd_m_slash_d),
    (_D_DOT_M_YYYY, _ymd_d_dot_m),
)


def _fix_token(token: str) -> str:
    """Map OCR letter confusions to digits when at least half the token is numeric."""
    digits = sum(ch.isdigit() or ch in _NUMERIC_SEPARATORS for ch in token)
    if 2 * digits >= len(token):
        return token.translate(_OCR_DIGITS)
    return token


def _upper_in_place(text: str) -> str:
    """Uppercase each character that stays one character; keep the rest ("ß" stays)."""
    return "".join(up if len(up := ch.upper()) == 1 else ch for ch in text)


def normalize(text: str) -> str:
    """Uppercase the text and repair OCR letter-for-digit swaps inside numeric tokens.

    The result has the input's length, character for character, so a span found in it is
    a span of the input.
    """
    return re.sub(r"\S+", lambda m: _fix_token(m[0]), _upper_in_place(text))


def _snap_token(token: str) -> str:
    """The one month name `token` is within one substitution of, else `token` unchanged.

    A token of digits only is a number, never a month; one as near to two months as to
    one (JUX: JUN and JUL) is left unparsed rather than guessed.
    """
    if token.isdigit():
        return token
    letters = token.translate(_LOOKALIKE_LETTERS)
    if letters in _MONTHS:
        return letters
    near = [
        name
        for name in _SNAP_MONTHS
        if sum(a != b for a, b in zip(name, letters)) == _SNAP_SUBSTITUTIONS
    ]
    return near[0] if len(near) == 1 else token


def snap_months(text: str) -> str:
    """Replace each three-character token OCR garbled from a month name with that month.

    Takes normalized (uppercase) text; every token keeps its length, so a span found in
    the result is a span of the input.
    """
    return _SNAP_TOKEN.sub(lambda m: _snap_token(m[0]), text)


def clean_ocr(text: str) -> str:
    """OCR text as parsed: upper case, digit swaps, and garbled month names repaired."""
    return snap_months(normalize(text))


def _make_date(year: int, month: int, day: int) -> date | None:
    """The date, or None when it is impossible or outside MIN_YEAR..MAX_YEAR."""
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _find_date(text: str, order: DateOrder) -> tuple[date | None, tuple[int, int]]:
    """The first possible date in the text and its span, or None and an empty span."""
    dotted: _DateForm = (_DOTTED, partial(_ymd_dotted, order=order))
    for pattern, to_ymd in (*_DATE_FORMS, dotted):
        for match in pattern.finditer(text):
            found = _make_date(*to_ymd(match))
            if found is not None:
                return found, match.span()
    return None, (0, 0)


def _dotted_clock_refused(m: re.Match[str]) -> bool:
    """True for a clock with a dot that lacks AM/PM, has only dots, or ends a dotted date.

    A dotted date such as 6.14.07 has a clock's shape; only an AM/PM marks a dotted
    reading as a clock. A three-field run with two dots is always taken for a date, one
    with a colon is a clock ("3:41.07PM"), and a dotted clock right after a digit and a
    date separator is the tail of a dotted date (" 6. 4.07PM").
    """
    separators = (m[2], m[4])
    if "." not in separators:
        return False
    if m[7] is None or separators == (".", "."):
        return True
    start = m.start()
    return (
        _DATE_TAIL.search(m.string, max(0, start - _DATE_TAIL_WIDTH), start) is not None
    )


def _make_time(m: re.Match[str]) -> time | None:
    """The clock a time match names, or None when it is impossible."""
    if _dotted_clock_refused(m):
        return None
    hour, minute, second = int(m[1]), int(m[3]), int(m[5] or m[6] or 0)
    if m[7] is not None:
        if not 1 <= hour <= _HOURS_PER_HALF_DAY:
            return None
        hour %= _HOURS_PER_HALF_DAY
        if m[7] == "PM":
            hour += _HOURS_PER_HALF_DAY
    try:
        return time(hour, minute, second)
    except ValueError:
        return None


def _is_full_clock(m: re.Match[str]) -> bool:
    """True when a time match has both its seconds field and AM/PM."""
    return bool(m[5] or m[6]) and m[7] is not None


def _time_match(
    text: str, full_clock: bool = False
) -> tuple[time, re.Match[str]] | None:
    """The first possible clock time in the text and the match it came from, or None."""
    for match in _TIME.finditer(text):
        if full_clock and not _is_full_clock(match):
            continue
        found = _make_time(match)
        if found is not None:
            return found, match
    return None


def _find_time(
    text: str, full_clock: bool = False
) -> tuple[time, tuple[int, int]] | None:
    """The first possible clock time in the text and its span, or None.

    The span ends on the clock's last field, never on whitespace that trails it.
    """
    found = _time_match(text, full_clock)
    if found is None:
        return None
    clock, match = found
    return clock, (match.start(), max(map(match.end, _TIME_LAST_GROUPS)))


def _without_date(clean: str, order: DateOrder) -> str:
    """Cleaned stamp text with its date blanked, so D.M.YYYY's "25.12.20" is no clock."""
    _day, (start, end) = _find_date(clean, order)
    return clean[:start] + " " * (end - start) + clean[end:]


# fuzz-target
def parse_stamp(text: str, order: DateOrder = "mdy") -> StampParse:
    """Read the day and the clock from OCR text of a date stamp; never raises.

    `order` settles an ambiguous M.D.YY reading (see `tape_order`); the four-digit-year
    forms keep their own fixed readings.
    """
    clean = clean_ocr(text)
    day, _span = _find_date(clean, order)
    clock = _find_time(_without_date(clean, order))
    return StampParse(day=day, clock=None if clock is None else clock[0])


# fuzz-target
def shows_seconds(text: str, order: DateOrder = "mdy") -> bool:
    """True when the clock `parse_stamp` reads from `text` shows its own seconds field.

    A clock without seconds parses as second 0 (`_make_time`), so the parsed clock cannot
    tell a stamp at :00 from one that shows no seconds; only its text can. A reading's
    saved text is its date and time lines joined, which this reads as `parse_stamp` does,
    the date blanked first. Never raises.
    """
    found = _time_match(_without_date(clean_ocr(text), order))
    return found is not None and bool(found[1][5] or found[1][6])


def has_meridiem(text: str, order: DateOrder = "mdy") -> bool:
    """True when the clock `parse_stamp` reads from `text` carries explicit AM or PM."""
    found = _time_match(_without_date(clean_ocr(text), order))
    return found is not None and found[1][7] is not None


# fuzz-target
def line_match(
    text: str, kind: LineKind, order: DateOrder = "mdy", *, full_clock: bool = False
) -> tuple[StampParse, tuple[int, int]] | None:
    """The first substring of a `kind` line that parses, with its span; never raises.

    The span indexes `text` itself: cleaning the text keeps every character in place. A
    date line is never searched for a clock, nor a time line for a date, so the other
    half of the result is always None. With `full_clock`, a time must carry both its
    seconds and AM/PM; it does not restrict a date line.
    """
    clean = clean_ocr(text)
    if kind == "date":
        day, span = _find_date(clean, order)
        return None if day is None else (StampParse(day=day, clock=None), span)
    found = _find_time(clean, full_clock)
    if found is None:
        return None
    return StampParse(day=None, clock=found[0]), found[1]


# fuzz-target
def parse_line(text: str, kind: LineKind, order: DateOrder = "mdy") -> StampParse:
    """Read one stamp line of a known kind; never raises.

    A date line is never searched for a clock, nor a time line for a date, so the other
    half of the result is always None.
    """
    found = line_match(text, kind, order)
    return StampParse(day=None, clock=None) if found is None else found[0]


def _order_evidence(m: re.Match[str]) -> tuple[bool, bool]:
    """Whether an M.D.YY match shows the tape day first, and whether it shows month first.

    A field over 12 is evidence only when the reading it forces is a real date, so a
    misread such as 13.14.97, or a dotted 24-hour clock, shows neither.
    """
    first, second, year = int(m[1]), int(m[2]), _century(int(m[3]))
    day_first = first > _MONTHS_PER_YEAR and _make_date(year, second, first) is not None
    month_first = (
        second > _MONTHS_PER_YEAR and _make_date(year, first, second) is not None
    )
    return day_first, month_first


def tape_order(texts: Iterable[str]) -> DateOrder:
    """Day first ("dmy") when a valid M.D.YY reading needs it and none needs month first.

    Any other evidence, none included, keeps the month-first reading the camcorders this
    tool serves were found to use.
    """
    day_first = month_first = False
    for text in texts:
        for m in _DOTTED.finditer(normalize(text)):
            shows_day, shows_month = _order_evidence(m)
            day_first |= shows_day
            month_first |= shows_month
    return "dmy" if day_first and not month_first else "mdy"


def combine(parsed: StampParse) -> datetime | None:
    """The full moment a stamp names, or None unless it has both a day and a clock."""
    if parsed.day is None or parsed.clock is None:
        return None
    return datetime.combine(parsed.day, parsed.clock)
