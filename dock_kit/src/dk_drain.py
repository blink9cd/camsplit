"""The drainer: runs a tool's command on each queued item, one at a time, oldest first.

Holding the private drain lock on ``<state>/drain.lock``, the drainer loops: take the
oldest pending job, claim it, run it, append its history record, post its notification,
finish it, until the queue is empty. Then it releases the lock and checks the queue once
more, without the lock; if anything arrived it tries the lock again and goes on.

Why no job is stranded at the handoff: an enqueuer always writes its job before it tries
the lock. A job written while the drainer holds the lock is either seen by the drainer's
next listing or, if it lands after the last one, by the re-check after release; and if
the enqueuer's own try came while the lock was still held, the drainer's re-check is
what runs it. If someone else takes the freed lock first, that holder runs it. A job is
claimed before it runs, so one left in ``running/`` was stranded by a drainer stopped
mid-run (Stop from Finder's gear, or a crash): the next drainer, just past the lock,
records it as stopped and removes it, and never runs it again. A remove takes no lock,
so it never turns a drainer away; a job it unlinks after the listing fails its claim and
is skipped (``dk_spool.claim_waiting``).

While a job runs, ``running.json`` names it, its process group and its latest progress
(``dk_running``); the file is removed however the run ends. A stop request naming the
job (``dk_stop``) makes its record a stop, whatever the tool's exit. A drainer just past
the lock removes any ``running.json`` or stop request a stopped drainer left, since
nothing of its own runs yet.

Every outside effect is a seam (`Seams`): tests pass fakes, so no test starts a tool or
shows a notification. ``real_run_item`` (``dk_stream.run_streamed``) is the one real
process seam.

Entry point assumptions: imported with ``src/`` and the sibling ``run_lock``,
``bounded_run`` and ``atomic_write`` libraries on ``sys.path`` (the caller puts them
there; this module never locates them). Touches only the state folder it is handed.
"""

from __future__ import annotations

import functools
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, NamedTuple, Protocol

import run_lock

import dk_ask
import dk_handoff
import dk_history
import dk_notify
import dk_running
import dk_spool
from dk_actions import PYTHON_ROLE_DEFAULT
from dk_argv import action_argv
from dk_drain_settings import job_settings

# Re-exported (the `as` form marks it so): callers keep `dk_drain.refusal_reason`.
from dk_drain_reasons import refusal_reason as refusal_reason
from dk_drain_reasons import stderr_reason as stderr_reason
from dk_drain_reasons import write_through as write_through
from dk_manifest import Manifest, ManifestError, render_summary, summary_values
from dk_stream import (
    OnLine,
    OnStart,
    StreamedRun,
    read_progress,
    record_path,
    run_streamed,
)

#: The drain lock's file name inside the state folder.
LOCK_NAME: Final = "drain.lock"
#: The exit code recorded for a run killed at the manifest's timeout.
TIMED_OUT_EXIT: Final = -1
#: The exit code recorded for a job that raised while being handled (an unreadable item,
#: a command that could not start, any other error inside that one job).
COULD_NOT_RUN_EXIT: Final = -2
#: The exit code recorded for an item the manifest does not take.
REFUSED_EXIT: Final = -3
#: The exit code recorded for a job stopped before it finished: one found stranded in
#: ``running/`` (its drainer was stopped), or one a Stop asked to end.
STOPPED_EXIT: Final = -4
#: The summary recorded and notified for a stopped job.
STOPPED_SUMMARY: Final = "stopped before it finished"
#: The summary of a job whose command names an interpreter role the drainer lacks.
MISSING_INTERPRETER: Final = "could not run: missing interpreter"
_ISO_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"
#: The values of an outcome whose summary was never read; read-only, as it is shared.
_NO_VALUES: Final[Mapping[str, str]] = MappingProxyType({})


class DrainStopped(Exception):
    """The drain stopped on an error outside any one job; the lock is already released.

    *records* holds the items run before the stop, in run order; *cause* is the error.
    """

    def __init__(self, records: list[dk_history.Record], cause: Exception) -> None:
        """Hold the *records* run before the stop and the *cause* that stopped it."""
        super().__init__(f"queue stopped: {type(cause).__name__}: {cause}")
        self.records = records
        self.cause = cause


class HeldLock(Protocol):
    """A lock this process holds; ``release`` drops it."""

    def release(self) -> None:
        """Drop the lock."""


