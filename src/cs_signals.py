"""The signals file: every signal `analyze` decided from, saved so `replan` can decide again.

`analyze` writes `signals.json` into its run folder beside `plan.json`, before deciding,
so a run that fails in the decision still leaves it. It holds the Signals record whole
(the cut detector's per-frame scores included, when it computed them, with the hold and
motion series when it measured them) and what the plan needs besides the decision: the
tape's identity, its slug, the stamp's place, analyze's settings, and its version.
`replan` reads it and runs the pure decide step alone, so a
change to that step is measured in seconds, never by decoding the tape again.

Every value reads back equal to what was written. Python writes a float's shortest exact
form, and a frame score that is not a finite number (the unknown first and last skip
scores, NaN) is written as null and read back as NaN, so the file stays standard JSON. It
is written compactly, with no indent, because the frame scores run to five numbers a frame.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Final, get_args

import cs_cuts
import cs_decide
import cs_plan
from cs_errors import InputError, UsageError
from cs_json_check import Doc, JsonCheck
from cs_pair_rule import PairRule
from cs_publish import publish_bytes
from cs_types import (
    ClockReading,
    CutCandidate,
    FrameScores,
    JunkKind,
    JunkSample,
    Signals,
)

#: The file's name inside a run folder.
SIGNALS_NAME = "signals.json"
#: The file's `kind` and `schema`; a reader refuses any other of either.
KIND = "camsplit-signals"
SCHEMA_VERSION = 1
# The keys of each object in the file, so a misspelled one is refused, not ignored.
_TOP_KEYS = (
    "schema",
    "kind",
    "tool_version",
    "tape",
    "slug",
    "stamp_box",
    "settings",
    "signals",
)
_TAPE_KEYS = ("name", "size", "duration", "head_sha256")
_SIGNALS_KEYS = ("duration", "step", "junk", "cuts", "clock", "frames")
_JUNK_KEYS = ("t", "kind")
_CUT_KEYS = ("t", "source")
_CLOCK_KEYS = ("t", "stamp", "text", "day")
_FRAME_KEYS = FrameScores._fields
# The frame lists every file holds; `hold` (the flash and hold gates'), `motion` (the
# motion rule's), and `audio_step` (the cut hold gate's) are optional, so a file without
# any of them still loads at the same schema.
_FRAME_LISTS = ("scores", "skips", "seconds")
_OPTIONAL_LISTS = ("hold", "motion", "audio_step")
_JUNK_KINDS: dict[str, JunkKind] = {k: k for k in get_args(JunkKind)}
#: The validators signals.json is read with: every message names a `signals field`.
_CHECK = JsonCheck(
    document="signals file", allows="signals.json", field="signals field "
)

type _Doc = Doc


@dataclass(frozen=True)
class SignalsFile:
    """One signals.json: the signals, and everything else a plan is built from."""

    tape: cs_plan.TapeId
    slug: str
    stamp_box: tuple[int, int, int, int] | None
    settings: dict[str, object] = field(hash=False)
    tool_version: str
    signals: Signals


def plan_from_signals(
    saved: SignalsFile,
    decide: cs_decide.DecideConfig,
    settings: dict[str, object],
    tool_version: str,
) -> cs_plan.Plan:
    """Decide on the saved signals and build the plan, as analyze and replan both do.

    The date snap measures against the cut thresholds the saved settings record, so a
    run analyzed at tuned thresholds is replanned at the same ones.
    """
    rule = recorded_rule(saved.settings)
    decision = cs_decide.decide(saved.signals, decide, rule)
    return cs_plan.build_plan(
        saved.tape, saved.slug, saved.stamp_box, decision, settings, tool_version
    )


def _threshold(settings: dict[str, object], key: str, default: float) -> float:
    """The cut threshold `settings` record under `key`, else `default`.

    InputError if it is not above 0.
    """
    if key not in settings:
        return default
    value = _CHECK.as_number(settings[key], "settings." + key)
    if value <= 0:
        raise _CHECK.fail(f"settings.{key}", "must be above 0")
    return value


def recorded_rule(settings: dict[str, object]) -> PairRule:
    """The cut rule at the thresholds `settings` record; a threshold not recorded is the default.

    InputError naming the field when a recorded one is not a number above 0.
    """
    default = cs_cuts.DEFAULT_RULE
    return replace(
        default,
        single_threshold=_threshold(
            settings, "cut_threshold", default.single_threshold
        ),
        pair_threshold=_threshold(
            settings, "cut_pair_threshold", default.pair_threshold
        ),
    )


def save_signals(path: Path, saved: SignalsFile) -> None:
    """Write `saved` to `path`; UsageError if `path` exists, since nothing is overwritten."""
    try:
        publish_bytes(path, signals_to_text(saved).encode("utf-8"))
    except FileExistsError as exc:
        raise UsageError(f"{path} already exists; it is never overwritten") from exc


#: Maximum signals.json byte size read from disk (64 MiB).
MAX_SIGNALS_BYTES: Final = 64 * 1024 * 1024


def load_signals(path: Path) -> SignalsFile:
    """Read and check the signals file at `path`; InputError naming it or its bad field."""
    try:
        text = cs_plan.read_regular_bytes(path, max_bytes=MAX_SIGNALS_BYTES).decode(
            "utf-8"
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read signals file {path}: {exc}") from exc
    try:
        return signals_from_text(text)
    except InputError as exc:
        raise InputError(f"signals file {path}: {exc}") from exc


def signals_to_text(saved: SignalsFile) -> str:
    """The file's JSON text for `saved`, compact, one line and a newline."""
    t, s = saved.tape, saved.signals
    doc = {
        "schema": SCHEMA_VERSION,
        "kind": KIND,
        "tool_version": saved.tool_version,
        "tape": {
            "name": t.name,
            "size": t.size,
            "duration": t.duration,
            "head_sha256": t.head_sha256,
        },
        "slug": saved.slug,
        "stamp_box": None if saved.stamp_box is None else list(saved.stamp_box),
        "settings": saved.settings,
        "signals": {
            "duration": s.duration,
            "step": s.step,
            "junk": [{"t": j.t, "kind": j.kind} for j in s.junk],
            "cuts": [{"t": c.t, "source": c.source} for c in s.cuts],
            "clock": [_clock_doc(c) for c in s.clock],
            "frames": None if s.frames is None else _frames_doc(s.frames),
        },
    }
    # allow_nan=False: every NaN is null by now, so a non-number left anywhere is a bug.
    return json.dumps(doc, separators=(",", ":"), allow_nan=False) + "\n"


