"""The run history: one JSON line per finished item, appended to ``history.jsonl``.

Only the drainer appends, under the drain lock, and only `forget` (the app's Clear
Checked and age-out) removes lines. The drainer holds the drain lock for a whole run, so
`forget` cannot wait for it; instead ``history.lock`` guards the file alone. An append
takes it for its one write, and `forget` for its read, filter, and atomic replace, so an
append can never land between the two and be lost. Each record is one ``O_APPEND`` write
of one whole line, so a crash can leave at most a torn last line; the next append starts
a line of its own after it, a reader skips (and counts) any line that is not a record
rather than failing, and `forget` keeps it.

The file is only ever a regular file in the state folder: a link or a pipe named
``history.jsonl`` is refused by the append and by every read, never followed or waited
on, since the drainer appends with the drain lock held.

One line that is not a record is the kit's own: a cleared line, ``{"cleared_newest":
<item>}``. An item's actions (an undo) act on its newest saved run, not on a row, so when
`forget` removes an item's newest run while an older run of it stays, it writes one, and
the item's older rows then offer nothing. A later record of the item
supersedes it. A reader never counts one as a line skipped, and `forget` drops those that
no longer hold (superseded, or for an item with no record left) whenever it rewrites.

A record also names the action run, the values its summary was filled from, and the
run's own record file, relative to the item. A line written before those fields existed
reads with their defaults. A record path that could reach outside the item's folder (an
absolute one, or one with a ``..`` part) is dropped on reading, and the rest of the record
is kept, since the path is only a pointer the window may follow. A record read under a
`folder` setting also names that folder's real path, ``record_base``; the key is written
only when set, so a line without it reads as it always did, and a base that is not an
absolute path (or one with no record path beside it) is dropped together with the record
path. A line whose ``job_id``
breaks the spool's job id rule is not a record: the window hands every id it lists back
to `forget`, which refuses the whole batch for one malformed id.

Entry point assumptions: imported with this folder and the sibling ``atomic_write`` and
``run_lock`` libraries on ``sys.path``. Reads no environment; touches only
the state folder it is handed.
"""

from __future__ import annotations

import collections
import errno
import json
import os
import stat
import time
from collections.abc import Collection, Iterator, Mapping
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Final, NamedTuple

import atomic_write
import run_lock

from dk_actions import RUN
from dk_spool import JOB_ID_PATTERN, PRIVATE_FILE_MODE, make_private_dir

#: The history file's name inside the state folder.
HISTORY_NAME: Final = "history.jsonl"
#: The history lock's file name inside the state folder.
HISTORY_LOCK_NAME: Final = "history.lock"
#: How long an append or a forget waits for the history lock before it gives up. Each
#: holder keeps it for one write or one rewrite, so a wait this long means a stuck holder.
LOCK_WAIT_SECONDS: float = 10.0
#: How often a waiter tries the history lock again.
_LOCK_POLL_SECONDS: Final = 0.01
#: The largest history a read takes whole; a larger one is refused (``ReadRefused``).
#: A record runs a few hundred bytes, so this holds about a million runs, decades of a
#: hundred a day, while bounding what a read may cost. Not ``Final``: a test lowers it.
MAX_HISTORY_BYTES: int = 256 * 1024 * 1024
#: What the append opens with: read and write (the last byte is read first), appending,
#: created when missing, never through a link, and never waiting on a pipe. Each flag
#: only where the host has it; the descriptor is checked for a regular file after.
_APPEND_FLAGS: Final = (
    os.O_RDWR
    | os.O_APPEND
    | os.O_CREAT
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
)
_NEWLINE: Final = b"\n"
_STRING_FIELDS: Final = ("job_id", "item", "summary", "started", "ended", "action")
_VALUES_KEY: Final = "values"
_RECORD_PATH_KEY: Final = "record"
_RECORD_BASE_KEY: Final = "record_base"
_PARENT_PART: Final = ".."
#: The one key of a cleared line: the item whose newest run `forget` removed.
CLEARED_KEY: Final = "cleared_newest"


class HistoryError(ValueError):
    """A history line that is not a record, with a message naming why."""


@dataclass(frozen=True)
class Record:
    """One finished item: its job, what ran on, how it ended, and when (ISO UTC).

    *action* is the manifest action run; *values* the named groups and sums the summary
    was filled from; *record* the run's own record file, relative to the item, or None;
    *record_base* the absolute folder *record* is relative to instead, when the action's
    record rule reads it under a `folder` setting, else None.
    """

    job_id: str
    item: str
    exit_code: int
    summary: str
    started: str
    ended: str
    action: str = RUN
    values: Mapping[str, str] = field(default_factory=dict)
    record: str | None = None
    record_base: str | None = None