#: Takes the lock at a path without waiting: the held lock, or None when another has it.
Acquire = Callable[[Path], HeldLock | None]
#: Each interpreter role's path, ``""`` (`{python}`) among them.
Pythons = Mapping[str, str]
#: What one finished run of the tool gave; the name the drainer's tests build it by.
ItemRun = StreamedRun
#: The real process seam: the tool in a session of its own, its stdout streamed.
real_run_item: Final = run_streamed


def acquire_private(path: Path) -> HeldLock | None:
    """Take the private ``run_lock`` on *path* without waiting; None when held."""
    return run_lock.acquire(path, private=True)


@dataclass(frozen=True)
class Seams:
    """Everything the drainer does outside its state folder, replaceable in tests."""

    #: Runs one argv under a timeout, handing its pid and each stdout line to the two
    #: callbacks, and capturing both streams; raises TimeoutExpired (``real_run_item``).
    run_item: Callable[[Sequence[str], float, OnStart, OnLine], StreamedRun]
    #: Runs a notification or hand-off argv (``dk_notify.Runner``).
    notify: dk_notify.Runner
    #: The time in nanoseconds, for job ids.
    clock_ns: Callable[[], int]
    #: The time as ISO UTC text, for history records.
    now_iso: Callable[[], str]
    #: Takes the drain lock.
    acquire: Acquire = acquire_private
    #: Runs a large drop's question (``dk_ask``); a no unless a real run replaces it.
    ask: dk_notify.Runner = dk_ask.decline


def lock_path(state: Path) -> Path:
    """The drain lock's file for the state folder *state*."""
    return state / LOCK_NAME


def drain(
    manifest: Manifest,
    state: Path,
    python: str,
    seams: Seams,
    *,
    roles: Pythons | None = None,
) -> int:
    """Run every queued item; the number run, or 0 when another drainer holds the lock."""
    return len(drain_records(manifest, state, python, seams, roles=roles))


def drain_records(
    manifest: Manifest,
    state: Path,
    python: str,
    seams: Seams,
    *,
    roles: Pythons | None = None,
    roles_note: str | None = None,
) -> list[dk_history.Record]:
    """Run every queued item, handing off safely at the end; the records, in run order.

    *python* fills `{python}` and *roles* each `{python:<role>}`; a ``""`` entry in
    *roles* takes *python*'s place. A job whose command names a role neither gives
    fails alone, as `MISSING_INTERPRETER`, followed by *roles_note* in parentheses when
    one is given (why the roles are fewer than recorded, say).

    Empty when another drainer holds the lock: that drainer runs the queue. An error
    inside one job fails that job alone (see `_outcome`). An error outside any job
    (taking the lock, listing the queue, appending the history) posts one "queue
    stopped" notification, since a Finder user sees nothing else, and raises
    DrainStopped carrying the records made so far, with the lock released.
    """
    records: list[dk_history.Record] = []
    missing = MISSING_INTERPRETER + ("" if roles_note is None else f" ({roles_note})")
    pythons = _Interpreters({PYTHON_ROLE_DEFAULT: python, **(roles or {})}, missing)
    try:
        _drain_handing_off(manifest, state, pythons, seams, records)
    except Exception as error:
        title = manifest.action_title
        dk_notify.notify(title, f"queue stopped: {type(error).__name__}", seams.notify)
        raise DrainStopped(records, error) from error
    return records


def _drain_handing_off(
    manifest: Manifest,
    state: Path,
    pythons: _Interpreters,
    seams: Seams,
    records: list[dk_history.Record],
) -> None:
    """Take the lock, drain, release, and re-check; add each record to *records*."""
    while True:
        lock = seams.acquire(lock_path(state))
        if lock is None:
            return
        try:
            _drain_held(manifest, state, pythons, seams, records)
        finally:
            lock.release()
        # Without the lock now: a job that arrived after the last listing is ours to run
        # unless the next try loses to a drainer that will run it instead.
        if not dk_spool.pending_names(state):
            return


def _drain_held(
    manifest: Manifest,
    state: Path,
    pythons: _Interpreters,
    seams: Seams,
    records: list[dk_history.Record],
) -> None:
    """Run jobs until the queue is empty; call only while holding the drain lock."""
    # Only here, just past the lock: from now on running/ holds only our own claims.
    _record_stranded(manifest, state, seams, records)
    # Nothing of ours runs yet, so these are a stopped drainer's leftovers.
    dk_running.clear(state)
    dk_running.clear_stop(state)
    jobs = dk_spool.pending(state)
    while jobs:
        # None when a remove took the job since the listing: skip it, run the rest.
        claimed = dk_spool.claim_waiting(jobs[0])
        if claimed is not None:
            records.append(_run_job(manifest, state, pythons, seams, claimed))
        jobs = dk_spool.pending(state)