def _clock_doc(reading: ClockReading) -> _Doc:
    """One clock reading's object: its stamp and day as ISO text, or null."""
    return {
        "t": reading.t,
        "stamp": None if reading.stamp is None else reading.stamp.isoformat(),
        "text": reading.text,
        "day": None if reading.day is None else reading.day.isoformat(),
    }


def _frames_doc(frames: FrameScores) -> _Doc:
    """The frame scores' object: its lists, a value that is not finite as null.

    A `hold` or `motion` of None writes no such field, and the file reads back as None
    there.
    """
    return {
        name: [v if math.isfinite(v) else None for v in values]
        for name, values in zip(_FRAME_KEYS, frames, strict=True)
        if values is not None
    }


# fuzz-target
def signals_from_text(text: str) -> SignalsFile:
    """Parse and check a signals file's text; InputError naming the first bad field."""
    doc = _CHECK.load_object(text, "the document")
    _CHECK.check_keys(doc, _TOP_KEYS, "")
    schema = _CHECK.get(doc, "schema", "")
    if type(schema) is not int or schema != SCHEMA_VERSION:
        raise InputError(f"schema must be {SCHEMA_VERSION}, found {schema!r}")
    if _CHECK.get(doc, "kind", "") != KIND:
        raise InputError(f"kind must be {KIND!r}: this is not a signals file")
    return SignalsFile(
        tape=_parse_tape(_CHECK.as_obj(_CHECK.get(doc, "tape", ""), "tape")),
        slug=_CHECK.as_slug(_CHECK.get(doc, "slug", "")),
        stamp_box=_CHECK.as_box(_CHECK.get(doc, "stamp_box", "")),
        settings=_CHECK.as_obj(_CHECK.get(doc, "settings", ""), "settings"),
        tool_version=_CHECK.as_str(_CHECK.get(doc, "tool_version", ""), "tool_version"),
        signals=_parse_signals(
            _CHECK.as_obj(_CHECK.get(doc, "signals", ""), "signals")
        ),
    )


def _parse_tape(doc: _Doc) -> cs_plan.TapeId:
    """The tape object, checked as plan.json's is."""
    _CHECK.check_keys(doc, _TAPE_KEYS, "tape.")
    sha = _CHECK.as_sha256(_CHECK.get(doc, "head_sha256", "tape."), "tape.head_sha256")
    return cs_plan.TapeId(
        name=_CHECK.as_str(_CHECK.get(doc, "name", "tape."), "tape.name"),
        size=_CHECK.as_int(_CHECK.get(doc, "size", "tape."), "tape.size", 0),
        duration=_CHECK.as_time(_CHECK.get(doc, "duration", "tape."), "tape.duration"),
        head_sha256=sha,
    )


