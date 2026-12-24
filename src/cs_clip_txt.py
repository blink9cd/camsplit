"""The text record categorize writes beside each clip: six labeled lines, nothing else.

`render` is pure: it turns a clip's source span, date vote, placement, title read, scene
caption, and transcript into the record's text, and the caller writes it. Each line is
its label padded to a fixed column, then its value. Text read by a machine (overlay
lines, speech, error details, file names) is folded onto one line, so a reader or a
script can rely on exactly one line per label.
"""

from __future__ import annotations

import math
import unicodedata
from typing import assert_never

from cs_categorize_types import (
    ClipSource,
    DateVote,
    Flag,
    Placement,
    Scene,
    TitleRead,
    Transcript,
)

#: Every label is padded to this many columns, so the values line up.
LABEL_WIDTH = 13
#: The prefixes that mark machine-made text as such.
TITLE_PREFIX = "[machine-read]"
SPEECH_PREFIX = "[machine-generated, local Whisper]"
#: The start of a scene caption's prefix; the model's name and "]" complete it.
SCENE_PREFIX = "[machine-generated, local Ollama"
MS_PER_SECOND = 1000
SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60
#: The Unicode categories shown as escapes: controls (Cc), which can drive a terminal,
#: invisible format characters (Cf), which can reorder the text a reader sees, and lone
#: surrogates (Cs), which a JSON escape can carry in and no UTF-8 write can encode.
ESCAPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})


def clock(seconds: float) -> str:
    """Spell seconds from the tape's start as `HH:MM:SS.mmm`, rounded to the millisecond."""
    if not math.isfinite(seconds):
        raise ValueError(f"a tape time must be finite, not {seconds}")
    if seconds < 0:
        raise ValueError(f"a tape time must not be negative, not {seconds}")
    total_s, ms = divmod(round(seconds * MS_PER_SECOND), MS_PER_SECOND)
    total_m, sec = divmod(total_s, SECONDS_PER_MINUTE)
    hours, minutes = divmod(total_m, MINUTES_PER_HOUR)
    return f"{hours:02d}:{minutes:02d}:{sec:02d}.{ms:03d}"


def escape_controls(text: str) -> str:
    """`text` with each control, format, or surrogate character spelled as its escape."""
    return "".join(
        char.encode("unicode_escape").decode("ascii")
        if unicodedata.category(char) in ESCAPED_CATEGORIES
        else char
        for char in text
    )


def one_line(text: str) -> str:
    """Fold every run of whitespace, line breaks included, to one space, and trim the ends.

    `str.split` breaks on every character `str.splitlines` treats as a line end, so the
    result never holds a line break of any kind. Any control or format character left
    is then shown as an escape, so machine-read text cannot drive a terminal.
    """
    return escape_controls(" ".join(text.split()))


# fuzz-target
def render(
    source: ClipSource,
    vote: DateVote,
    placement: Placement,
    title: TitleRead,
    transcript: Transcript,
    scene: Scene,
) -> str:
    """The clip's whole text record, six labeled lines each ending in a newline."""
    rows = (
        ("Clip:", _clip_value(source)),
        ("Camera date:", _date_value(vote, placement.flags)),
        ("Flags:", ", ".join(flag.value for flag in placement.flags) or "none"),
        ("Title text:", _title_value(title)),
        ("Scene:", _scene_value(scene)),
        ("Transcript:", _speech_value(transcript)),
    )
    return "".join(f"{label:<{LABEL_WIDTH}}{value}\n" for label, value in rows)


def _clip_value(source: ClipSource) -> str:
    """The clip's file name and the span of the tape it came from."""
    return (
        f"{one_line(source.path.name)}  (from {one_line(source.tape_name)}"
        f" at {clock(source.start)} to {clock(source.end)})"
    )


def _date_value(vote: DateVote, flags: tuple[Flag, ...]) -> str:
    """The voted date and its support, or for a flagged clip why it is undated."""
    if flags:
        return _undated_value(vote, flags[0])
    # An unflagged clip always has a voted day; the guard keeps a bad caller visible.
    if vote.day is None:
        raise ValueError("a clip with no flags must have a voted day")
    when = (
        vote.day.isoformat()
        if vote.hhmm is None
        else f"{vote.day} {one_line(vote.hhmm)}"
    )
    return (
        f"{when} (camera clock, {vote.winners} of {vote.voters} readings agree,"
        f" {vote.share:.2f}; may be wrong)"
    )


def _undated_value(vote: DateVote, first: Flag) -> str:
    """`undated:` and the first flag's reason, then the day the clock showed, if any."""
    reason = _reason(vote, first)
    shown = "" if vote.day is None else f" (camera clock showed {vote.day.isoformat()})"
    return f"undated: {reason}{shown}"


def _reason(vote: DateVote, flag: Flag) -> str:
    """The plain-words reason one flag gives for leaving a clip undated."""
    if flag is Flag.NO_STAMP:
        return "no stamp read"
    if flag is Flag.LOW_CONFIDENCE:
        return f"{vote.share:.2f} of {vote.voters} readings"
    if flag is Flag.OUT_OF_ORDER:
        return "earlier than the clips on both sides"
    # The remaining two flags are about the voted day itself, so one must exist.
    if vote.day is None:
        raise ValueError(f"the {flag.value} flag was raised on a clip with no day")
    if flag is Flag.IMPLAUSIBLE:
        return f"implausible year {vote.day.year}"
    if flag is Flag.RESET_CLOCK:
        return f"reset clock: January 1, {vote.day.year}"
    # A new flag is a type error here until it is given its own wording.
    assert_never(flag)


def _title_value(title: TitleRead) -> str:
    """The overlay lines read, or that none were, or why the read failed."""
    if title.status == "read":
        return f"{TITLE_PREFIX} {' / '.join(one_line(line) for line in title.lines)}"
    if title.status == "none":
        return "none read"
    return f"not read ({one_line(title.detail)})"


def _scene_value(scene: Scene) -> str:
    """The caption, labeled with the model that made it, or why none was made."""
    if scene.status == "made":
        return f"{SCENE_PREFIX} {one_line(scene.model)}] {one_line(scene.text)}"
    return f"not made ({one_line(scene.detail)})"


def _speech_value(transcript: Transcript) -> str:
    """The transcript, or that there was no speech, or why none was made.

    A skipped transcript (turned off, or its program or model not installed) and a
    failed one both say why in parentheses; only the failed one fails its clip.
    """
    if transcript.status == "made":
        return f"{SPEECH_PREFIX} {one_line(transcript.text)}"
    if transcript.status == "no-speech":
        return f"{SPEECH_PREFIX} (no speech detected)"
    return f"not made ({one_line(transcript.detail)})"