class HistoryView(NamedTuple):
    """The last records read, oldest first, and how many lines were not records.

    *cleared* names each item whose newest run `forget` removed, with no record of it
    since, in the order their cleared lines stand; *total* counts every record the file
    holds, past the limit too. Both are read from the whole file. A cleared line is not
    counted as skipped.
    """

    records: list[Record]
    skipped: int
    cleared: tuple[str, ...] = ()
    total: int = 0


_RECORD_KEYS: Final = frozenset(each.name for each in fields(Record))
#: The keys a line written before actions existed holds; every later key is optional.
_REQUIRED_KEYS: Final = frozenset(
    ("job_id", "item", "exit_code", "summary", "started", "ended")
)


def format_record(record: Record) -> str:
    """*record* as one JSON line, newline excluded; ASCII, so it never holds one.

    ``record_base`` is left out when None, so a line without one is the line the kit
    wrote before the field existed.
    """
    document = asdict(record)
    if record.record_base is None:
        del document[_RECORD_BASE_KEY]
    return json.dumps(document, ensure_ascii=True)


def append(state: Path, record: Record) -> None:
    """Append *record* to the history in one write, under the history lock.

    Raises OSError on a short write, when the lock stays held past
    ``LOCK_WAIT_SECONDS``, or when the history is a link or no regular file.
    """
    make_private_dir(state)
    with take_history_lock(state):
        _append_line(state, (format_record(record) + "\n").encode("ascii"))


def _append_line(state: Path, data: bytes) -> None:
    """Append *data*, one whole line, in one ``O_APPEND`` write; OSError when short.

    A file whose last line has no newline (a torn line, or a hand edit) gets one first,
    in the same write, so the new line never joins it and is lost with it.
    """
    descriptor = _open_for_append(state / HISTORY_NAME)
    try:
        # The open mode applies only on create; an older, looser file is tightened too.
        # chmod on the descriptor (POSIX fchmod) rather than os.fchmod, which the
        # type checker's win32 pass does not know below Python 3.13.
        os.chmod(descriptor, PRIVATE_FILE_MODE)
        if _ends_mid_line(descriptor):
            data = _NEWLINE + data
        written = os.write(descriptor, data)
    finally:
        os.close(descriptor)
    if written != len(data):
        raise OSError(f"short write to the history: {written} of {len(data)} bytes")


def _open_for_append(path: Path) -> int:
    """*path* opened to append, or OSError when it is a link or no regular file.

    A link is refused by the open (``O_NOFOLLOW``), so an append never writes, or
    tightens the mode of, a file outside the state folder. A pipe is opened without
    waiting (``O_NONBLOCK``) and then refused, so the drainer never writes into one
    and loses the record, or blocks on it with the drain lock held.
    """
    try:
        descriptor = os.open(path, _APPEND_FLAGS, PRIVATE_FILE_MODE)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise OSError(f"the history is a link, not a file: {path.name}") from error
        raise
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise OSError(f"the history is not a regular file: {path.name}")
    return descriptor


def _read_whole(path: Path) -> bytes:
    """The history at *path*, read only from a regular file that is no link.

    Read through ``atomic_write.read_bytes_nofollow``, as the spool reads a job, so a
    pipe is refused rather than waited on, and a link is refused rather than followed;
    a file over ``MAX_HISTORY_BYTES`` is refused too. Each refusal is a ``ReadRefused``
    (an OSError); a missing file raises FileNotFoundError.
    """
    return atomic_write.read_bytes_nofollow(path, max_bytes=MAX_HISTORY_BYTES).data


def _ends_mid_line(descriptor: int) -> bool:
    """Whether the file open on *descriptor* is not empty and its last byte no newline.

    The history lock is held, so no append moves the end meanwhile; ``O_APPEND`` writes
    at the end whatever this seek leaves.
    """
    if os.fstat(descriptor).st_size == 0:
        return False
    os.lseek(descriptor, -1, os.SEEK_END)
    return os.read(descriptor, 1) != _NEWLINE


def history_lock_path(state: Path) -> Path:
    """The history lock's file for the state folder *state*."""
    return state / HISTORY_LOCK_NAME


def take_history_lock(state: Path) -> run_lock.Lock:
    """Take the private history lock, waiting up to ``LOCK_WAIT_SECONDS`` for it.

    Raises OSError when it is still held then. Polled, since ``run_lock`` never blocks.
    """
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        lock = run_lock.acquire(history_lock_path(state), private=True)
        if lock is not None:
            return lock
        if time.monotonic() >= deadline:
            raise OSError(f"the history lock was held past {LOCK_WAIT_SECONDS} s")
        time.sleep(_LOCK_POLL_SECONDS)