def _parse_signals(doc: _Doc) -> Signals:
    """The signals object: the sampling, every detector's entries, the frame scores."""
    pre = "signals."
    _CHECK.check_keys(doc, _SIGNALS_KEYS, pre)
    step = _CHECK.as_time(_CHECK.get(doc, "step", pre), pre + "step")
    if step <= 0:
        raise _CHECK.fail("signals.step", "must be a number above 0")
    frames = _CHECK.get(doc, "frames", pre)
    return Signals(
        duration=_CHECK.as_time(_CHECK.get(doc, "duration", pre), pre + "duration"),
        step=step,
        junk=tuple(_junk(v, n) for v, n in _items(doc, "junk")),
        cuts=tuple(_cut(v, n) for v, n in _items(doc, "cuts")),
        clock=tuple(_clock(v, n) for v, n in _items(doc, "clock")),
        frames=None
        if frames is None
        else _frames(_CHECK.as_obj(frames, pre + "frames")),
    )


def _items(doc: _Doc, key: str) -> list[tuple[_Doc, str]]:
    """Each object in the list `doc[key]`, paired with its field name for errors."""
    name = f"signals.{key}"
    items = _CHECK.as_list(_CHECK.get(doc, key, "signals."), name)
    return [
        (_CHECK.as_obj(v, f"{name}[{i}]"), f"{name}[{i}].") for i, v in enumerate(items)
    ]


def _junk(doc: _Doc, pre: str) -> JunkSample:
    """One junk sample: its time and kind, or null for picture."""
    _CHECK.check_keys(doc, _JUNK_KEYS, pre)
    raw = _CHECK.get(doc, "kind", pre)
    kind = None if raw is None else _JUNK_KINDS.get(str(raw))
    if raw is not None and (kind is None or not isinstance(raw, str)):
        known = ", ".join(sorted(_JUNK_KINDS))
        raise _CHECK.fail(f"{pre}kind", f"must be one of {known} or null")
    return JunkSample(_CHECK.as_time(_CHECK.get(doc, "t", pre), pre + "t"), kind)


def _cut(doc: _Doc, pre: str) -> CutCandidate:
    """One cut candidate: its time and the detector that proposed it."""
    _CHECK.check_keys(doc, _CUT_KEYS, pre)
    source = _CHECK.as_str(_CHECK.get(doc, "source", pre), pre + "source")
    return CutCandidate(_CHECK.as_time(_CHECK.get(doc, "t", pre), pre + "t"), source)


def _clock(doc: _Doc, pre: str) -> ClockReading:
    """One clock reading: its time, its text, and its stamp and day as ISO text or null."""
    _CHECK.check_keys(doc, _CLOCK_KEYS, pre)
    stamp = _iso(_CHECK.get(doc, "stamp", pre), pre + "stamp", datetime.fromisoformat)
    day = _iso(_CHECK.get(doc, "day", pre), pre + "day", date.fromisoformat)
    text = _CHECK.as_str(_CHECK.get(doc, "text", pre), pre + "text")
    return ClockReading(
        _CHECK.as_time(_CHECK.get(doc, "t", pre), pre + "t"), stamp, text, day
    )


def _iso[T](value: object, name: str, parse: Callable[[str], T]) -> T | None:
    """null, or ISO text `parse` reads; InputError naming `name` otherwise."""
    if value is None:
        return None
    try:
        return parse(_CHECK.as_str(value, name))
    except ValueError as exc:
        raise _CHECK.fail(name, "must be ISO text or null") from exc


def _frames(doc: _Doc) -> FrameScores:
    """The frame scores: three lists, and `hold` and `motion` when present, of one length.

    A null is read as NaN.
    """
    pre = "signals.frames."
    _CHECK.check_keys(doc, _FRAME_KEYS, pre)
    scores, skips, seconds = (
        _scores(_CHECK.get(doc, k, pre), pre + k) for k in _FRAME_LISTS
    )
    hold, motion, audio_step = (
        _scores(doc[k], pre + k) if k in doc else None for k in _OPTIONAL_LISTS
    )
    present = [
        v for v in (scores, skips, seconds, hold, motion, audio_step) if v is not None
    ]
    if len({len(values) for values in present}) > 1:
        raise _CHECK.fail(pre[:-1], "lists must be the same length")
    frames = FrameScores(scores, skips, seconds, hold, motion, audio_step)
    # The date snap bisects the times, so they must be in order (and never unknown).
    if not _in_order(frames.seconds):
        raise _CHECK.fail(f"{pre}seconds", "must be finite and non-decreasing")
    return frames


def _in_order(seconds: tuple[float, ...]) -> bool:
    """Whether every time is finite and none is before the one ahead of it."""
    finite = all(math.isfinite(t) for t in seconds)
    return finite and all(a <= b for a, b in zip(seconds, seconds[1:], strict=False))


def _scores(value: object, name: str) -> tuple[float, ...]:
    """A list of numbers or nulls; each null is NaN, the one object math.nan."""
    return tuple(
        math.nan if v is None else _CHECK.as_number(v, f"{name}[{i}]")
        for i, v in enumerate(_CHECK.as_list(value, name))
    )
