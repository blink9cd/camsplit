"""``running.json`` and the stop request: what the drainer is running, and a wish to stop it.

While the drainer runs a job it keeps ``<state>/running.json`` naming the job, its
action and item, when it started, the tool's process group, the drainer's own pid,
the latest progress text and the named groups it was filled from, the run's record
file once a streamed line names it, and the folder that file is relative to when the
action's record sits under a `folder` setting. A reader (the status document, ``stop``) needs no
lock: each write replaces the whole file in one rename, at mode ``0o600``. A Stop writes
``<state>/stop-request``, holding the job id alone, before it sends any signal, so the
drainer that sees the run end knows it was stopped rather than failed.

The file names a process group a signal will be sent to, so `read` returns None for
anything that is not exactly a `Running`: a pgid of 0 would aim a signal at the reader's
own group and one of 1 at every process it may signal, so both are refused. A file past
`MAX_RUNNING_BYTES` is refused too, so what a run's stdout puts in the file is bounded
when it is written: the progress text, each progress value and their total, and the
record path each have a cap, chosen so that even at their worst, every character escaped
to its longest JSON form, they leave room for the rest of the file (`write` keeps the
file under the reader's cap whatever it is handed, as a last resort).

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path``. Touches only the state folder it is handed.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Final

import atomic_write

from dk_actions import ProgressReading
from dk_history import checked_record_pair, checked_record_path
from dk_manifest_fields import cut_to_limit
from dk_spool import JOB_ID_PATTERN, PRIVATE_FILE_MODE, Job
from dk_view_spec import RECORD_GROUP, RecordSpec

#: The running file's name inside the state folder.
RUNNING_NAME: Final = "running.json"
#: The stop request's name inside the state folder.
STOP_NAME: Final = "stop-request"
#: The largest running file read; a bigger one is not a running file.
MAX_RUNNING_BYTES: Final = 64 * 1024
#: The smallest process group a running file may name (see the module docstring).
_LOWEST_PGID: Final = 2
_STRING_FIELDS: Final = ("job_id", "action", "item", "started")
_PID_FIELDS: Final = ("pgid", "drainer_pid")
_OPTIONAL_TEXT: Final = ("progress", "record")
#: A stop request is a job id and nothing more, so anything longer is not one.
_MAX_STOP_BYTES: Final = 64
#: The most characters of progress text kept, cut with an ellipsis. JSON escapes a
#: character to at most 12 bytes (an astral one, as a surrogate pair), so the text costs
#: at most 6 KiB of the file.
PROGRESS_LIMIT: Final = 512
#: The most characters of one progress value kept, cut with an ellipsis: a count needs
#: few, and the app reads only counts from them.
PROGRESS_VALUE_LIMIT: Final = 64
#: The most bytes the encoded progress values may take, whatever the number or length
#: of the pattern's group names: groups that would pass it are left out, in order.
PROGRESS_VALUES_BUDGET: Final = 8 * 1024
#: The longest record path kept, in characters (at most 12 KiB escaped); a longer one
#: is ignored like one that fails the check. A real path is shorter: macOS's own limit
#: is 1024 bytes.
RECORD_LIMIT: Final = 1024
#: The separators ``json.dumps`` puts between and inside an object's entries.
_ENTRY_SEPARATOR: Final = ", "
_KEY_SEPARATOR: Final = ": "
_EMPTY_OBJECT: Final = "{}"


@dataclass(frozen=True)
class Running:
    """The job a drainer is running now, as ``running.json`` holds it."""

    job_id: str
    action: str
    item: str
    started: str
    #: The tool's process group: the stream starts it in a session of its own.
    pgid: int
    drainer_pid: int
    #: The rendered progress template, or None before the first matching line.
    progress: str | None
    #: The run's record file, relative to the item, from its first streamed record
    #: line; None before one, or when the manifest has no record rule.
    record: str | None = None
    #: The progress pattern's named groups behind ``progress``, each as text (an
    #: unmatched one empty); None before the first matching line.
    progress_values: dict[str, str] | None = None
    #: The absolute folder ``record`` is relative to, when the action's record rule
    #: reads it under a `folder` setting; None reads it under the item.
    record_base: str | None = None


_KEYS: Final = frozenset(each.name for each in fields(Running))
#: The key a drainer from before the record was kept never wrote.
_RECORD_KEY: Final = "record"
#: The key a drainer from before the progress values were kept never wrote.
_VALUES_KEY: Final = "progress_values"
#: The key a drainer from before records under a setting never wrote.
_BASE_KEY: Final = "record_base"
#: The keys every running file holds: all but those older drainers left out.
_REQUIRED_KEYS: Final = _KEYS - {_RECORD_KEY, _VALUES_KEY, _BASE_KEY}


def write(state: Path, running: Running) -> None:
    """Replace ``running.json`` with *running*, whole, at mode ``0o600``.

    A file the reader would refuse is never written: past ``MAX_RUNNING_BYTES``, the
    progress is left out, then the record and its base too (see `_fitting_encoding`).
    """
    data = _fitting_encoding(running)
    atomic_write.replace_bytes(state / RUNNING_NAME, data, mode=PRIVATE_FILE_MODE)


def _fitting_encoding(running: Running) -> bytes:
    """*running* encoded within ``MAX_RUNNING_BYTES``, dropping what came from stdout.

    The caps `RunWatch` applies keep a run's own lines from ever reaching this, so it is
    the last resort for a Running built some other way. Raises ValueError when even the
    job alone would not fit (an item path tens of KiB long), before touching the disk;
    `RunWatch.on_start` then fails the job, since no one could stop the run.
    """
    unprogressed = replace(running, progress=None, progress_values=None)
    for candidate in (
        running,
        unprogressed,
        replace(unprogressed, record=None, record_base=None),
    ):
        data = json.dumps(_document(candidate), ensure_ascii=True).encode("ascii")
        if len(data) <= MAX_RUNNING_BYTES:
            return data
    raise ValueError(f"{RUNNING_NAME} would be larger than {MAX_RUNNING_BYTES} bytes")


def _document(running: Running) -> dict[str, object]:
    """*running* as the file's object; ``record_base`` only when set.

    Left out when None, as the history leaves it out, so a kit from before the base
    still reads the file of a job with none.
    """
    document = asdict(running)
    if running.record_base is None:
        del document[_BASE_KEY]
    return document


def read(state: Path) -> Running | None:
    """What ``running.json`` holds; None when it is absent, unreadable or not a Running."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / RUNNING_NAME, max_bytes=MAX_RUNNING_BYTES
        ).data
        document = json.loads(raw.decode("utf-8"))
    # OSError covers absent, a link and over the cap (ReadRefused); ValueError covers
    # bad JSON and bad UTF-8; RecursionError is nesting past the parser's stack.
    except (OSError, ValueError, RecursionError):
        return None
    return _as_running(document)