def forget(state: Path, job_ids: Collection[str]) -> int:
    """Remove the records of *job_ids* from the history; the number removed.

    Every other line, one that is not a record included, is kept byte for byte, except
    the cleared lines, which are written afresh: one for each item whose newest run goes
    while an older one stays, and each earlier one that still holds, before a torn last
    line. An id the history does not hold is ignored, and the running job is never in
    it. The file is replaced atomically, private, under the history lock, and only when
    a record goes; a missing history is left missing. Ids are not checked here: the CLI
    checks them. A history that is a link, no regular file, or over
    ``MAX_HISTORY_BYTES`` raises OSError (``ReadRefused``) and is left as it is.
    """
    path = state / HISTORY_NAME
    # lexists: a link is there, and must reach the read to be refused, not taken as none.
    if not os.path.lexists(path):
        return 0
    wanted = frozenset(job_ids)
    with take_history_lock(state):
        lines = [_Line.read(raw) for raw in _read_whole(path).split(_NEWLINE)]
        kept = [line for line in lines if line.job_id not in wanted]
        removed = len(lines) - len(kept)
        if removed:
            cleared = _live_cleared(lines) + _newest_gone(lines, wanted)
            data = _NEWLINE.join(_with_cleared_lines(kept, cleared))
            atomic_write.replace_bytes(path, data, mode=PRIVATE_FILE_MODE)
    return removed


class _Line(NamedTuple):
    """One raw history line, newline excluded, and what it holds.

    *record* is the record it holds, or None; *cleared* the item a cleared line names,
    or None. A line holding neither (torn, foreign, blank) has both None.
    """

    raw: bytes
    record: Record | None
    cleared: str | None

    @classmethod
    def read(cls, raw: bytes) -> _Line:
        """*raw* with what it holds."""
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return cls(raw, None, None)
        try:
            return cls(raw, parse_record(text), None)
        except HistoryError:
            return cls(raw, None, parse_cleared(text))

    @property
    def job_id(self) -> str | None:
        """The record's job id, or None when the line holds no record."""
        return None if self.record is None else self.record.job_id


def _live_cleared(lines: list[_Line]) -> list[str]:
    """The items of the cleared lines in *lines* that no later record supersedes.

    They come in the order the lines stand.
    """
    live: dict[str, None] = {}
    for line in lines:
        if line.record is not None:
            live.pop(line.record.item, None)
        elif line.cleared is not None:
            live[line.cleared] = None
    return list(live)


def _newest_gone(lines: list[_Line], wanted: frozenset[str]) -> list[str]:
    """The items whose newest record in *lines* is one of *wanted*.

    They come in the order those records stand.
    """
    newest: dict[str, str] = {}
    for line in lines:
        if line.record is not None:
            # Popped first, so the item moves to the end: the order is the newest runs'.
            newest.pop(line.record.item, None)
            newest[line.record.item] = line.record.job_id
    return [item for item, job_id in newest.items() if job_id in wanted]


def _with_cleared_lines(kept: list[_Line], cleared: list[str]) -> list[bytes]:
    """*kept*'s raw lines, with its cleared lines replaced by those of *cleared*.

    One line is written for each item of *cleared* that still has a record, each once,
    before the tail (the empty part after the final newline, or a torn line), so a later
    append lands after it and supersedes it. A last part that holds a record (a file with
    no final newline) is no tail: it joins the body, or a cleared line written before it
    would be superseded by it, and the file then ends with a newline. Nothing kept writes
    an empty file.
    """
    if not kept:
        return [b""]
    *head, last = kept
    tail = b"" if last.record is not None or last.cleared is not None else last.raw
    if last.record is not None:
        head.append(last)
    left = {line.record.item for line in kept if line.record is not None}
    body = [line.raw for line in head if line.cleared is None]
    marks = [
        format_cleared(item).encode("ascii")
        for item in dict.fromkeys(cleared)
        if item and item in left
    ]
    # A cleared line left last, with no newline after it, is written afresh among marks.
    return body + marks + [tail]


def recent(state: Path, limit: int) -> list[Record]:
    """The last *limit* records, oldest first; lines that are not records are skipped."""
    return read_history(state, limit).records


