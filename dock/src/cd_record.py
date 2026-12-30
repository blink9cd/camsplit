"""The dock's per-tape record: each clip's outcome from categorize, kept under the work folder.

A finished job writes `<work>/<slug>/dock/run-NN/record.json`, naming split's and
categorize's run folders (relative to the work folder) and one row per clip: dated,
undated, or failed, with its date or the reason it needs a look. Show clips and Open
report read the latest such record, so each opens the folders of the tape's last
finished run. Requires camsplit's `src/` on `sys.path`, for `cs_area`.
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, Literal, TypedDict, cast

import cs_area

RECORD_DIR: Final = "dock"  # <work>/<slug>/dock/run-NN/record.json
RECORD_FILE: Final = "record.json"
#: The record's schema version.
SCHEMA: Final = 1
#: Maximum size of a JSON record read from disk (16 MiB).
MAX_RECORD_BYTES: Final = 16 * 1024 * 1024
#: Chunk size for bounded file reads.
_READ_CHUNK_BYTES: Final = 64 * 1024
#: Where categorize copies a clip whose date it trusts.
DATED_PREFIX: Final = "by_year/"
#: A record folder's name, and the number it is ordered by.
RUN_NAME: Final = re.compile(rf"{re.escape(cs_area.RUN_PREFIX)}(\d+)")
_RUN_NAME: Final = RUN_NAME
#: The keys every clip row holds, and the outcomes it may have.
_ROW_KEYS: Final = ("name", "outcome", "date", "why")
_OUTCOMES: Final = ("dated", "undated", "failed")
_RUN_KEYS: Final = ("tape", "split_run", "categorize_run")

Outcome = Literal["dated", "undated", "failed"]


class ClipRow(TypedDict):
    """One clip's outcome in the record."""

    name: str  # the clip file's name
    outcome: Outcome
    date: str  # vote day (and time) for a dated clip, else ""
    why: str  # the failure reason, or the flags joined by ", ", else ""


class DockRecord(TypedDict):
    """One finished job of one tape."""

    schema: int  # 1
    tape: str
    split_run: str  # relative to the work folder
    categorize_run: str  # relative to the work folder
    clips: list[ClipRow]


def _vote_date(vote: object) -> str:
    """A vote's day, and its time after a space when it has one; "" without a day."""
    if not isinstance(vote, Mapping):
        return ""
    day, time = vote.get("day"), vote.get("time")
    if not isinstance(day, str):
        return ""
    return f"{day} {time}" if isinstance(time, str) else day


def _flags(item: Mapping[str, object]) -> list[str]:
    """A clip entry's flags; ValueError when they are not a list."""
    flags = item.get("flags") or []
    if not isinstance(flags, list):
        raise ValueError("categorize.json holds a clip whose flags are not a list")
    return [str(flag) for flag in flags]


def _row(item: object) -> ClipRow:
    """One categorize.json clip entry as a row; ValueError when it is not an object."""
    if not isinstance(item, Mapping):
        raise ValueError("categorize.json holds a clip that is not an object")
    name = Path(str(item.get("source", ""))).name
    flags = _flags(item)
    if item.get("ok") is not True:
        reason = item.get("reason")
        why = reason if isinstance(reason, str) else ""
        return ClipRow(name=name, outcome="failed", date="", why=why)
    destination = item.get("destination")
    if not flags and str(destination).startswith(DATED_PREFIX):
        date = _vote_date(item.get("vote"))
        return ClipRow(name=name, outcome="dated", date=date, why="")
    return ClipRow(name=name, outcome="undated", date="", why=", ".join(flags))


def clip_rows(categorize_doc: Mapping[str, object]) -> list[ClipRow]:
    """Each clip of a categorize.json document as a row, in its order.

    Dated: categorize passed it, raised no flag, and copied it under `by_year/`.
    Failed: categorize failed it, which includes a required transcript or caption it
    could not make. Anything else is undated. ValueError on a malformed document.
    """
    clips = categorize_doc.get("clips")
    if not isinstance(clips, list):
        raise ValueError("categorize.json holds no clips list")
    return [_row(item) for item in clips]