def _as_running(document: object) -> Running | None:
    """*document* as a Running, when every field is present and of its kind.

    ``record``, ``progress_values`` and ``record_base`` alone may be missing: a drainer
    from before each was kept never wrote it. A record that could reach outside the item
    reads as None, and a base that is no absolute path drops the record with it, as the
    history's do.
    """
    if not isinstance(document, dict):
        return None
    if not _REQUIRED_KEYS <= document.keys() <= _KEYS:
        return None
    if not all(isinstance(document[name], str) for name in _STRING_FIELDS):
        return None
    if not all(_is_pid(document[name]) for name in _PID_FIELDS):
        return None
    if not all(_is_text_or_none(document.get(name)) for name in _OPTIONAL_TEXT):
        return None
    if not _is_values_or_none(document.get(_VALUES_KEY)):
        return None
    if document["pgid"] < _LOWEST_PGID or not JOB_ID_PATTERN.match(document["job_id"]):
        return None
    record, base = checked_record_pair(
        document.get(_RECORD_KEY), document.get(_BASE_KEY)
    )
    return Running(**{**document, _RECORD_KEY: record, _BASE_KEY: base})


def _is_text_or_none(value: object) -> bool:
    """Whether *value* is a string or None."""
    return value is None or isinstance(value, str)


def _is_values_or_none(value: object) -> bool:
    """Whether *value* is None or an object whose every value is a string.

    JSON gives an object only string keys, so the values are all there is to check.
    """
    return value is None or (
        isinstance(value, dict)
        and all(isinstance(each, str) for each in value.values())
    )


def _is_pid(value: object) -> bool:
    """Whether *value* is a positive integer; bool, an int subclass, is refused by name."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def clear(state: Path) -> None:
    """Remove ``running.json``; already gone is fine."""
    (state / RUNNING_NAME).unlink(missing_ok=True)


def request_stop(state: Path, job_id: str) -> None:
    """Write ``stop-request`` naming *job_id*, whole, at mode ``0o600``.

    Raises ValueError, before touching the disk, for an id that is not a job id.
    """
    if not JOB_ID_PATTERN.match(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    data = job_id.encode("ascii")
    atomic_write.replace_bytes(state / STOP_NAME, data, mode=PRIVATE_FILE_MODE)


def stop_requested(state: Path, job_id: str) -> bool:
    """Whether ``stop-request`` names *job_id*; an absent or unreadable one names none."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / STOP_NAME, max_bytes=_MAX_STOP_BYTES
        ).data
    except OSError:
        return False
    return raw == job_id.encode("ascii")