def read_history(state: Path, limit: int) -> HistoryView:
    """The last *limit* records, oldest first, and the count of lines skipped.

    A missing history is empty. Raises ValueError for a negative *limit*, and OSError
    (``ReadRefused``) for a history that is a link, no regular file, or over
    ``MAX_HISTORY_BYTES``.
    """
    if limit < 0:
        raise ValueError(f"limit must not be negative: {limit}")
    try:
        data = _read_whole(state / HISTORY_NAME)
    except FileNotFoundError:
        return HistoryView([], 0)
    kept: collections.deque[Record] = collections.deque(maxlen=limit)
    cleared: dict[str, None] = {}
    skipped = total = 0
    for raw in _lines(data):
        line = _Line.read(raw)
        if line.record is not None:
            kept.append(line.record)
            cleared.pop(line.record.item, None)
            total += 1
        elif line.cleared is not None:
            cleared[line.cleared] = None
        else:
            skipped += 1
    return HistoryView(list(kept), skipped, tuple(cleared), total)


def _lines(data: bytes) -> Iterator[bytes]:
    """*data*'s lines, newlines excluded: the empty part after a final newline is none.

    Yielded one at a time, found with ``find``: a history of bare newlines up to
    ``MAX_HISTORY_BYTES`` would otherwise build a list of hundreds of millions of lines.
    """
    start = 0
    while start < len(data):
        end = data.find(_NEWLINE, start)
        if end < 0:
            yield data[start:]
            return
        yield data[start:end]
        start = end + 1


# fuzz-target
def parse_record(line: str) -> Record:
    """The record one history *line* holds, or a HistoryError naming why."""
    try:
        document = json.loads(line)
    # ValueError covers JSONDecodeError; RecursionError is nesting past the stack.
    except (ValueError, RecursionError) as error:
        raise HistoryError(f"not valid JSON: {error}") from error
    if not isinstance(document, dict) or not (
        _REQUIRED_KEYS <= document.keys() <= _RECORD_KEYS
    ):
        raise HistoryError(
            f"not an object with {sorted(_REQUIRED_KEYS)} and only {sorted(_RECORD_KEYS)}"
        )
    exit_code = document["exit_code"]
    # bool is an int subclass, so it is refused by name.
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        raise HistoryError("exit_code must be an integer")
    if not all(isinstance(document.get(name, ""), str) for name in _STRING_FIELDS):
        raise HistoryError(f"{', '.join(_STRING_FIELDS)} must be strings")
    # Every id read here may reach `forget`, which refuses a whole batch for one bad id.
    if not JOB_ID_PATTERN.match(document["job_id"]):
        raise HistoryError(f"job_id must be a job id ({JOB_ID_PATTERN.pattern})")
    if not _is_string_map(document.get(_VALUES_KEY, {})):
        raise HistoryError("values must be an object of strings")
    path, base = checked_record_pair(
        document.get(_RECORD_PATH_KEY), document.get(_RECORD_BASE_KEY)
    )
    # A finished run's base is only ever written beside its record path.
    if path is None:
        base = None
    return Record(**{**document, _RECORD_PATH_KEY: path, _RECORD_BASE_KEY: base})


def format_cleared(item: str) -> str:
    """The cleared line for *item*, newline excluded; ASCII, so it never holds one."""
    return json.dumps({CLEARED_KEY: item}, ensure_ascii=True)


# fuzz-target
def parse_cleared(line: str) -> str | None:
    """The item a cleared *line* names, or None for any other line, a record included."""
    try:
        document = json.loads(line)
    # ValueError covers JSONDecodeError; RecursionError is nesting past the stack.
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or document.keys() != {CLEARED_KEY}:
        return None
    item = document[CLEARED_KEY]
    return item if isinstance(item, str) and item else None


def _is_string_map(value: object) -> bool:
    """Whether *value* is a JSON object whose every value is a string."""
    return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())


def checked_record_path(value: object) -> str | None:
    """*value* when it is a record path that stays inside the item's folder, else None.

    Kept: a non-empty string holding no NUL, with no leading/trailing/doubled slash and
    no ``..`` part. Anything else, None included, gives None.
    """
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    if any(part == "" or part == _PARENT_PART for part in value.split("/")):
        return None
    return value


def checked_record_base(value: object) -> str | None:
    """*value* when it is a record base: an absolute non-root path holding no NUL."""
    if not isinstance(value, str) or "\x00" in value or not value.startswith("/"):
        return None
    return value if value.strip("/") else None


def checked_record_pair(record: object, base: object) -> tuple[str | None, str | None]:
    """The record path *record* and its base *base*, as a reader keeps them.

    The path is kept by `checked_record_path`. A base that is given (not None) but fails
    `checked_record_base` drops the path with it: read against the item instead, the
    path would name another file than the run's.
    """
    checked = checked_record_base(base)
    if base is not None and checked is None:
        return None, None
    return checked_record_path(record), checked
