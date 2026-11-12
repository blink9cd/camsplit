"""Drop a clock jump one misread glyph explains: a misread, not a recording.

On real tapes some false `clock` marks are one OCR glyph read wrong and staying wrong: a
minute's ones digit read 9 for 0 at a rollover, or a one-digit day's blank tens position
read as 1. Such a jump never reverts, so the revert rule (`cs_revert`) cannot see it;
that rule judges first, and this one only the jumps it kept, so a misread that does
change back stays a reverted pair. What
gives it away is that the reading after the jump equals the reading before it, carried on
by the tape time between them, in every date and time digit but one. A real recording
change differs in at least two such digits on the owner's tapes, and a jump that differs
in the seconds alone is a real jump, not a misread, so the seconds are never compared.

One digit off is not enough on its own: a real clock-only join after a pause of under
about ten minutes in the same hour differs in the minute's ones digit alone. So the jump
must also have a glyph's shape: it comes at a minute rollover (the clock carried on is
within `ROLLOVER_REACH_S` of a new minute), where a minute digit is changing and so can be
misread, or it is a whole number of days off (within `DAY_TOLERANCE_S`), as a misread day
or year digit is. The rollover counts only when both readings' text shows a seconds
field: a stamp without seconds parses as second 0, so its parsed clock always looks to
be at a rollover.

The comparison runs over the parsed stamp's digits from the year to the minute
(`DIGIT_FORMAT`), in the 24-hour form whatever the stamp shows, so on a 12-hour stamp the
hour digits compared are not the glyphs read (a 3 PM reads 3 but compares as 15), and a
misread there may count as more or fewer digits than the glyphs that changed. A year is
compared by its last two digits, whether the stamp shows two or four. The tape time between the two
readings is rounded to whole seconds, as stamps are, and tried one second either way, so
a reading half a tick off still matches. Pure: no IO.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

import cs_stamp
from cs_revert import Change
from cs_ticks import clock_delta
from cs_types import ClockReading

#: The digits compared, two per field: the year's last two (as on the stamp), the month,
#: the day, the hour, and the minute. The seconds are left out on purpose: a jump that
#: differs in the seconds alone is a real jump, not a misread.
DIGIT_FORMAT = "%y%m%d%H%M"
#: How far, in whole seconds, the carried-on reading may be off the tape time between.
OFFSETS_S = (-1, 0, 1)
#: How near a new minute, in whole seconds either way, the clock carried on to the reading
#: after must be for a minute misread. The owner's two minute misreads sat at :59 to :00.
ROLLOVER_REACH_S = 2
SECONDS_PER_MINUTE = 60
#: How near a nonzero whole number of days the clock delta must be for a day or year
#: misread. The owner's day-tens misread sat within 0.5 s of whole days, and the nearest
#: real jump 296.5 s from one.
DAY_TOLERANCE_S = 2.0
SECONDS_PER_DAY = 86_400


def _stamp(reading: ClockReading) -> datetime:
    """A reading's parsed stamp; refuses an unparsed one."""
    if reading.stamp is None:
        raise ValueError(f"clock reading at {reading.t} s has no parsed stamp")
    return reading.stamp


def _differing(expected: datetime, read: datetime) -> int:
    """How many of `DIGIT_FORMAT`'s digit positions differ between two stamps."""
    a, b = expected.strftime(DIGIT_FORMAT), read.strftime(DIGIT_FORMAT)
    return sum(x != y for x, y in zip(a, b, strict=True))


def digits_misread(before: ClockReading, after: ClockReading) -> int:
    """The fewest non-seconds digits `after` differs in from `before` carried on to it.

    `before` is carried on by the tape time between the two, rounded to whole seconds,
    and by one second less and more; 0 means only the seconds differ.
    """
    elapsed = round(after.t - before.t)
    start, read = _stamp(before), _stamp(after)
    return min(
        _differing(start + timedelta(seconds=elapsed + offset), read)
        for offset in OFFSETS_S
    )


def _carried_on(before: ClockReading, after: ClockReading) -> datetime:
    """`before`'s stamp carried on by the tape time to `after`, rounded to whole seconds."""
    return _stamp(before) + timedelta(seconds=round(after.t - before.t))


def near_rollover(before: ClockReading, after: ClockReading) -> bool:
    """True when the clock carried on to `after` is within `ROLLOVER_REACH_S` of a minute."""
    second = _carried_on(before, after).second
    return min(second, SECONDS_PER_MINUTE - second) <= ROLLOVER_REACH_S


def near_whole_days(before: ClockReading, after: ClockReading) -> bool:
    """True when the clock delta lies within `DAY_TOLERANCE_S` of a nonzero whole number of days."""
    delta = clock_delta(before, after)
    days = round(delta / SECONDS_PER_DAY)
    return days != 0 and abs(delta - days * SECONDS_PER_DAY) <= DAY_TOLERANCE_S


def both_show_seconds(before: ClockReading, after: ClockReading) -> bool:
    """True when both readings' stamp text shows a seconds field (`cs_stamp`).

    A stamp without seconds parses as second 0, which would put every such reading at a
    rollover; only a clock that shows its seconds can say it is near one.
    """
    return cs_stamp.shows_seconds(before.text) and cs_stamp.shows_seconds(after.text)


def glyph_shaped(before: ClockReading, after: ClockReading) -> bool:
    """True when a jump has a misread glyph's shape: at a rollover, or whole days off.

    The rollover counts only when both readings show their seconds.
    """
    at_rollover = near_rollover(before, after) and both_show_seconds(before, after)
    return at_rollover or near_whole_days(before, after)


def misread_reason(reason: str, count: int) -> str:
    """The reason a jump dropped as misread is listed under in `rejected`.

    It is the clock reason, then the digit count.
    """
    digits = "one digit" if count == 1 else f"{count} digits"
    return f"{reason}, {digits} misread"


def split_misreads(
    changes: Iterable[Change], most: int
) -> tuple[list[Change], list[Change]]:
    """Split clock jumps into those kept and those dropped as misread, each in time order.

    A jump is a misread when it differs in 1 to `most` digits and is `glyph_shaped`; a
    dropped one comes back with its `misread_reason`. A `most` of 0 or less drops nothing.
    """
    kept: list[Change] = []
    dropped: list[Change] = []
    for pair, reason in changes:
        count = digits_misread(*pair) if most > 0 else 0
        if 1 <= count <= most and glyph_shaped(*pair):
            dropped.append((pair, misread_reason(reason, count)))
        else:
            kept.append((pair, reason))
    return kept, dropped