def clear_stop(state: Path) -> None:
    """Remove ``stop-request``; already gone is fine."""
    (state / STOP_NAME).unlink(missing_ok=True)


#: Reads one stdout line as progress, or None when the line is not progress.
Render = Callable[[str], ProgressReading | None]


class RunWatch:
    """Keeps ``running.json`` in step with one run: the streamed seam's two callbacks.

    ``on_start`` writes the job with no progress; a failure there raises, which ends the
    run before it has done anything, since a run no one can stop must not go on.
    ``on_line`` rewrites the file only when *render* gives a new text or new values (a
    template need not show every group), or when the line is the run's first record
    line *record_spec* matches (its path checked as the history's is, and no longer than
    ``RECORD_LIMIT``; a line that fails either is ignored, and the first that passes is
    kept for good). The progress is cut to its caps first (`_with_progress`). A failure
    there is passed to *warn* and the run goes on, since killing a tool mid-write over a
    progress line would do more harm than a stale one. ``write`` cannot refuse the file
    there: dropping what came from stdout leaves what ``on_start`` already wrote.
    """

    def __init__(
        self,
        state: Path,
        job: Job,
        started: str,
        render: Render | None,
        warn: Callable[[str], None],
        record_spec: RecordSpec | None = None,
        record_base: str | None = None,
    ) -> None:
        """Watch *job*'s run, begun at *started*, rendering progress with *render*.

        *record_base* is the folder the run's record is read under, when not the item.
        """
        self._state = state
        self._job = job
        self._started = started
        self._render = render
        self._warn = warn
        self._record_spec = record_spec
        self._record_base = record_base
        self._record: str | None = None
        self._running: Running | None = None

    @property
    def record(self) -> str | None:
        """The run's record file, relative to the item, once a streamed line named it."""
        return self._record

    def on_start(self, pid: int) -> None:
        """Record the run's process group *pid*, with no progress yet."""
        running = Running(
            job_id=self._job.job_id,
            action=self._job.action,
            item=self._job.item_text,
            started=self._started,
            pgid=pid,
            drainer_pid=os.getpid(),
            progress=None,
            record=self._record,
            record_base=self._record_base,
        )
        write(self._state, running)
        self._running = running

    def on_line(self, line: str) -> None:
        """Rewrite the file when *line* gives new progress or the first record."""
        self._take_record(line)
        reading = None if self._render is None else self._render(line)
        if self._running is None:
            return
        running = replace(self._running, record=self._record)
        if reading is not None:
            running = _with_progress(running, reading)
        if running == self._running:
            return
        try:
            write(self._state, running)
        except OSError as error:
            # The type alone: the error's text may hold a path naming the home folder.
            self._warn(f"could not update {RUNNING_NAME}: {type(error).__name__}\n")
        else:
            self._running = running

    def _take_record(self, line: str) -> None:
        """Keep *line*'s record path when it is the first that passes the check."""
        if self._record is not None or self._record_spec is None:
            return
        match = self._record_spec.pattern.search(line)
        if match is not None:
            folder = match.group(RECORD_GROUP)
            if folder is None:
                return
            path = checked_record_path(f"{folder}/{self._record_spec.file}")
            if path is not None and len(path) <= RECORD_LIMIT:
                self._record = path


def _with_progress(running: Running, reading: ProgressReading) -> Running:
    """*running* carrying *reading*'s text and values, each cut to its cap."""
    return replace(
        running,
        progress=cut_to_limit(reading.text, PROGRESS_LIMIT),
        progress_values=_bounded_values(reading.values),
    )


def _bounded_values(values: Mapping[str, str]) -> dict[str, str]:
    """*values* each cut to ``PROGRESS_VALUE_LIMIT``, in order while they fit the budget.

    The size is counted as ``json.dumps`` encodes the object, so the kept values never
    take more than ``PROGRESS_VALUES_BUDGET`` bytes. A group that would pass it is left
    out and the next is tried, so one long group name cannot hide a later count.
    """
    kept: dict[str, str] = {}
    size = len(_EMPTY_OBJECT)
    for name, value in values.items():
        cut = cut_to_limit(value, PROGRESS_VALUE_LIMIT)
        cost = _encoded_length(name) + len(_KEY_SEPARATOR) + _encoded_length(cut)
        if kept:
            cost += len(_ENTRY_SEPARATOR)
        if size + cost <= PROGRESS_VALUES_BUDGET:
            kept[name] = cut
            size += cost
    return kept


def _encoded_length(text: str) -> int:
    """How many bytes *text* takes as a JSON string, quotes and escapes included."""
    return len(json.dumps(text, ensure_ascii=True))