def _record_stranded(
    manifest: Manifest, state: Path, seams: Seams, records: list[dk_history.Record]
) -> None:
    """Record, remove, and notify each job a stopped drainer left in ``running/``.

    The kit cannot tell a deliberate Stop from a crash, so both are recorded the same
    way and neither is run again. A failure on one job leaves its file for the next
    drainer and goes on: no single item may block the queue.
    """
    # Read before the caller clears it: the stopped drainer's record path, if any.
    left = dk_running.read(state)
    for job in dk_spool.stranded(state):
        kept = left if left is not None and left.job_id == job.job_id else None
        try:
            _record_stopped(manifest, state, seams, job, records, kept)
        except Exception as error:
            # Its file stays in running/, so the next drainer tries again; the queue and
            # the other stranded jobs go on. The type alone, as for a job that cannot
            # run: the error's text may hold a path naming the home folder.
            write_through(
                f"could not record stranded {job.job_id}: {type(error).__name__}\n"
            )


def _record_stopped(
    manifest: Manifest,
    state: Path,
    seams: Seams,
    job: dk_spool.Job,
    records: list[dk_history.Record],
    left: dk_running.Running | None,
) -> None:
    """Record *job* as stopped, add it to *records*, and notify it.

    The record keeps the record path and base that *left* (the stopped drainer's
    running file for this job) named, or none without one.

    Removed before notified: a file that cannot be removed is recorded again by each
    later drainer, but the person is not notified again on every drain.
    """
    now = seams.now_iso()
    record = dk_history.Record(
        job_id=job.job_id,
        item=job.item_text,
        exit_code=STOPPED_EXIT,
        summary=STOPPED_SUMMARY,
        started=now,
        ended=now,
        action=job.action,
    )
    if left is not None:
        record = _with_record(record, left.record, left.record_base)
    dk_history.append(state, record)
    records.append(record)
    try:
        dk_spool.finish(job)
    except FileNotFoundError:
        # Already gone, which is all removing it was for.
        pass
    _announce(manifest, state, job, STOPPED_SUMMARY, seams)


def _announce(
    manifest: Manifest, state: Path, job: dk_spool.Job, summary: str, seams: Seams
) -> None:
    """Announce *job*'s *summary* (``dk_handoff.announce``), and say which way it went."""
    action = manifest.actions.get(job.action)
    title = (
        job.item.name
        if job.item is not None
        else (job.action if action is None else action.label)
    )
    answer = dk_handoff.announce(
        manifest, state, title, summary, job.job_id, seams.notify
    )
    write_through(f"announced {job.job_id}: {answer}\n")


def _run_job(
    manifest: Manifest,
    state: Path,
    pythons: _Interpreters,
    seams: Seams,
    job: dk_spool.Job,
) -> dk_history.Record:
    """Run, record, notify, and finish one claimed job; return its record.

    A stop request naming the job makes its record a stop, whatever the tool's exit;
    the request is removed however this ends, once the record has read it.
    """
    started = seams.now_iso()
    try:
        outcome = _outcome(manifest, state, pythons, seams, job, started)
        if dk_running.stop_requested(state, job.job_id):
            outcome = outcome._replace(exit_code=STOPPED_EXIT, summary=STOPPED_SUMMARY)
        # After the outcome is settled, so a stderr that cannot be written never changes it.
        write_through(outcome.stderr)
        record = dk_history.Record(
            job_id=job.job_id,
            item=job.item_text,
            exit_code=outcome.exit_code,
            summary=outcome.summary,
            started=started,
            ended=seams.now_iso(),
            action=job.action,
            # A plain dict, as the history writes it as JSON.
            values=dict(outcome.values),
        )
        record = _with_record(record, outcome.record, outcome.record_base)
        dk_history.append(state, record)
        # The title is the item's own name, never its path, which would name the home
        # folder. The installed app gets the result when it may post it (dk_handoff).
        _announce(manifest, state, job, outcome.summary, seams)
        dk_spool.finish(job)
    finally:
        dk_running.clear_stop(state)
    return record


def _with_record(
    record: dk_history.Record, path: str | None, base: str | None
) -> dk_history.Record:
    """*record* naming the run's record *path*, and *base* only beside a path."""
    return replace(record, record=path, record_base=None if path is None else base)