def counts(rows: Sequence[ClipRow]) -> tuple[int, int, int]:
    """Clips, dated, and look: every clip not dated needs a look."""
    dated = sum(1 for row in rows if row["outcome"] == "dated")
    return len(rows), dated, len(rows) - dated


def strictly_inside(work: Path, target: Path) -> bool:
    """Whether *target* resolves strictly inside *work* (never equal to *work*)."""
    real_work = Path(os.path.realpath(work))
    real_target = Path(os.path.realpath(target))
    return real_target != real_work and real_target.is_relative_to(real_work)


def read_json_bytes(path: Path, *, max_bytes: int = MAX_RECORD_BYTES) -> bytes:
    """Read a regular, non-symlinked file at *path* up to *max_bytes* bytes.

    Opens with O_NOFOLLOW and O_NONBLOCK where available, verifies the open descriptor
    is a regular file via fstat, and refuses files larger than *max_bytes*.
    """
    if path.is_symlink():
        raise OSError(errno.ELOOP, "symbolic link not followed", str(path))
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > max_bytes:
        raise ValueError(f"{path.name} is over {max_bytes} bytes")
    return data


def _dock_dir(work: Path, tape: Path) -> Path:
    """The folder holding *tape*'s record folders, beside camsplit's own runs of it."""
    return work / cs_area.slug(tape.stem) / RECORD_DIR


def write_record(work: Path, tape: Path, record: DockRecord) -> Path:
    """Write *record* into *tape*'s next free record folder; return that folder.

    The folder is claimed with an exclusive mkdir, so two jobs never share one, and the
    file appears whole: written to a temporary file beside it, fsynced, then renamed over.
    """
    dock_dir = _dock_dir(work, tape)
    if not strictly_inside(work, dock_dir):
        raise OSError(
            errno.EPERM, "dock folder is outside the work folder", str(dock_dir)
        )
    folder = cs_area.new_run_dir(dock_dir)
    payload = json.dumps(record, indent=2, sort_keys=True)
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".record-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, folder / RECORD_FILE)
    except BaseException:
        os.unlink(temporary)
        raise
    return folder


def _is_row(row: object) -> bool:
    """Whether *row* holds a clip row's four strings and a known outcome."""
    return (
        isinstance(row, dict)
        and all(isinstance(row.get(key), str) for key in _ROW_KEYS)
        and row["outcome"] in _OUTCOMES
    )


def parsed(path: Path) -> DockRecord | None:
    """The record in *path* when it reads as schema 1 with every field, else None."""
    try:
        raw = read_json_bytes(path, max_bytes=MAX_RECORD_BYTES)
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or type(doc.get("schema")) is not int:
        return None
    if doc["schema"] != SCHEMA:
        return None
    clips = doc.get("clips")
    if not isinstance(clips, list) or not all(_is_row(row) for row in clips):
        return None
    if not all(isinstance(doc.get(key), str) for key in _RUN_KEYS):
        return None
    return cast(DockRecord, doc)


def latest_record(work: Path, tape: Path) -> DockRecord | None:
    """The highest-numbered record of *tape* that parses, or None when none does.

    Tapes whose stems slug alike (``a.avi`` and ``a.mp4``) share one dock folder, so a
    record naming another tape is passed over; the job writes ``tape`` from the same
    path string this compares against.
    """
    folder = _dock_dir(work, tape)
    if not folder.is_dir() or not strictly_inside(work, folder):
        return None
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None
    numbered = [
        (int(match.group(1)), path)
        for path in entries
        if (match := _RUN_NAME.fullmatch(path.name))
        and not path.is_symlink()
        and path.is_dir()
    ]
    for _number, path in sorted(numbered, reverse=True):
        record = parsed(path / RECORD_FILE)
        if record is not None and record["tape"] == str(tape):
            return record
    return None
