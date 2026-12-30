"""The spool queue: one job file per dropped item and action, taken in arrival order.

A drop enqueues one small JSON file per item into ``pending/``; the one drainer lists
them oldest first, claims each by moving it to ``running/``, and removes it when the run
is over. A job left in ``running/`` by a drainer that was stopped is listed by
`stranded`, for the next drainer to record; it never goes back to ``pending/``. A file
in either folder that is not a job is moved to ``rejected/`` and skipped, so one bad
file never stops the queue. That includes a link, a pipe, or anything else that is not
a regular file: a job is read only from the regular file its own name names, so a pipe
can never block the drainer while it holds the drain lock.

A job file names its item and the action to run on it; one written before actions
existed names the item alone and means the `run` action. A job still waiting in
``pending/`` can be removed (`remove_waiting`), without the drain lock; a claimed one
cannot, and the drainer skips a job removed after it was listed (`claim_waiting`).

A job id is ``f"{nanoseconds:020d}-{8 hex digits}"``: zero-padded, so ids sort as text in
arrival order, with a random tail so two drops in the same nanosecond cannot collide.

Entry point assumptions: imported with this folder and the sibling ``atomic_write``
library on ``sys.path`` (the caller puts it there; this module never locates it). It
reads no environment; it touches only the state folder it is handed.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

import atomic_write
from dk_actions import ACTION_NAME_PATTERN, RUN

#: The mode of the state folder and each of its subfolders: the owner's alone.
PRIVATE_DIR_MODE: Final = 0o700
#: The mode each job file is created with.
PRIVATE_FILE_MODE: Final = 0o600
#: The largest job file read; a bigger one is rejected unread.
MAX_JOB_BYTES: Final = 64 * 1024
#: The shape of a job id, and so of a job file's name before ``.json``.
JOB_ID_PATTERN: Final = re.compile(r"\A[0-9]{20}-[0-9a-f]{8}\Z")
#: One past the largest clock reading a 20-digit id can hold.
_CLOCK_LIMIT: Final = 10**20
_JOB_SUFFIX: Final = ".json"
_PENDING: Final = "pending"
_RUNNING: Final = "running"
_REJECTED: Final = "rejected"
_ID_TOKEN_BYTES: Final = 4
_ITEM_KEY: Final = "item"
_ACTION_KEY: Final = "action"
_FILE_KEY: Final = "file"
_JOB_KEYS: Final = frozenset({_ITEM_KEY, _ACTION_KEY, _FILE_KEY})


class JobError(ValueError):
    """A file in the queue that is not a job, with a message naming why."""


@dataclass(frozen=True)
class Job:
    """One queued item: its id, the item (absolute, or None for a global action), its job file, and its action."""

    job_id: str
    item: Path | None
    path: Path
    #: The manifest action to run; a job file without one is a run.
    action: str = RUN
    #: Optional local file chosen for a `pick_file` action; None for normal jobs.
    file: Path | None = None

    @property
    def item_text(self) -> str:
        """The item as stored in status/running/history: its path, or empty for global."""
        return "" if self.item is None else str(self.item)


def is_win32() -> bool:
    """Whether the current runtime platform is Windows."""
    return sys.platform == "win32"


def state_dir(
    name: str,
    home: Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """The state folder for the tool *name* under *home* (or ``%LOCALAPPDATA%`` on Windows)."""
    if is_win32():
        if environ is not None:
            local_app_data = environ.get("LOCALAPPDATA", "").strip()
            if local_app_data:
                return Path(local_app_data) / f"{name}-dock"
        elif home == Path.home():
            local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
            if local_app_data:
                return Path(local_app_data) / f"{name}-dock"
        return home / "AppData" / "Local" / f"{name}-dock"
    return home / "Library" / "Application Support" / f"{name}-dock"


def make_private_dir(path: Path) -> None:
    """Make *path* (and missing parents) and hold it at mode 0o700 on POSIX."""
    path.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    if sys.platform != "win32":
        # mkdir's mode is masked by the umask and ignored for an existing folder.
        path.chmod(PRIVATE_DIR_MODE)


def _make_layout(state: Path) -> None:
    """Make the state folder and its three queue folders, all private."""
    make_private_dir(state)
    for folder in (_PENDING, _RUNNING, _REJECTED):
        make_private_dir(state / folder)


def enqueue(
    state: Path,
    items: Sequence[Path],
    clock_ns: Callable[[], int],
    *,
    action: str = RUN,
    file: Path | None = None,
) -> list[Job]:
    """Queue one job per item, in the order given, each for *action*; return the jobs.

    Each item is resolved to an absolute path now, so the run does not depend on the
    dropping process's folder. Ids within one call strictly increase even when
    *clock_ns* does not move. Raises ValueError for a clock reading a 20-digit id
    cannot hold, an *action* outside the action-name rule, or a job file larger than
    MAX_JOB_BYTES (either of which a listing would reject), and FileExistsError should
    a job's name already be taken. Whether the manifest declares *action* is the
    drainer's check, not this one's. It is not all-or-nothing: when it raises partway,
    the jobs already written stay queued, though the caller never receives them.
    """
    if ACTION_NAME_PATTERN.match(action) is None:
        raise ValueError(f"not an action name: {action!r}")
    _make_layout(state)
    resolved_file = None if file is None else _resolve_path(file, "file")
    jobs: list[Job] = []
    previous = -1
    for item in items:
        reading = clock_ns()
        stamp = max(reading, previous + 1)
        if reading < 0 or stamp >= _CLOCK_LIMIT:
            raise ValueError(f"clock reading out of range for a job id: {reading}")
        previous = stamp
        jobs.append(
            _write_job(
                state,
                stamp,
                _resolve_path(item, "item"),
                action,
                file=resolved_file,
            )
        )
    return jobs


def _resolve_path(path: Path, label: str) -> Path:
    """Resolve *path* to an absolute path; convert symlink loops/OS errors to JobError."""
    try:
        return path.resolve()
    except (OSError, RuntimeError) as error:
        # Python 3.12 raises RuntimeError on symlink loops in Path.resolve().
        raise JobError(f"{label} path could not be resolved: {error}") from error


def enqueue_global(
    state: Path,
    clock_ns: Callable[[], int],
    *,
    action: str,
) -> Job:
    """Queue one global job (no item) for *action*; return the job."""
    if ACTION_NAME_PATTERN.match(action) is None:
        raise ValueError(f"not an action name: {action!r}")
    _make_layout(state)
    reading = clock_ns()
    if reading < 0 or reading >= _CLOCK_LIMIT:
        raise ValueError(f"clock reading out of range for a job id: {reading}")
    return _write_job(state, reading, None, action)


def _write_job(
    state: Path,
    stamp: int,
    item: Path | None,
    action: str,
    *,
    file: Path | None = None,
) -> Job:
    """Create the job file for *item* and *action*, whole, with the id *stamp* begins."""
    job_id = f"{stamp:020d}-{secrets.token_hex(_ID_TOKEN_BYTES)}"
    path = state / _PENDING / f"{job_id}{_JOB_SUFFIX}"
    document = {_ITEM_KEY: "" if item is None else str(item), _ACTION_KEY: action}
    if file is not None:
        document[_FILE_KEY] = str(file)
    data = json.dumps(document).encode("utf-8")
    if len(data) > MAX_JOB_BYTES:
        raise ValueError(f"the job would be larger than {MAX_JOB_BYTES} bytes")
    atomic_write.create_bytes(path, data, mode=PRIVATE_FILE_MODE)
    return Job(job_id, item, path, action, file=file)


def remove_waiting(state: Path, job_id: str) -> bool:
    """Remove the job *job_id* from ``pending/``; whether there was one to remove.

    False when it is not waiting: claimed (in ``running/``), finished, or never queued;
    a claimed job is never touched. Raises ValueError, before touching the disk, for an
    id that is not a job id, so no name can reach outside ``pending/``.

    Takes no lock: the unlink itself settles a race with a drainer's claim
    (`claim_waiting`), which moves the same file out of ``pending/``, so exactly one of
    the two finds it. Holding the drain lock instead would turn away a drainer that
    tried it meanwhile, and so strand a job queued just then.
    """
    if not JOB_ID_PATTERN.match(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    try:
        (state / _PENDING / f"{job_id}{_JOB_SUFFIX}").unlink()
    except FileNotFoundError:
        return False
    return True


def is_claimed(state: Path, job_id: str) -> bool:
    """Whether the job *job_id* is claimed: its file is in ``running/``.

    Reads and moves nothing, so any caller may ask. Raises ValueError, before touching
    the disk, for an id that is not a job id, so no name can reach outside ``running/``.
    """
    if not JOB_ID_PATTERN.match(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    return (state / _RUNNING / f"{job_id}{_JOB_SUFFIX}").is_file()


def pending(state: Path) -> list[Job]:
    """The queued jobs, oldest first.

    A file that is not a job is moved to ``rejected/`` and left out. Hidden files (a job
    still being written) are left alone, and an entry that vanishes mid-listing is
    skipped. Jobs in ``running/`` are never listed here (see `stranded`). This is the
    lock holder's call; a caller without the lock uses `pending_names`.
    """
    _make_layout(state)
    return _list_jobs(state, _PENDING)


def stranded(state: Path) -> list[Job]:
    """The jobs left in ``running/``, oldest first, each at its path there.

    A job is in ``running/`` only while a drainer runs it, so one found there by a
    drainer that has just taken the drain lock was stranded: its drainer was stopped
    before it finished. Call only while holding the drain lock. Listed the way `pending`
    lists, so a file there that is not a job is moved to ``rejected/``.
    """
    _make_layout(state)
    return _list_jobs(state, _RUNNING)


def _list_jobs(state: Path, folder: str) -> list[Job]:
    """The jobs in the queue folder *folder*, oldest first; set aside what is not one."""
    jobs: list[Job] = []
    for path in _visible_entries(state / folder):
        try:
            jobs.append(parse_job(path, _read_capped(path)))
        except FileNotFoundError:
            # Gone since the listing: another process took it, so there is nothing to do.
            continue
        except (OSError, JobError):
            _reject(path, state / _REJECTED)
    return sorted(jobs, key=lambda job: job.job_id)


def pending_names(state: Path) -> list[str]:
    """The job file names in ``pending/``, oldest first, for a caller without the lock.

    Lists only: reads no file, moves nothing and changes no mode, so it is safe beside
    a running drainer. A name here may not be a valid job (only ``pending`` checks),
    and a missing ``pending/`` folder gives an empty list.
    """
    try:
        names = [path.name for path in _visible_entries(state / _PENDING)]
    except FileNotFoundError:
        return []
    return sorted(name for name in names if name.endswith(_JOB_SUFFIX))


def _reject(path: Path, rejected: Path) -> None:
    """Move *path* into *rejected* under a fresh name, unless it has already gone.

    The random suffix keeps an earlier reject of the same name, file or folder, from
    being overwritten or from blocking the move.
    """
    target = rejected / f"{path.name}.{secrets.token_hex(_ID_TOKEN_BYTES)}"
    try:
        os.replace(path, target)
    except FileNotFoundError:
        # Gone since the listing: nothing left to set aside.
        return


def _visible_entries(folder: Path) -> list[Path]:
    """The entries in *folder* whose names do not start with a dot."""
    return [path for path in folder.iterdir() if not path.name.startswith(".")]


def _read_capped(path: Path) -> bytes:
    """The job file *path*, read only when it is a regular file, no link, within the cap.

    Read through ``atomic_write.read_bytes_nofollow``, as the status reads a waiting job,
    so a pipe named like a job is refused rather than opened: a plain open would block
    until a writer came, with the drain lock held. Anything refused raises OSError
    (``ReadRefused``), and `_list_jobs` sets it aside as it does a malformed job.
    """
    return atomic_write.read_bytes_nofollow(path, max_bytes=MAX_JOB_BYTES).data


# fuzz-target
def parse_job(path: Path, raw: bytes) -> Job:
    """The job the file at *path* holding *raw* stands for, or a JobError naming why.

    The name must be ``<job id>.json``; the contents ``{"item": <absolute path>}``
    with an optional ``"action": <name>`` (absent means `run`) that fully matches
    ACTION_NAME_PATTERN, UTF-8 JSON no larger than MAX_JOB_BYTES.
    """
    job_id = path.name.removesuffix(_JOB_SUFFIX)
    if not path.name.endswith(_JOB_SUFFIX) or not JOB_ID_PATTERN.match(job_id):
        raise JobError(f"the name is not a job id followed by .json: {path.name!r}")
    if len(raw) > MAX_JOB_BYTES:
        raise JobError(f"the job is larger than {MAX_JOB_BYTES} bytes")
    try:
        document = json.loads(raw.decode("utf-8"))
    # ValueError covers JSONDecodeError and UnicodeDecodeError; RecursionError is
    # nesting deeper than the parser's stack.
    except (ValueError, RecursionError) as error:
        raise JobError(f"the job is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise JobError("the job must be a JSON object")
    if _ITEM_KEY not in document or not document.keys() <= _JOB_KEYS:
        raise JobError(
            "the job must hold item, and optionally action and file, and nothing else"
        )
    action = document.get(_ACTION_KEY, RUN)
    # The name lands in history and a notification, so it is held to the manifest's
    # own rule here rather than trusted at any length or with any characters.
    if not isinstance(action, str) or ACTION_NAME_PATTERN.match(action) is None:
        raise JobError(f"action must be an action name ({ACTION_NAME_PATTERN.pattern})")
    file_path = _file_path(document[_FILE_KEY]) if _FILE_KEY in document else None
    return Job(
        job_id,
        _item_path(document[_ITEM_KEY], allow_empty=_ACTION_KEY in document),
        path,
        action,
        file=file_path,
    )


def _file_path(value: object) -> Path:
    """*value* as an absolute file path holding no NUL."""
    if not isinstance(value, str) or "\x00" in value or not os.path.isabs(value):
        raise JobError("file must be an absolute path")
    return Path(value)


def _item_path(value: object, *, allow_empty: bool = False) -> Path | None:
    """*value* as an absolute path holding no NUL, or None for an empty global item."""
    if allow_empty and value == "":
        return None
    if not isinstance(value, str) or "\x00" in value or not os.path.isabs(value):
        raise JobError("item must be an absolute path")
    return Path(value)


def claim(job: Job) -> Job:
    """Move *job* from ``pending/`` to ``running/``; return it at its new path."""
    running = job.path.parent.parent / _RUNNING / job.path.name
    os.replace(job.path, running)
    return replace(job, path=running)


def claim_waiting(job: Job) -> Job | None:
    """Claim *job* as `claim` does; None when it left ``pending/`` since it was listed.

    A job removed (`remove_waiting`) between the listing and the claim is simply not
    run: the unlink won the race, and nothing of it is left to record.
    """
    try:
        return claim(job)
    except FileNotFoundError:
        return None


def finish(job: Job) -> None:
    """Remove a claimed *job*'s file: its run is over."""
    job.path.unlink()