class _Interpreters(NamedTuple):
    """Each role's interpreter, and the summary of a job naming a role it lacks."""

    paths: Pythons
    missing: str


class _Outcome(NamedTuple):
    """What handling one item came to.

    Its exit code and one-line summary; the stderr the tool wrote (``None`` when it did
    not run), for writing through afterward; the values the summary was filled from;
    the run's record file, relative to the item or to *record_base* when set.
    """

    exit_code: int
    summary: str
    stderr: str | bytes | None
    values: Mapping[str, str] = _NO_VALUES
    record: str | None = None
    record_base: str | None = None


def _outcome(
    manifest: Manifest,
    state: Path,
    pythons: _Interpreters,
    seams: Seams,
    job: dk_spool.Job,
    started: str,
) -> _Outcome:
    """The outcome of running *job*'s action, begun at *started*, or of refusing it.

    Never raises an Exception: one item may never block the queue, so anything raised
    from the accept check through the summary is this item's failure. The summary names
    the error's type alone, since its text may hold a path naming the home folder.
    """
    try:
        return _run_or_refuse(manifest, state, pythons, seams, job, started)
    except Exception as error:
        return _Outcome(
            COULD_NOT_RUN_EXIT, f"could not run: {type(error).__name__}", None
        )


def _run_or_refuse(
    manifest: Manifest,
    state: Path,
    pythons: _Interpreters,
    seams: Seams,
    job: dk_spool.Job,
    started: str,
) -> _Outcome:
    """`_outcome`'s work, which may raise; ``running.json`` is gone when it returns."""
    item, name = job.item, job.action
    action = manifest.actions.get(name)
    if action is None:
        return _Outcome(REFUSED_EXIT, f"refused: no action {name}", None)
    if action.is_global:
        if item is not None:
            return _Outcome(REFUSED_EXIT, "refused: global action takes no item", None)
    else:
        if item is None:
            return _Outcome(REFUSED_EXIT, f"refused: {name} needs an item", None)
        reason = refusal_reason(manifest, item)
        if reason is not None:
            return _Outcome(REFUSED_EXIT, f"refused: {reason}", None)
    settings = job_settings(manifest, name, state)
    if isinstance(settings, str):
        # The command is not started: a stored value no longer passes its declaration.
        return _Outcome(REFUSED_EXIT, f"refused: {settings}", None)
    base = settings.record_base
    if base is None and item is not None and item.is_file():
        # A file cannot hold a relative record inside itself; resolve under its folder.
        base = str(item.parent.resolve())
    try:
        argv = action_argv(
            action, manifest.tool_dir, item, pythons.paths, settings.argv
        )
    except ManifestError:
        # Building a loaded manifest's argv raises only for a role with no interpreter.
        return _Outcome(COULD_NOT_RUN_EXIT, pythons.missing, None)
    render = (
        None
        if action.progress is None
        else functools.partial(read_progress, action.progress)
    )
    watch = dk_running.RunWatch(
        state, job, started, render, write_through, manifest.record_for(name), base
    )
    timeout = action.timeout_seconds
    try:
        run = seams.run_item(argv, timeout, watch.on_start, watch.on_line)
    except subprocess.TimeoutExpired as error:
        # Killed mid-run: the record its stream named is still the one to undo.
        summary = f"timed out after {timeout:g} s"
        return _Outcome(
            TIMED_OUT_EXIT, summary, error.stderr, record=watch.record, record_base=base
        )
    finally:
        dk_running.clear(state)
    return _finished_outcome(manifest, name, item, run)._replace(record_base=base)


def _finished_outcome(
    manifest: Manifest, action: str, item: Path | None, run: StreamedRun
) -> _Outcome:
    """The outcome of *action*'s run on *item*, which ended by exiting.

    The summary, its values and the record path all read the whole kept stdout; the
    failure reason reads the stderr tail.
    """
    stderr = run.stderr
    if run.dropped_bytes:
        stderr += f"{run.dropped_bytes} bytes of stdout past the cap were dropped\n"
    summary = render_summary(
        manifest,
        run.stdout,
        run.exit_code,
        reason=stderr_reason(run.stderr, item),
        action=action,
    )
    return _Outcome(
        run.exit_code,
        summary,
        stderr,
        summary_values(manifest, run.stdout, action=action),
        record_path(manifest.record_for(action), run.stdout),
    )


def utc_now_iso() -> str:
    """The time now, as ISO UTC text to the second."""
    return datetime.now(UTC).strftime(_ISO_FORMAT)
