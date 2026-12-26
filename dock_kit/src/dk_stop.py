"""Stop the running job: ask, signal its whole process group, wait out its grace, then kill.

`stop` holds no lock: the drainer holds the drain lock for the whole run, so a stop that
waited for it would wait for the run. It acts only when five checks agree: the id is a
job id, ``running.json`` names that job, its claimed file is in ``running/``, someone
holds the drain lock, and the drainer ``running.json`` names is alive. A stale
``running.json`` left by a crashed drainer then fails the last two, so a stale file can
never steer a signal at a process group whose id was reused (the races a live run still
has are in the companion doc, under "Stop").

Then, in order: the stop request is written, so the drainer that sees the run end
records a stop rather than a failure; the action's own signal goes to the whole group
(``killpg``), since a tool's helpers must stop too; the group is polled on an escalating
schedule until the action's grace has passed; and only then is SIGKILL sent. A group
already gone at either signal is stopped, not an error, and one answering EPERM (a
zombie leader not yet reaped) is still there, so the schedule goes on.

Every process effect is a seam (`StopSeams`), so tests pass fakes; `real_seams` gives
the real ones. Entry point assumptions: imported with this folder and the sibling
``run_lock`` and ``atomic_write`` libraries on ``sys.path``; touches only the state folder
it is handed and the one process group ``running.json`` names.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import run_lock

import dk_running
import dk_spool
from dk_actions import StopSpec
from dk_drain import lock_path

#: What `stop` says when the group ended inside its grace.
STOPPED: Final = "stopped"
#: The first poll interval, doubled after each poll up to `LAST_POLL_SECONDS`.
FIRST_POLL_SECONDS: Final = 0.1
LAST_POLL_SECONDS: Final = 2.0
#: The signal number that asks whether a process or group exists, delivering nothing.
_PROBE: Final = 0


class StopRefused(Exception):
    """The job is not the running one; ``str()`` is the reason the CLI prints."""


@dataclass(frozen=True)
class StopSeams:
    """Everything `stop` does outside the state folder, replaceable in tests."""

    #: Sends a signal to a process group (``os.killpg``).
    killpg: Callable[[int, int], None]
    #: Whether any process is left in a group.
    group_alive: Callable[[int], bool]
    #: Whether a process is alive.
    pid_alive: Callable[[int], bool]
    #: Whether someone holds the state folder's drain lock (a probe, never kept).
    lock_held: Callable[[Path], bool]
    sleep: Callable[[float], None]
    monotonic: Callable[[], float]


def stop(  # pragma: only-on posix
    state: Path, job_id: str, spec: StopSpec, seams: StopSeams
) -> str:
    """Stop the running job *job_id* by *spec*; ``stopped`` or ``killed after <N> s``.

    Raises StopRefused, before writing or signaling anything, when it is not the
    running job (the module docstring lists the five checks).
    """
    running = _checked_running(state, job_id, seams)
    dk_running.request_stop(state, job_id)
    if not _signal_if_present(running.pgid, signal.Signals[spec.signal.value], seams):
        return STOPPED
    if _group_ended_within(running.pgid, spec.grace_seconds, seams):
        return STOPPED
    if not _signal_if_present(running.pgid, _kill_signal(), seams):
        return STOPPED
    return f"killed after {spec.grace_seconds:g} s"


def _signal_if_present(  # pragma: only-on posix
    pgid: int, signum: int, seams: StopSeams
) -> bool:
    """Send *signum* to the group *pgid*; False when the group is already gone.

    PermissionError (EPERM) counts as present, as `_alive` counts it: macOS answers so
    while a group's only member is its unreaped zombie leader, and the request is
    already written, so Stop keeps to its schedule rather than raising out of it.
    """
    try:
        seams.killpg(pgid, signum)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _checked_running(  # pragma: only-on posix
    state: Path, job_id: str, seams: StopSeams
) -> dk_running.Running:
    """``running.json``'s Running when all five checks pass, else StopRefused."""
    if not dk_spool.JOB_ID_PATTERN.match(job_id):
        raise StopRefused(f"not a job id: {job_id!r}")
    running = dk_running.read(state)
    if running is None or running.job_id != job_id:
        raise StopRefused(f"{job_id} is not running")
    if not dk_spool.is_claimed(state, job_id):
        raise StopRefused(f"{job_id} is not claimed by a drainer")
    if not seams.lock_held(state):
        raise StopRefused("no drainer holds the queue")
    if not seams.pid_alive(running.drainer_pid):
        raise StopRefused(f"the drainer running {job_id} is gone")
    return running


def _group_ended_within(  # pragma: only-on posix
    pgid: int, grace: float, seams: StopSeams
) -> bool:
    """Whether the group *pgid* ends within *grace* seconds, polled on an escalating schedule.

    The poll interval doubles from `FIRST_POLL_SECONDS` to `LAST_POLL_SECONDS`, and the
    last sleep is cut to the grace left, so a group is never killed early.
    """
    deadline = seams.monotonic() + grace
    delay = FIRST_POLL_SECONDS
    while seams.group_alive(pgid):
        remaining = deadline - seams.monotonic()
        if remaining <= 0:
            return False
        seams.sleep(min(delay, remaining))
        delay = min(delay * 2, LAST_POLL_SECONDS)
    return True


def _alive(  # pragma: only-on posix
    probe: Callable[[int, int], None], target: int
) -> bool:
    """Whether *probe* (``os.kill`` or `signal_group`) finds *target* with signal 0.

    PermissionError means it exists but may not be signaled: alive. That includes a
    group whose leader is an unreaped zombie, which macOS answers with EPERM; the
    drainer's stream reaps it as the run ends, so the poll waits for that.
    """
    try:
        probe(target, _PROBE)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_held(state: Path) -> bool:  # pragma: only-on posix
    """Whether someone holds *state*'s drain lock; a lock that cannot be probed is not.

    Not held, rather than an error: `stop` then refuses, which is the safe answer when
    whether a drainer runs is unknown.
    """
    try:
        return run_lock.is_held(lock_path(state), private=True)
    except OSError:
        return False


def _kill_signal() -> int:  # pragma: only-on posix
    """SIGKILL, which only POSIX has.

    Behind a ``sys.platform`` check, the one test mypy narrows on, so the type checker's
    Windows pass reads the POSIX-only name as unreachable rather than missing.
    """
    if sys.platform == "win32":  # pragma: no cover - dock_kit runs on macOS alone
        raise OSError("no SIGKILL on Windows")
    return signal.SIGKILL


def signal_group(pgid: int, signum: int) -> None:  # pragma: only-on posix
    """Send *signum* to the process group *pgid* (``os.killpg``, POSIX only)."""
    if sys.platform == "win32":  # pragma: no cover - dock_kit runs on macOS alone
        raise OSError("no process groups on Windows")
    os.killpg(pgid, signum)


def real_seams() -> StopSeams:
    """The seams a real stop uses: real signals, probes, lock, sleep and clock."""
    return StopSeams(
        killpg=signal_group,
        group_alive=lambda pgid: _alive(signal_group, pgid),
        pid_alive=lambda pid: _alive(os.kill, pid),
        lock_held=_lock_held,
        sleep=time.sleep,
        monotonic=time.monotonic,
    )
