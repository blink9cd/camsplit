"""Verified date overrides for `categorize --date-overrides FILE`.

Loads and strictly validates a JSON file mapping clip file names to either a verified
date/time (`{"day": "YYYY-MM-DD", "time": "HH:MM"}`, `"time"` optional or null) or
`{"undated": true}`, then applies those overrides ahead of flag evaluation so `categorize.json`,
`.txt` sidecars, filenames, and `--resume` all stay consistent.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

import cs_plan
import cs_vote
from cs_categorize_types import ClipSource, DateVote, Flag
from cs_errors import InputError
from cs_json_check import JsonCheck

#: Maximum byte size read from a date overrides JSON file (4 MiB).
MAX_OVERRIDES_BYTES: Final = 4 * 1024 * 1024
_ENTRY_KEYS: Final = ("day", "time", "undated")
_DAY_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_TIME_RE: Final = re.compile(r"(\d{2}):(\d{2})", re.ASCII)
_MAX_HOUR: Final = 23
_MAX_MINUTE: Final = 59
_CHECK: Final = JsonCheck(
    document="date overrides",
    allows="date overrides",
    field="date overrides field ",
)


@dataclass(frozen=True)
class DateOverride:
    """One clip's verified date override: a calendar day (with optional HH:MM) or undated."""

    day: date | None
    hhmm: str | None = None
    undated: bool = False


def _check_clip_name(name: str) -> None:
    """InputError unless *name* is a non-empty bare file name with no path separators."""
    if not name or name in (".", "..") or any(ch in name for ch in ("/", "\\", "\x00")):
        raise _CHECK.fail(f"[{name!r}]", "must be a bare clip file name")


def _parse_day(value: object, field: str) -> date:
    """Parse an ISO `YYYY-MM-DD` calendar date string, or raise InputError."""
    raw = _CHECK.as_str(value, field)
    if not _DAY_RE.fullmatch(raw):
        raise _CHECK.fail(field, "must be YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise _CHECK.fail(field, f"is not a valid date: {raw!r}") from exc


def _parse_time(value: object, field: str) -> str | None:
    """Parse an optional `HH:MM` 24-hour clock string (or None), or raise InputError."""
    if value is None:
        return None
    raw = _CHECK.as_str(value, field)
    match = _TIME_RE.fullmatch(raw)
    if match is None:
        raise _CHECK.fail(field, "must be HH:MM")
    hour, minute = int(match[1]), int(match[2])
    if not (0 <= hour <= _MAX_HOUR and 0 <= minute <= _MAX_MINUTE):
        raise _CHECK.fail(field, f"is not a valid 24-hour time: {raw!r}")
    return raw


def parse_override_entry(name: str, raw: object) -> DateOverride:
    """Parse one clip's override object."""
    _check_clip_name(name)
    prefix = f"{name}."
    entry = _CHECK.as_obj(raw, name)
    _CHECK.check_keys(entry, _ENTRY_KEYS, prefix)
    if "undated" in entry:
        if entry["undated"] is not True:
            raise _CHECK.fail(prefix + "undated", "must be true")
        if "day" in entry or "time" in entry:
            raise _CHECK.fail(name, "cannot combine undated with day or time")
        return DateOverride(day=None, hhmm=None, undated=True)
    day = _parse_day(_CHECK.get(entry, "day", prefix), prefix + "day")
    hhmm = _parse_time(entry.get("time"), prefix + "time")
    return DateOverride(day=day, hhmm=hhmm, undated=False)


def load_overrides(path: Path) -> dict[str, DateOverride]:
    """Read and strictly validate a date-overrides JSON file; raise InputError on error."""
    try:
        text = cs_plan.read_regular_bytes(path, max_bytes=MAX_OVERRIDES_BYTES).decode(
            "utf-8"
        )
    except OSError as exc:
        detail = exc.strerror or type(exc).__name__
        raise InputError(f"cannot read date overrides {path.name}: {detail}") from exc
    except (UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"cannot read date overrides {path.name}: {exc}") from exc
    doc = _CHECK.load_object(text, "root")
    return {name: parse_override_entry(name, raw) for name, raw in doc.items()}


def apply_vote_overrides(
    clips: Sequence[ClipSource],
    votes: Sequence[DateVote],
    overrides: Mapping[str, DateOverride],
) -> list[DateVote]:
    """Return *votes* with any clip named in *overrides* replaced by its verified vote."""
    if not overrides:
        return list(votes)
    out: list[DateVote] = []
    for clip, vote in zip(clips, votes, strict=True):
        entry = overrides.get(clip.path.name)
        if entry is None:
            out.append(vote)
        elif entry.undated:
            out.append(DateVote(None, None, 0.0, 0, 0, "override", override=True))
        else:
            out.append(
                DateVote(entry.day, entry.hhmm, 1.0, 1, 1, "override", override=True)
            )
    return out


def override_to_json(entry: DateOverride) -> dict[str, object]:
    """Serialize one `DateOverride` in `cs_categorize_overrides` JSON format."""
    if entry.undated:
        return {"undated": True}
    assert entry.day is not None
    out: dict[str, object] = {"day": entry.day.isoformat()}
    if entry.hhmm is not None:
        out["time"] = entry.hhmm
    return out


def write_overrides_atomic(path: Path, overrides: Mapping[str, DateOverride]) -> None:
    """Atomically write *overrides* to *path* via temp file + fsync + `os.replace`."""
    payload = {k: override_to_json(v) for k, v in sorted(overrides.items())}
    data = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cs-", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def flags_for_clip(
    votes: Sequence[DateVote],
    i: int,
    *,
    min_confidence: float,
    this_year: int,
    reset_years: frozenset[int] = frozenset(),
    short_clip: bool = False,
) -> tuple[Flag, ...]:
    """Flags for `votes[i]`, delegating to `cs_vote.flags_for`."""
    return cs_vote.flags_for(
        votes,
        i,
        min_confidence=min_confidence,
        this_year=this_year,
        reset_years=reset_years,
        short_clip=short_clip,
    )
